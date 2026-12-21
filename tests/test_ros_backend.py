"""Exercise the ROS wire protocol without a ROS installation or wall-clock sleeps."""
import json
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from panda_agent.ros_backend import RosBackend


class RosBackendTest(unittest.TestCase):
    def setUp(self):
        self.clock = 0.0
        self.queue = []
        self.callbacks = {}
        self.sent = []
        self.context = Mock()
        self.context.ok.return_value = True
        self.executor = Mock()
        self.executor.spin_once.side_effect = self.spin
        self.node = Mock()
        self.node.create_subscription.side_effect = self.subscribe
        self.requests = self.node.create_publisher.return_value
        self.requests.get_subscription_count.return_value = 1
        self.requests.publish.side_effect = lambda msg: self.sent.append(json.loads(msg.data))
        self.node.count_publishers.return_value = 1
        modules = {
            "rclpy": Mock(create_node=Mock(return_value=self.node)),
            "rclpy.context": Mock(Context=Mock(return_value=self.context)),
            "rclpy.executors": Mock(SingleThreadedExecutor=Mock(return_value=self.executor)),
            "rclpy.qos": Mock(),
            "std_msgs": Mock(),
            "std_msgs.msg": Mock(String=SimpleNamespace),
        }
        with patch.dict(sys.modules, modules):
            self.backend = RosBackend(timeout=1.0)
        self.addCleanup(self.backend.close)
        clock = patch("panda_agent.ros_backend.monotonic", lambda: self.clock)
        clock.start()
        self.addCleanup(clock.stop)

    def subscribe(self, msg_type, topic, callback, qos):
        self.callbacks[topic] = callback

    def spin(self, timeout_sec):
        if self.queue:
            self.queue.pop(0)()
        else:
            self.clock += timeout_sec

    def emit(self, topic, payload):
        def deliver():
            body = payload() if callable(payload) else payload
            data = body if isinstance(body, str) else json.dumps(body)
            self.callbacks["/mobile_panda/" + topic](SimpleNamespace(data=data))
        self.queue.append(deliver)

    def frames(self, *steps):
        for step in steps:
            self.emit("state", {"running": True, "trajectory": 1, "steps": step, "objects": {}})

    def test_observe_skips_queued_and_duplicate_frames(self):
        self.emit("state", {"running": True, "trajectory": 1, "steps": None})
        self.frames(1, 1, 3)
        self.assertEqual(self.backend.observe(),
                         {"running": True, "trajectory": 1, "steps": 3, "objects": {}})
        self.frames(3)
        with self.assertRaises(TimeoutError):
            self.backend.observe()

    def test_wait_for_discovery_and_match_only_own_result(self):
        self.requests.get_subscription_count.return_value = 0
        self.emit("status", {"type": "starting"})
        self.frames(1, 2)
        self.emit("status", {"type": "ready"})
        self.queue.append(lambda: self.assertEqual(self.sent, []))
        self.queue.append(lambda: setattr(self.requests.get_subscription_count, "return_value", 1))
        self.emit("skill_result", "bad JSON")
        self.emit("skill_result", {"request_id": "another-client", "success": True})
        self.emit("skill_result", lambda: {"request_id": self.sent[-1]["request_id"],
                                           "success": False, "message": "empty grasp", "info": {}})
        result = self.backend.execute("pick", {"object": "lemon"})
        self.assertFalse(result["success"])
        self.assertEqual(result["message"], "empty grasp")
        self.assertEqual(self.sent, [{"request_id": result["request_id"], "name": "pick",
                                     "params": {"object": "lemon"}}])
        self.node.create_publisher.assert_called_once_with(SimpleNamespace, "/mobile_panda/skill_request", 10)
        self.frames(2, 8)
        self.assertEqual(self.backend.observe()["steps"], 8)

    def test_timeout_never_republishes_and_late_reply_is_ignored(self):
        self.emit("status", {"type": "reset_complete"})
        self.frames(1, 2)
        with self.assertRaises(TimeoutError):
            self.backend.execute("reset_arm", {})
        self.assertEqual(len(self.sent), 1)
        self.frames(3, 4)
        self.emit("skill_result", {"request_id": self.sent[0]["request_id"], "success": False})
        self.emit("skill_result", lambda: {"request_id": self.sent[-1]["request_id"], "success": True})
        self.assertTrue(self.backend.execute("reset_arm", {})["success"])
        self.assertNotEqual(self.sent[0]["request_id"], self.sent[1]["request_id"])

    def test_no_result_publisher_no_command(self):
        self.emit("status", {"type": "ready"})
        self.frames(1, 2)
        self.node.count_publishers.return_value = 0
        with self.assertRaises(TimeoutError):
            self.backend.execute("reset_arm", {})
        self.assertEqual(self.sent, [])

    def test_worker_exit_and_idempotent_cleanup(self):
        self.emit("status", {"type": "worker_exited", "returncode": 1})
        with self.assertRaisesRegex(RuntimeError, "worker_exited"):
            self.backend.observe()
        self.backend.close()
        self.backend.close()
        self.node.destroy_node.assert_called_once()
        self.executor.shutdown.assert_called_once()
        self.context.try_shutdown.assert_called_once()

    def test_pre_dispatch_failure_is_not_a_grasp_failure(self):
        self.emit("status", {"type": "ready"})
        for reason in ("simulation is not ready", "command queue full; reduce publish rate"):
            self.frames(1, 2)
            self.emit("skill_result", lambda: {"request_id": self.sent[-1]["request_id"],
                                               "success": False, "message": reason, "info": {}})
            reply = self.backend.execute("pick", {"object": "pear"})
            self.assertTrue(reply["info"].get("rejected"))

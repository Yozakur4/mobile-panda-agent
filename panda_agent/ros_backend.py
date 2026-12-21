"""Synchronous client for the course mobile_panda_bridge JSON topics."""
from contextlib import ExitStack
import json
import math
from time import monotonic
from uuid import uuid4


NS = "/mobile_panda"


def _payload(msg):
    try:
        data = json.loads(msg.data)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


class RosBackend:
    """Use one client per sequential task. No ROS dependencies until construction."""

    def __init__(self, timeout: float = 120.0):
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout must be positive and finite")
        import rclpy
        from rclpy.context import Context
        from rclpy.executors import SingleThreadedExecutor
        from rclpy.qos import DurabilityPolicy, QoSProfile, ReliabilityPolicy
        from std_msgs.msg import String

        self.timeout = timeout
        self._string = String
        self._state = self._pending = self._result = None
        self._status = {}
        with ExitStack() as stack:
            self._context = Context()
            rclpy.init(args=[], context=self._context)
            stack.callback(self._context.try_shutdown)
            node = rclpy.create_node("panda_agent_" + uuid4().hex, context=self._context)
            self._node = node
            stack.callback(node.destroy_node)
            self._executor = SingleThreadedExecutor(context=self._context)
            stack.callback(self._executor.shutdown)
            self._executor.add_node(node)
            sticky = QoSProfile(depth=1, reliability=ReliabilityPolicy.RELIABLE,
                                durability=DurabilityPolicy.TRANSIENT_LOCAL)
            node.create_subscription(String, f"{NS}/status", self._on_status, sticky)
            node.create_subscription(String, f"{NS}/state", self._on_state, 1)
            node.create_subscription(String, f"{NS}/skill_result", self._on_result, 10)
            self._requests = node.create_publisher(String, f"{NS}/skill_request", 10)
            self._resources = stack.pop_all()

    def _on_status(self, msg):
        data = _payload(msg)
        if "type" in data:
            self._status = data

    def _on_state(self, msg):
        state = _payload(msg)
        if (state.get("running") is True and isinstance(state.get("trajectory"), int)
                and isinstance(state.get("steps"), int)):
            self._state = state

    def _on_result(self, msg):
        result = _payload(msg)
        if (self._pending and result.get("request_id") == self._pending
                and isinstance(result.get("success"), bool)):
            # The pinned bridge emits these errors before queueing the command.
            if not result["success"] and result.get("message") in (
                "simulation is not ready", "command queue full; reduce publish rate"
            ):
                result["info"] = {"rejected": True}
            self._result = result

    def _wait(self, predicate, deadline, what):
        while True:
            if not self._context.ok():
                raise RuntimeError("ROS context is closed")
            if self._status.get("type") in ("fatal", "worker_exited"):
                raise RuntimeError(f"Simulation stopped: {self._status}")
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Timed out waiting for {what}")
            if predicate():
                return
            self._executor.spin_once(timeout_sec=min(0.1, remaining))

    def _fresh_state(self, deadline):
        # Depth 1 can still hold one pre-call frame. Wait for physics to advance
        # past it, including after a skill result delivered on a different topic.
        self._state = None
        self._wait(lambda: self._state is not None, deadline, "mobile_panda/state")
        first = self._state
        self._wait(lambda: self._state["trajectory"] != first["trajectory"]
                   or self._state["steps"] > first["steps"], deadline, "a new simulation frame")
        return self._state

    def observe(self) -> dict:
        return self._fresh_state(monotonic() + self.timeout)

    def _ready(self):
        # The bridge latches only the latest status. A reset or stop replaces
        # "ready" while physics keeps running, verified by _fresh_state().
        return (self._status.get("type") in ("ready", "reset_complete", "stopped", "rejected")
                and self._requests.get_subscription_count() > 0
                and self._node.count_publishers(f"{NS}/skill_result") > 0)

    def execute(self, name: str, params: dict, *, guard=None) -> dict:
        """Send exactly once. A timeout does not cancel a skill already executing."""
        deadline = monotonic() + self.timeout
        self._fresh_state(deadline)
        self._wait(self._ready, deadline, "simulation readiness and skill topics")
        if guard:
            guard(self._state)
        request = {"request_id": uuid4().hex, "name": name, "params": params}
        self._pending, self._result = request["request_id"], None
        try:
            self._requests.publish(self._string(data=json.dumps(request, allow_nan=False)))
            self._wait(lambda: self._result is not None, deadline,
                       f"{name} result ({self._pending}), execution may still be in progress")
            return self._result
        finally:
            self._pending = None

    def close(self):
        self._resources.close()

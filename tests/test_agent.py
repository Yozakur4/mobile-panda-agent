import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from panda_agent.__main__ import main
from panda_agent.agent import run
from panda_agent.mock_backend import MockBackend
from panda_agent.planner import ChatPlanner, parse_task
from panda_agent.world import Goal, World


MOVE = Goal("move", "pear", "A")


class EpisodeTests(unittest.TestCase):
    def test_feedback_recovers_missed_grasp(self):
        fixed = run(MockBackend("miss"), MOVE, mode="once")
        self.assertFalse(fixed.success)
        self.assertEqual(len(fixed.events), 2)
        reactive = run(MockBackend("miss"), MOVE)
        self.assertTrue(reactive.success)
        self.assertEqual([e["action"] for e in reactive.events],
                         ["navigate", "pick", "reset_arm", "pick", "place"])
        self.assertEqual(reactive.events[-1]["params"]["frame"], "map")

    def test_drawer_open_before_close(self):
        goal = parse_task("请打开上层抽屉，然后关好。")
        episode = run(MockBackend(), goal)
        self.assertTrue(episode.success)
        self.assertEqual([e["action"] for e in episode.events], ["navigate", "open", "close"])
        model = Mock()
        model.decide.return_value = ["navigate", "close"]
        self.assertFalse(run(MockBackend(), goal, mode="once", model=model).success)

    def test_tool_validation_prevents_out_of_order_action(self):
        model = Mock()
        model.decide.return_value = ["place"]
        backend = MockBackend()
        self.assertFalse(run(backend, MOVE, model=model).success)
        self.assertEqual(backend.state["steps"], 0)

    def test_timeout_stops_without_retry(self):
        result = run(MockBackend("timeout"), MOVE)
        self.assertFalse(result.success)
        self.assertEqual(len(result.events), 1)
        self.assertTrue(result.events[0]["uncertain"])

    def test_transient_rejection_and_budget(self):
        self.assertTrue(run(MockBackend("reject"), Goal("visit")).success)
        self.assertFalse(run(MockBackend("miss"), MOVE, max_steps=3).success)

    def test_false_success_detected(self):
        episode = run(MockBackend("false-success"), MOVE)
        self.assertFalse(episode.success)
        self.assertIn("复核", episode.reason)

    def test_grip_is_checked_again_before_place(self):
        class Slips(MockBackend):
            def execute(self, name, params, **kwargs):
                if name == "place":
                    self.state["gripper_width"] = [0.04, 0.04]
                return super().execute(name, params, **kwargs)
        backend = Slips()
        result = run(backend, MOVE)
        self.assertFalse(result.success)
        self.assertEqual(backend.state["steps"], 2)
        self.assertIn("持物", result.reason)

    def test_neighbour_motion_fails_both_strategies(self):
        class Bump(MockBackend):
            def execute(self, name, params, **kwargs):
                result = super().execute(name, params, **kwargs)
                if name in ("place", "rl_place"):
                    self.state["objects"]["lemon"]["position"][0] += 0.03
                return result
        for strategy in ["classical", "ppo"]:
            episode = run(Bump(), Goal("move", "pear", "B"), strategy=strategy)
            self.assertFalse(episode.success)
            self.assertIn("lemon", episode.reason)

    def test_reset_while_planning_blocks_publication(self):
        backend = MockBackend()
        model = Mock()
        def reset(*args, **kwargs):
            backend.state["trajectory"] += 1
            return ["navigate"]
        model.decide.side_effect = reset
        result = run(backend, MOVE, model=model)
        self.assertFalse(result.success)
        self.assertTrue(result.events[0]["uncertain"])
        self.assertEqual(backend.state["steps"], 0)

    def test_roll_after_release(self):
        class Rolling(MockBackend):
            def observe(self):
                if self.state["steps"] >= 3:
                    self.state["objects"]["pear"]["position"][0] += 0.015
                return super().observe()
        self.assertFalse(run(Rolling(), MOVE).success)

    def test_occupied_target_and_closed_gripper(self):
        backend = MockBackend()
        backend.state["objects"]["lemon"]["position"] = [-3.40, -1.00, 0.951]
        self.assertFalse(run(backend, MOVE).success)
        backend.state["gripper_width"] = [0.02, 0.01]
        self.assertFalse(run(backend, Goal("cycle")).success)

    def test_ppo_limited_to_training_area(self):
        with self.assertRaises(ValueError):
            run(MockBackend(), MOVE, strategy="ppo")
        result = run(MockBackend(), Goal("move", "pear", "B"), strategy="ppo")
        self.assertTrue(result.success)
        self.assertEqual(result.events[1]["action"], "rl_pick_move")
        self.assertEqual(len(result.events[1]["params"]["goal"]), 3)
        self.assertEqual(result.events[2]["action"], "rl_place")

    def test_invalid_state_is_not_treated_as_empty(self):
        raw = MockBackend().observe()
        raw["gripper_width"] = [0.04, float("nan")]
        with self.assertRaises(ValueError):
            World.read(raw)

    def test_unknown_command(self):
        with self.assertRaises(ValueError):
            parse_task("请打开抽屉，拿出梨然后放到餐桌")


class CliTests(unittest.TestCase):
    def test_preferences_and_contextual_trials(self):
        with tempfile.TemporaryDirectory() as tmp:
            def demo(*args):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    self.assertEqual(main([*args, "--db", str(Path(tmp) / "test.db")]), 0)
                return [json.loads(line) for line in buf.getvalue().splitlines()]
            self.assertEqual(demo("以后把梨放到B区")[0]["event"], "preference_saved")
            self.assertEqual(demo("收纳梨", "--correct", "A")[0]["goal"]["zone"], "A")
            first = demo("收纳梨", "--strategy", "ucb")
            second = demo("收纳梨", "--strategy", "ucb")
            self.assertEqual(first[0]["goal"]["zone"], "B")
            self.assertEqual([first[0]["strategy"], second[0]["strategy"]], ["classical", "ppo"])
            self.assertEqual(second[-2]["counts"]["ppo"]["attempts"], 1)

    @patch.dict(os.environ, {"PANDA_MODEL": "test", "PANDA_CHAT_URL": "http://localhost:6000/v1/chat/completions"})
    @patch("panda_agent.planner.urlopen")
    def test_model_loop_with_stubbed_endpoint(self, urlopen):
        def reply(obj):
            return io.BytesIO(json.dumps({"choices": [{"message": {"content": json.dumps(obj)}}]}).encode())

        urlopen.side_effect = [reply({"actions": [name]}) for name in ["navigate", "pick", "place"]]
        result = run(MockBackend(), MOVE, model=ChatPlanner())
        self.assertTrue(result.success)
        self.assertEqual(urlopen.call_count, 3)
        last = json.loads(urlopen.call_args.args[0].data)
        task = json.loads(last["messages"][1]["content"])
        self.assertEqual(task["history"][-1]["action"], "pick")
        self.assertTrue(task["observation"]["near_gripper"])
        urlopen.side_effect = [reply({"actions": ["invented"]})]
        with self.assertRaises(ValueError):
            run(MockBackend(), MOVE, model=ChatPlanner())

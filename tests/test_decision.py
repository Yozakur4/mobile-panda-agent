"""A can use scripted tool responses without a model key, SQLite, or ROS."""
import io
import json
import os
import unittest
from unittest.mock import patch

from panda_agent.contracts import TrialContext
from panda_agent.mock_backend import MockBackend
from panda_agent.planner import ChatPlanner
from panda_agent.trial import run_trial
from panda_agent.world import Goal


MOVE = Goal("move", "pear", "B")


class FixedAdvice:
    def recommend_strategy(self, context, candidates):
        return {"recommended": "ppo", "statistics": {}, "reason": "优先探索"}

    def record_result(self, context, strategy, success):
        return True


class DecisionTests(unittest.TestCase):
    def test_invalid_advice_cannot_bypass_the_action_whitelist(self):
        class InvalidAdvice(FixedAdvice):
            def recommend_strategy(self, context, candidates):
                return {"recommended": "open", "statistics": {}, "reason": "invalid"}

        backend = MockBackend()
        with self.assertRaises(ValueError):
            run_trial(backend, MOVE, TrialContext("t", "1", item="pear", zone="B"), InvalidAdvice())
        self.assertEqual(backend.state["steps"], 0)

    def test_no_candidate_stops_before_sending_a_command(self):
        backend = MockBackend()
        backend.state["objects"]["lemon"]["position"] = [-3.31, -1.31, 0.96]
        result = run_trial(backend, MOVE, TrialContext("t", "1", item="pear", zone="B"), FixedAdvice())
        self.assertIsNone(result["selected_strategy"])
        self.assertFalse(result["recorded"])
        self.assertEqual(backend.state["steps"], 0)

    def test_rejection_at_grasp_is_not_an_attempt(self):
        class Denied(MockBackend):
            def execute(self, name, params, **kwargs):
                if name == "rl_pick_move":
                    self.inject = "reject"
                return super().execute(name, params, **kwargs)

        ctx = TrialContext("t", "1", mode="once", item="pear", zone="B")
        result = run_trial(Denied(), MOVE, ctx, FixedAdvice())
        self.assertFalse(result["recorded"])
        self.assertFalse(result["grasp_attempted"])
        self.assertEqual(result["outcome"], "failure")

    def test_timeout_after_grasp_is_unknown(self):
        class Uncertain(MockBackend):
            def execute(self, name, params, **kwargs):
                if name == "rl_place":
                    raise TimeoutError("late")
                return super().execute(name, params, **kwargs)

        ctx = TrialContext("t", "1", item="pear", zone="B")
        result = run_trial(Uncertain(), MOVE, ctx, FixedAdvice())
        self.assertTrue(result["grasp_attempted"])
        self.assertFalse(result["recorded"])
        self.assertEqual(result["outcome"], "unknown")

    @patch.dict(os.environ, {"PANDA_MODEL": "local", "PANDA_CHAT_URL": "http://localhost:9000/chat"})
    def test_model_can_decline_advice_or_ask_then_override(self):
        def reply(data):
            return io.BytesIO(json.dumps({"choices": [{"message": {"content": json.dumps(data)}}]}).encode())

        for group, consult in [("llm", False), ("ucb", False), ("ucb", True)]:
            ctx = TrialContext("t", "1", planner="llm", group=group, item="pear", zone="B")
            messages = [reply({"strategy": "consult", "reason": "compare"})] if consult else []
            messages.append(reply({"strategy": "classical", "reason": "prefer classical"}))
            messages.extend(reply({"actions": [a]}) for a in ["navigate", "pick", "place"])
            with patch("panda_agent.planner.urlopen", side_effect=messages):
                result = run_trial(MockBackend(), MOVE, ctx, FixedAdvice(), model=ChatPlanner())
            self.assertEqual(result["selected_strategy"], "classical")
            self.assertEqual(result["recommended_strategy"], "ppo" if consult else None)
            self.assertTrue(result["success"])

    @patch.dict(os.environ, {"PANDA_MODEL": "local", "PANDA_CHAT_URL": "http://localhost:9000/chat"})
    def test_model_cannot_consult_in_unassisted_group(self):
        planner = ChatPlanner()
        with patch.object(planner, "_ask", return_value={"strategy": "consult", "reason": "no"}):
            with self.assertRaises(ValueError):
                planner.select_strategy(MOVE, {}, ["classical", "ppo"], None)

    def test_observation_timeout_is_visible_to_evaluation(self):
        class Offline(MockBackend):
            def observe(self):
                raise TimeoutError("No state")

        ctx = TrialContext("t", "1", item="pear", zone="B")
        rows = []
        with self.assertRaises(TimeoutError):
            run_trial(Offline(), MOVE, ctx, FixedAdvice(), emit=rows.append)
        self.assertTrue(rows)
        self.assertEqual(rows[-1]["outcome"], "unknown")
        self.assertFalse(rows[-1]["recorded"])

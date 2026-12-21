import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from unittest.mock import mock_open, patch

from panda_agent.evaluation import summarize
from panda_agent.evaluation.__main__ import main


def finish(trial_id, outcome="success", **fields):
    row = dict(event="finish", task_id="move", trial_id=trial_id, backend="mock",
               group="G1", mode="react", planner="rule", inject="miss", scenario="default",
               item="pear", zone="B", recommended_strategy="ppo", selected_strategy="ppo",
               choice_reason="test", outcome=outcome, success=outcome == "success",
               grasp_attempted=True, disturbance=True, steps=3, retries=0, seconds=0.5, reason="")
    return json.dumps({**row, **fields}) + "\n"


class EvaluationTests(unittest.TestCase):
    def test_choices_attempts_and_outcomes_have_different_denominators(self):
        success = finish("a", steps=5, retries=2, seconds=1.5)
        result = summarize([
            success, success, finish("b", "failure", selected_strategy="classical"),
            finish("c", "unknown"), finish("d", "failure", recommended_strategy=None,
                                           disturbance=False, grasp_attempted=False, steps=1,
                                           selected_strategy="classical"),
        ])
        self.assertEqual((result["trials"], result["duplicates"]), (4, 1))
        group, = result["groups"]
        self.assertEqual((group["successes"], group["failures"], group["unknown"]), (1, 2, 1))
        self.assertAlmostEqual(group["success_rate"], 1 / 3)
        self.assertEqual((group["disturbed"], group["recovered"], group["disturbed_unknown"]),
                         (3, 1, 1))
        self.assertEqual(group["recovery_rate"], 0.5)
        self.assertEqual((group["recommendations"], group["adoptions"], group["overrides"]),
                         (3, 2, 1))
        self.assertAlmostEqual(group["adoption_rate"], 2 / 3)
        self.assertEqual((group["avg_steps"], group["avg_retries"], group["avg_seconds"]),
                         (3, 0.5, 0.75))
        for name, wins in (("ppo", 1), ("classical", 0)):
            stats = group["strategies"][name]
            self.assertEqual((stats["attempts"], stats["successes"], stats["success_rate"]),
                             (1, wins, wins))

    def test_empty_denominators_and_non_trials(self):
        ignore = ['\n', '{"event":"preference_saved"}', '{"event":"step","trial_id":"t"}']
        self.assertEqual(summarize(ignore)["groups"], [])
        group, = summarize([*ignore, finish("t", "unknown", item="", zone="",
                                            recommended_strategy=None, selected_strategy=None,
                                            grasp_attempted=False)])["groups"]
        for field in ("success_rate", "recovery_rate", "adoption_rate"):
            self.assertIsNone(group[field])
        self.assertIsNone(group["strategies"]["ppo"]["success_rate"])

    def test_all_group_dimensions_and_unselected_recommendation(self):
        fields = ["backend", "group", "mode", "planner", "inject", "scenario", "item", "zone"]
        rows = [finish(key, **{key: "other"}) for key in fields]
        rows.append(finish("base", "failure", selected_strategy=None, grasp_attempted=False))
        groups = summarize(rows)["groups"]
        self.assertEqual(len(groups), 9)
        self.assertEqual(sum(g["overrides"] for g in groups), 0)
        self.assertEqual(sum(g["adoptions"] for g in groups), 8)

    def test_invalid_trials_and_conflicting_duplicates_report_line(self):
        for bad in ("{", "[]", finish("a", "failure"), finish("", steps=1), finish("b", retries=-1),
                    finish("b", seconds=float("inf")), finish("b", success=False),
                    finish("b", steps=True), finish("b", selected_strategy="ucb")):
            with self.subTest(line=bad), self.assertRaisesRegex(ValueError, "第 2 行"):
                summarize([finish("a"), bad])

    def test_file_and_stdin_cli(self):
        with patch("builtins.open", mock_open(read_data=finish("a"))), redirect_stdout(io.StringIO()) as out:
            self.assertEqual(main(["sample.jsonl"]), 0)
        cmd = [sys.executable, "-B", "-m", "panda_agent.evaluation", "-"]
        result = subprocess.run(cmd, input=finish("a"), text=True, capture_output=True, check=True)
        self.assertEqual(json.loads(result.stdout), json.loads(out.getvalue()))
        error = subprocess.run(cmd, input="{", text=True, capture_output=True)
        self.assertEqual(error.returncode, 2)
        self.assertIn("第 1 行", error.stderr)
        self.assertNotIn("Traceback", error.stderr)

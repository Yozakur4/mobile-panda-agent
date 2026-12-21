"""PDF v4 handoff: drive the real CLI, SQLite ledger, mock skills and JSONL reader."""
from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest

from panda_agent.__main__ import main
from panda_agent.evaluation import summarize


class HandoffTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = str(Path(tmp.name) / "stats.sqlite3")

    def execute(self, *args, task="把梨放到B区", code=0):
        stream = StringIO()
        with redirect_stdout(stream):
            status = main([task, "--db", self.db, "--strategy", "ucb", *args])
        self.assertEqual(status, code, stream.getvalue())
        rows = list(map(json.loads, stream.getvalue().splitlines()))
        finish = rows[-1]
        self.assertEqual(finish["event"], "finish")
        for row in rows:
            self.assertTrue(row["task_id"] and row["trial_id"])
            self.assertEqual((row["task_id"], row["trial_id"]),
                             (finish["task_id"], finish["trial_id"]))
        return rows, finish

    def test_consult_accept_and_replay_feedback_once(self):
        _, first = self.execute()
        rows, last = self.execute()
        self.assertNotEqual(first["trial_id"], last["trial_id"])
        self.assertEqual((last["recommended_strategy"], last["selected_strategy"]), ("ppo", "ppo"))
        self.assertEqual(last["outcome"], "success")
        self.assertTrue(last["grasp_attempted"])
        self.assertEqual(rows[-2]["counts"]["ppo"]["attempts"], 1)
        steps = [r for r in rows if r["event"] == "step"]
        self.assertEqual([r["action"] for r in steps], ["navigate", "rl_pick_move", "rl_place"])
        self.assertEqual([r["step_id"] for r in steps], [1, 2, 3])
        self.assertTrue(all(r["subgoal"] and r["before"] and r["after"] for r in steps))
        report = summarize(map(json.dumps, rows + rows))
        self.assertEqual((report["trials"], report["duplicates"]), (1, 1))
        self.assertEqual(report["groups"][0]["adoptions"], 1)

    def test_agent_overrides_ppo_after_item_shift(self):
        self.execute("--inject", "shift")
        rows, last = self.execute("--inject", "shift")
        self.assertEqual(last["recommended_strategy"], "ppo")
        self.assertEqual(last["selected_strategy"], "classical")
        self.assertTrue(last["choice_reason"])
        self.assertEqual([r["action"] for r in rows if r["event"] == "step"],
                         ["navigate", "pick", "place"])
        self.assertEqual(rows[-2]["counts"]["classical"]["attempts"], 2)
        self.assertEqual(rows[-2]["counts"]["ppo"]["attempts"], 0)
        self.assertEqual(summarize(map(json.dumps, rows))["groups"][0]["overrides"], 1)

    def test_only_one_candidate_skips_query_but_records_outcome(self):
        rows, finish = self.execute(task="把梨放到A区")
        self.assertIsNone(finish["recommended_strategy"])
        self.assertEqual(finish["selected_strategy"], "classical")
        self.assertEqual(rows[-2]["counts"]["classical"]["successes"], 1)
        self.assertFalse(any(r["event"] == "recommendation" for r in rows))

    def test_no_grasp_and_timeout_are_not_feedback(self):
        for inject, outcome in [("reject", "failure"), ("timeout", "unknown")]:
            rows, finish = self.execute("--inject", inject, "--mode", "once", code=1)
            self.assertEqual(finish["outcome"], outcome)
            self.assertFalse(finish["grasp_attempted"])
            self.assertFalse(finish["recorded"])
            self.assertEqual(finish["steps"], 1)
            self.assertNotIn("stats", [r["event"] for r in rows])

    def test_one_trial_for_recovery_and_known_failure(self):
        rows, finish = self.execute("--inject", "miss")
        self.assertEqual((finish["steps"], finish["retries"]), (5, 1))
        self.assertEqual(rows[-2]["counts"]["classical"]["attempts"], 1)
        result = summarize(map(json.dumps, rows))["groups"][0]
        self.assertEqual(result["recovery_rate"], 1)
        rows, finish = self.execute("--inject", "miss", "--mode", "once", code=1)
        self.assertEqual((finish["outcome"], finish["retries"]), ("failure", 0))
        self.assertEqual(rows[-2]["counts"]["classical"]["successes"], 0)
        self.assertTrue(finish["recorded"])

    def test_condition_and_fixed_baseline_do_not_seed_ucb(self):
        _, baseline = self.execute("--strategy", "ppo")
        self.assertIsNone(baseline["recommended_strategy"])
        _, initial = self.execute()
        self.assertEqual(initial["recommended_strategy"], "classical")
        _, separate = self.execute("--scenario", "other")
        self.assertEqual(separate["recommended_strategy"], "classical")

    def test_fixed_ppo_cannot_switch_to_classical_after_shift(self):
        for mode in ("once", "react"):
            rows, last = self.execute("--strategy", "ppo", "--inject", "shift", "--mode", mode, code=1)
            self.assertFalse(last["recorded"])
            self.assertFalse(last["grasp_attempted"])
            self.assertEqual(last["outcome"], "failure")
            self.assertEqual(summarize(map(json.dumps, rows))["trials"], 1)

    def test_recovery_retries_the_same_subgoal_with_a_new_step_id(self):
        rows, _ = self.execute("--inject", "miss")
        steps = [r for r in rows if r["event"] == "step"]
        self.assertEqual(steps[1]["subgoal"], steps[3]["subgoal"])
        self.assertEqual(steps[1]["subgoal"], steps[2]["subgoal"])
        self.assertNotEqual(steps[1]["subgoal"], steps[4]["subgoal"])
        self.assertNotEqual(steps[1]["step_id"], steps[3]["step_id"])

    def test_offline_handoff_demo_produces_readable_fresh_groups(self):
        import subprocess
        import sys
        result = subprocess.run([sys.executable, "-m", "examples.handoff"],
                                capture_output=True, text=True, cwd=Path(__file__).resolve().parents[1])
        self.assertEqual(result.returncode, 0, result.stderr)
        logs = result.stdout.splitlines()
        finishes = [json.loads(line) for line in logs if json.loads(line)["event"] == "finish"]
        pairs = {(e["recommended_strategy"], e["selected_strategy"]) for e in finishes}
        self.assertTrue({("ppo", "ppo"), ("ppo", "classical"), (None, "classical")} <= pairs)
        self.assertTrue(any(e["outcome"] == "unknown" for e in finishes))
        self.assertEqual(summarize(logs)["trials"], len(finishes))

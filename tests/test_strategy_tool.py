import json
import math
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from panda_agent.contracts import TrialContext
from panda_agent.strategy import ContextUCB


BOTH = ("classical", "ppo")


class StrategyToolTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "agent.sqlite3"
        self.tool = ContextUCB(self.path)
        self.addCleanup(self.tool.close)
        self.ctx = TrialContext("t", "trial1", item="pear", zone="B")

    def test_recommendation_is_a_read_only_json_snapshot(self):
        reply = self.tool.recommend_strategy(self.ctx, BOTH)
        self.assertEqual(reply["recommended"], "classical")
        self.assertRegex(reply["reason"], r"[一-鿿]")
        for name in BOTH:
            self.assertEqual(reply["statistics"][name], {
                "attempts": 0, "successes": 0, "success_rate": None, "ucb_score": None,
            })
        json.dumps(reply, allow_nan=False)
        self.assertEqual(reply, self.tool.recommend_strategy(self.ctx, BOTH))
        self.assertTrue(self.tool.record_result(self.ctx, "classical", True))
        self.assertEqual(reply["statistics"]["classical"]["attempts"], 0)

    def test_allowed_candidates_only(self):
        reply = self.tool.recommend_strategy(self.ctx, ["ppo"])
        self.assertEqual(reply["recommended"], "ppo")
        self.assertEqual(set(reply["statistics"]), {"ppo"})
        for invalid in (None, [], "ppo", ["unknown"], ["classical", "unknown"], [None], [[]]):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.tool.recommend_strategy(self.ctx, invalid)

    def test_override_counts_only_the_actual_strategy_and_known_result(self):
        self.tool.record_result(self.ctx, "classical", True)
        other = replace(self.ctx, task_id="next", trial_id="trial2")
        reply = self.tool.recommend_strategy(other, BOTH)
        self.assertEqual(reply["recommended"], "ppo")
        self.assertIsNone(reply["statistics"]["ppo"]["ucb_score"])
        self.assertTrue(self.tool.record_result(other, "classical", False))
        stats = self.tool.stats(self.ctx.key)
        self.assertEqual(stats["classical"], {"attempts": 2, "successes": 1, "success_rate": 0.5})
        self.assertEqual(stats["ppo"]["attempts"], 0)

    def test_scores_and_context_isolation(self):
        self.tool.record_result(self.ctx, "classical", False)
        other = replace(self.ctx, trial_id="trial2")
        recommended = self.tool.recommend_strategy(other, BOTH)["recommended"]
        self.assertEqual(recommended, "ppo")
        self.tool.record_result(other, recommended, True)
        reply = self.tool.recommend_strategy(self.ctx, BOTH)
        self.assertEqual(reply["recommended"], "ppo")
        self.assertEqual(reply["recommended"], self.tool.choose(self.ctx.key))
        for name, rate in (("classical", 0), ("ppo", 1)):
            self.assertAlmostEqual(reply["statistics"][name]["ucb_score"],
                                   rate + math.sqrt(2 * math.log(2)))
        for change in (dict(backend="ros"), dict(group="other"), dict(scenario="other"),
                       dict(item="lemon"), dict(zone="A")):
            other = replace(self.ctx, **change)
            with self.subTest(**change):
                stats = self.tool.recommend_strategy(other, BOTH)["statistics"]
                self.assertTrue(all(arm["attempts"] == 0 for arm in stats.values()))

    def test_invalid_feedback_does_not_consume_the_trial(self):
        with self.assertRaises(TypeError):
            self.tool.record_result(None, "ppo", True)
        for invalid in (None, 0, 1, "false"):
            with self.subTest(invalid=invalid), self.assertRaises(TypeError):
                self.tool.record_result(self.ctx, "ppo", invalid)
        with self.assertRaises(ValueError):
            self.tool.record_result(self.ctx, "unknown", True)
        self.assertTrue(self.tool.record_result(self.ctx, "ppo", False))
        self.assertEqual(self.tool.stats(self.ctx.key)["ppo"]["attempts"], 1)

    def test_failed_stats_update_rolls_back_the_trial_id(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""
                CREATE TRIGGER fail_once BEFORE INSERT ON strategy_stats
                BEGIN SELECT RAISE(ABORT, 'simulated write failure'); END
            """)
            with self.assertRaises(sqlite3.IntegrityError):
                self.tool.record_result(self.ctx, "classical", True)
            db.execute("DROP TRIGGER fail_once")
        self.assertTrue(self.tool.record_result(self.ctx, "classical", True))
        self.assertEqual(self.tool.stats(self.ctx.key)["classical"]["successes"], 1)

    def test_duplicate_trial_is_global_even_after_process_restart(self):
        subprocess.run([sys.executable, "-B", "-c", """
import sys
from panda_agent.contracts import TrialContext
from panda_agent.strategy import ContextUCB
tool = ContextUCB(sys.argv[1])
tool.record_result(TrialContext("t", "trial1", item="pear", zone="B"), "ppo", False)
tool.close()
""", str(self.path)], cwd=Path(__file__).resolve().parents[1], check=True)
        other = replace(self.ctx, task_id="another", item="lemon")
        self.assertFalse(self.tool.record_result(other, "classical", True))
        self.assertFalse(self.tool.record_result(self.ctx, "ppo", True))
        self.assertEqual(self.tool.stats(other.key)["classical"]["attempts"], 0)
        self.assertEqual(self.tool.stats(self.ctx.key)["ppo"],
                         {"attempts": 1, "successes": 0, "success_rate": 0.0})

    def test_concurrent_connections_count_once(self):
        def submit(name):
            with closing(ContextUCB(self.path)) as tool:
                return tool.record_result(self.ctx, name, True)

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sum(pool.map(submit, BOTH * 4)), 1)
        self.assertEqual(sum(a["attempts"] for a in self.tool.stats(self.ctx.key).values()), 1)

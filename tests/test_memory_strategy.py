import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from panda_agent.memory import PreferenceStore
from panda_agent.strategy import ContextUCB


class MemoryStrategyTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "state" / "agent.db"
        self.preferences = PreferenceStore(self.path)
        self.addCleanup(self.preferences.close)
        self.selector = ContextUCB(self.path)
        self.addCleanup(self.selector.close)

    def test_explicit_destination_is_temporary(self):
        store = self.preferences
        self.assertIsNone(store.resolve("a", "pear"))
        store.remember("a", "pear", "抽屉")
        self.assertEqual(store.resolve("a", "pear", "餐桌"), "餐桌")
        self.assertEqual(store.resolve("a", "pear"), "抽屉")
        store.remember("a", "pear", "玄关台")
        self.assertEqual(store.resolve("a", "pear"), "玄关台")

    def test_preferences_are_per_user_and_item(self):
        store = self.preferences
        store.remember("a", "pear", "drawer")
        store.remember("b", "pear", "table")
        store.remember("a", "lemon", "counter")
        self.assertEqual(store.resolve("a", "pear"), "drawer")
        self.assertEqual(store.resolve("b", "pear"), "table")
        self.assertEqual(store.resolve("a", "lemon"), "counter")
        self.assertIsNone(store.resolve("b", "lemon"))

    def test_both_tables_survive_process_exit(self):
        subprocess.run(
            [sys.executable, "-B", "-c", """
import sys
from panda_agent.memory import PreferenceStore
from panda_agent.strategy import ContextUCB
store = PreferenceStore(sys.argv[1])
store.remember("a", "pear", "drawer")
store.close()
selector = ContextUCB(sys.argv[1])
selector.record("pear", "ppo", True)
selector.close()
""", str(self.path)],
            cwd=Path(__file__).resolve().parents[1],
            check=True,
        )
        self.assertEqual(self.preferences.resolve("a", "pear"), "drawer")
        self.assertEqual(self.selector.stats("pear")["ppo"]["successes"], 1)
        self.assertEqual(self.selector.choose("pear"), "classical")

    def test_choose_does_not_count_as_an_attempt(self):
        bandit = self.selector
        self.assertEqual(bandit.choose("pear"), "classical")
        self.assertIsNone(bandit.stats("pear")["classical"]["success_rate"])
        bandit.record("pear", "classical", True)
        self.assertEqual(bandit.choose("pear"), "ppo")
        bandit.record("pear", "classical", False)
        self.assertEqual(bandit.stats("pear")["classical"],
                         {"attempts": 2, "successes": 1, "success_rate": 0.5})
        self.assertEqual(bandit.stats("pear")["ppo"]["attempts"], 0)

    def test_balanced_selection_when_rewards_are_equal(self):
        for _ in range(40):
            arm = self.selector.choose("equal")
            self.selector.record("equal", arm, True)
        for stats in self.selector.stats("equal").values():
            self.assertEqual(stats["attempts"], 20)

    def test_opposite_rewards_drive_opposite_choices_and_keep_exploring(self):
        bandit = self.selector
        for context, better, worse in (("near", "classical", "ppo"), ("far", "ppo", "classical")):
            self.assertEqual(bandit.stats(context)[better]["attempts"], 0)
            for _ in range(100):
                arm = bandit.choose(context)
                bandit.record(context, arm, arm == better)
            stats = bandit.stats(context)
            self.assertGreater(stats[better]["attempts"], 80)
            self.assertGreater(stats[worse]["attempts"], 1)

    def test_bad_feedback_cannot_pollute_counts(self):
        with self.assertRaises(ValueError):
            self.selector.record("pear", "unknown", True)
        with self.assertRaises(TypeError):
            self.selector.record("pear", "ppo", "false")
        self.assertEqual(self.selector.stats("pear")["ppo"]["attempts"], 0)


if __name__ == "__main__":
    unittest.main()

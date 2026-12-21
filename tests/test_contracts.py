import unittest
from dataclasses import replace


class ContextTests(unittest.TestCase):
    def test_key_pools_trials_but_splits_experimental_conditions(self):
        from panda_agent.contracts import TrialContext
        base = TrialContext("one", "001")
        self.assertEqual(base.key, replace(base, task_id="two", trial_id="002").key)
        for name in ("backend", "mode", "planner", "group", "inject", "item", "zone", "scenario"):
            with self.subTest(name=name):
                self.assertNotEqual(base.key, replace(base, **{name: "another"}).key)
        self.assertNotEqual(replace(base, item="a/b", zone="c").key,
                            replace(base, item="a", zone="b/c").key)

    def test_blank_ids_cannot_be_counted(self):
        from panda_agent.contracts import TrialContext
        with self.assertRaises(ValueError):
            TrialContext("task", "   ")

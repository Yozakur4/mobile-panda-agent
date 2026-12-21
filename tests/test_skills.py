"""Offline checks against the course's map coordinates and two-finger state."""
from dataclasses import replace
from math import pi
import unittest

from panda_agent import ppo_adapter, tools
from panda_agent.ppo_adapter import eligible
from panda_agent.world import Goal, World


PEAR = Goal("move", "pear", "A")
CONSOLE = World(trajectory=1, base=(-2.95, -1.15, -pi),
                positions={"pear": (-3.42, -1.40, 0.953), "lemon": (-3.42, -1.55, 0.947)},
                drawer=0.0, width=0.080, tcp=(-3.42, -1.40, 1.07))


def with_pear(x, y, z):
    return replace(CONSOLE, positions={**CONSOLE.positions, "pear": (x, y, z)})


class ClassicalSkills(unittest.TestCase):
    def test_navigation_uses_two_presets_and_wrapped_yaw(self):
        self.assertEqual(tools.params_for("navigate", PEAR), {"target": [-2.95, -1.15, pi]})
        self.assertTrue(tools.verify("navigate", PEAR, CONSOLE, CONSOLE))
        goal = Goal("cycle")
        self.assertEqual(tools.params_for("navigate", goal), {"target": [-1.15, 1.83, 1.989]})
        self.assertFalse(tools.verify("navigate", goal, CONSOLE, CONSOLE))
        for dx, yaw, passed in [(0.04, 0.07, True), (0.06, 0, False), (0, 0.09, False)]:
            at_drawer = replace(CONSOLE, base=(-1.15 + dx, 1.83, 1.989 + yaw))
            self.assertEqual(tools.verify("navigate", goal, CONSOLE, at_drawer), passed)

    def test_pick_requires_lift_and_closed_fingers_near_object(self):
        self.assertEqual(tools.params_for("pick", PEAR), {"object": "pear"})
        held = replace(with_pear(-3.42, -1.40, 1.07), width=0.045)
        self.assertTrue(tools.verify("pick", PEAR, CONSOLE, held))
        for failed in [replace(held, width=0.08), replace(held, tcp=(0, 0, 1.07)),
                       replace(CONSOLE, width=0.045)]:
            self.assertFalse(tools.verify("pick", PEAR, CONSOLE, failed))

    def test_release_needs_two_valid_frames_and_undisturbed_neighbours(self):
        self.assertEqual(tools.params_for("place", PEAR), {"target": [-3.40, -1.00], "frame": "map"})
        placed = with_pear(-3.40, -1.00, 0.953)
        self.assertTrue(tools.settled(PEAR, placed, with_pear(-3.395, -1.00, 0.953)))
        self.assertFalse(tools.settled(PEAR, placed, with_pear(-3.385, -1.00, 0.953)))
        self.assertFalse(tools.settled(PEAR, replace(placed, width=0.045), placed))
        self.assertFalse(tools.settled(PEAR, placed, replace(placed, trajectory=2)))
        bumped = replace(placed, positions={**placed.positions, "lemon": (-3.39, -1.55, 0.947)})
        self.assertEqual(tools.disturbed(PEAR, CONSOLE, bumped), ["lemon"])

    def test_drawer_does_not_accept_a_held_object_or_unimplemented_skill(self):
        goal = Goal("cycle")
        closed = replace(CONSOLE, base=(-1.15, 1.83, 1.989))
        opened = replace(closed, drawer=0.20)
        self.assertEqual(tools.params_for("open", goal),
                         {"articulation": "kitchen_counter", "joint": "middle_slide_top"})
        self.assertTrue(tools.verify("open", goal, closed, opened))
        self.assertFalse(tools.verify("open", goal, closed, closed))
        self.assertTrue(tools.verify("close", goal, opened, closed))
        self.assertFalse(tools.verify("close", goal, replace(opened, width=0.045), closed))
        with self.assertRaises(ValueError):
            tools.params_for("pick_from_drawer", goal)


class PpoSkills(unittest.TestCase):
    def test_eligibility_respects_selected_objects_and_training_range(self):
        goal = Goal("move", "pear", "B")
        for candidate in [goal, Goal("move", "lemon", "B")]:
            self.assertTrue(eligible(candidate, CONSOLE))
            self.assertTrue(CONSOLE.ppo_eligible(candidate))
        for invalid in [None, PEAR, Goal("cycle"), Goal("move", "soup_can", "B")]:
            self.assertFalse(eligible(invalid, CONSOLE))
        for world in [None, replace(CONSOLE, positions={}), with_pear(-3.29, -1.40, 0.95),
                      with_pear(-3.42, -1.63, 0.95), with_pear(-3.42, -1.4, float("nan")),
                      with_pear(-3.42, -1.40, 0.10), replace(CONSOLE, positions={"pear": (1, 2)})]:
            self.assertFalse(eligible(goal, world))
        self.assertFalse(replace(CONSOLE, positions={}).ppo_eligible(goal))
        occupied = replace(CONSOLE, positions={**CONSOLE.positions, "lemon": (-3.31, -1.31, 0.947)})
        self.assertFalse(eligible(goal, occupied))

    def test_shared_destination_and_course_parameter_shapes(self):
        goal = Goal("move", "lemon", "B")
        self.assertEqual(tools.stages(goal, "ppo"), ["rl_pick_move", "rl_place"])
        pick = tools.params_for("rl_pick_move", goal)
        self.assertEqual(pick["object"], "lemon")
        self.assertEqual(pick["goal"][:2], [-3.31, -1.31])
        self.assertAlmostEqual(pick["goal"][2], 1.068)
        self.assertEqual(tools.params_for("rl_place", goal),
                         {"target": tools.params_for("place", goal)["target"]})

    def test_unknown_or_mismatched_actions_cannot_be_bound(self):
        for goal in [PEAR, Goal("cycle"), Goal("move", "apple", "B")]:
            with self.assertRaises(ValueError):
                tools.stages(goal, "ppo")
            for name in ("rl_pick_move", "rl_place"):
                with self.assertRaises(ValueError):
                    tools.params_for(name, goal)
        with self.assertRaises(ValueError):
            tools.stages(PEAR, "unknown")
        with self.assertRaises(ValueError):
            ppo_adapter.params_for("pick", Goal("move", "lemon", "B"))

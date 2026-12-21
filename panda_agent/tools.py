"""Bind symbolic actions to the course skill contract; all coordinates are local policy."""
from math import dist
from .world import DRAWER, DOCKS, ZONES, TABLE_Z


def stages(goal, strategy):
    if goal.kind == "move":
        return ["pick", "place"] if strategy == "classical" else ["rl_pick_move", "rl_place"]
    return {"visit": [], "cycle": ["open", "close"], "open": ["open"], "close": ["close"]}[goal.kind]


def params_for(name, goal):
    if name == "navigate":
        return {"target": list(DOCKS[goal.dock])}
    if name in ("open", "close"):
        return dict(DRAWER)
    if name == "pick":
        return {"object": goal.item}
    if name == "rl_pick_move":
        return {"object": goal.item, "goal": [*ZONES[goal.zone], TABLE_Z + 0.15]}
    if name == "place":
        return {"target": list(ZONES[goal.zone]), "frame": "map"}
    if name == "rl_place":
        return {"target": list(ZONES[goal.zone])}
    if name == "reset_arm":
        return {}
    raise ValueError(f"不支持的动作 {name}")


def verify(name, goal, before, after):
    if name == "navigate":
        return after.at(goal.dock)
    if name == "open":
        return after.drawer >= 0.20
    if name == "close":
        return abs(after.drawer) <= 0.03
    if name in ("pick", "rl_pick_move"):
        return (after.grasped(goal.item)
                and after.positions[goal.item][2] - before.positions[goal.item][2] >= 0.045)
    if name in ("place", "rl_place"):
        return after.placed(goal)
    return name == "reset_arm"  # auxiliary action, receipt only


def settled(goal, first, second):
    """Second sample guards against a transient hit while a released object rolls."""
    return (second.placed(goal)
            and dist(first.positions[goal.item], second.positions[goal.item]) < 0.01)


def disturbed(goal, initial, final):
    """Same console neighbours for both controllers, following learned/tasks.py."""
    objects = ("lemon", "pear", "soup_can", "cracker_box", "sugar_box", "coffee_can", "grocery_basket")
    return [k for k in objects if k != goal.item and k in initial.positions
            and (k not in final.positions or dist(initial.positions[k], final.positions[k]) > 0.02)]

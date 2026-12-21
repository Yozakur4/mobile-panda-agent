"""Map an approved console transfer to the two pretrained course skills.

No policy is loaded here. The course worker owns the checkpoints and the
simulator. The agent selects each action and checks live state before dispatch.
"""
from .world import Goal, TABLE_Z, World, ZONES


SKILLS = ("rl_pick_move", "rl_place")


def supports(goal: Goal) -> bool:
    # The course also trains on soup_can. Our placement checks cover fruit only.
    return (isinstance(goal, Goal) and goal.kind == "move" and goal.zone == "B"
            and goal.item in ("pear", "lemon"))


def eligible(goal: Goal, world: World) -> bool:
    """Check the pickup scene, even before navigation to the training dock."""
    if not supports(goal) or not isinstance(world, World):
        return False
    try:
        x, y, z = world.positions[goal.item]
        # XY bounds from skills/library/learned/tasks.py. The height window
        # excludes objects dropped below the console or already lifted.
        return (-3.46 <= x <= -3.30 and -1.62 <= y <= -1.26
                and TABLE_Z <= z < TABLE_Z + 0.08 and world.clear(goal))
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        return False


def params_for(name: str, goal: Goal) -> dict:
    """Build only course PPO parameters. Both skills expect map coordinates."""
    if name not in SKILLS or not supports(goal):
        raise ValueError("PPO 仅支持玄关台 B 区的梨或柠檬移放")
    xy = ZONES[goal.zone]
    if name == "rl_pick_move":
        return {"object": goal.item, "goal": [*xy, TABLE_Z + 0.15]}
    return {"target": list(xy)}

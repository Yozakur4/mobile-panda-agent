"""A minimal, task-local view of the course simulator's /mobile_panda/state."""
from dataclasses import dataclass
from math import dist, isfinite, pi, remainder

# Named poses in map coordinates. See scripts/demo_manipulation.py and
# skills/library/learned/tasks.py in the pinned course simulator.
DOCKS = {"console": (-2.95, -1.15, pi), "bench": (-2.78, -1.43, pi),
         "drawer": (-1.15, 1.83, 1.989)}
ZONES = {"A": (-3.40, -1.00), "B": (-3.31, -1.31)}
DRAWER = {"articulation": "kitchen_counter", "joint": "middle_slide_top"}
TABLE_Z = 0.918
ITEMS = {"梨": "pear", "柠檬": "lemon"}


@dataclass(frozen=True)
class Goal:
    kind: str
    item: str = ""
    zone: str = ""

    @property
    def dock(self) -> str:
        if self.kind == "move":
            return "bench" if self.zone == "B" else "console"
        return "console" if self.kind == "visit" else "drawer"


def _xyz(position):
    if len(position) != 3 or not all(isfinite(x) for x in position):
        raise ValueError("位姿应包含三个有限数值")
    return tuple(position)


@dataclass(frozen=True)
class World:
    trajectory: int
    base: tuple
    positions: dict
    drawer: float
    width: float
    tcp: tuple

    @classmethod
    def read(cls, raw: dict):
        try:
            pose = raw["base_pose"]
            base = _xyz([*pose["position"][:2], pose["yaw"]])
            drawer = raw["articulations"][DRAWER["articulation"]][DRAWER["joint"]]
            left, right = raw["gripper_width"]  # worker.snapshot sends qpos[-2:]
            width = left + right
            if not (isfinite(drawer) and isfinite(width)):
                raise ValueError("无效的抽屉或夹爪状态")
            positions = {k: _xyz(v["position"]) for k, v in raw["objects"].items()}
            return cls(raw["trajectory"], base, positions, drawer, width,
                       _xyz(raw["tcp_pose"]["position"]))
        except (KeyError, TypeError, AttributeError) as exc:
            raise ValueError(f"课程状态缺失或格式有误 {exc}") from exc

    def at(self, dock):
        x, y, yaw = DOCKS[dock]
        return (dist(self.base[:2], (x, y)) < 0.05
                and abs(remainder(self.base[2] - yaw, 2 * pi)) < 0.08)

    def grasped(self, item):
        # The bridge has no 'held' field. Combine this estimate with a skill receipt.
        xyz = self.positions[item]
        return (xyz[2] > TABLE_Z + 0.08 and dist(xyz, self.tcp) < 0.12
                and 0.002 < self.width < 0.078)

    def placed(self, goal):
        xyz = self.positions[goal.item]
        return (dist(xyz[:2], ZONES[goal.zone]) <= 0.04
                and TABLE_Z - 0.01 < xyz[2] < TABLE_Z + 0.08 and self.width > 0.065)

    def ppo_eligible(self, goal):
        if goal.kind != "move" or goal.zone != "B" or goal.item not in ITEMS.values():
            return False
        x, y, _ = self.positions[goal.item]
        return -3.46 <= x <= -3.30 and -1.62 <= y <= -1.26

    def clear(self, goal):
        return all(name == goal.item or dist(pos[:2], ZONES[goal.zone]) >= 0.10
                   for name, pos in self.positions.items() if 0.89 < pos[2] < 1.20)

    def summary(self, goal):
        """Task-relevant relations for the planner. No raw camera frames."""
        data = {"near": next((d for d in DOCKS if self.at(d)), None),
                "drawer_m": round(self.drawer, 3), "gripper_m": round(self.width, 3)}
        if goal.item:
            data.update(object_xyz=list(self.positions[goal.item]), near_gripper=self.grasped(goal.item),
                        target_clear=self.clear(goal), in_zone=self.placed(goal))
        return data

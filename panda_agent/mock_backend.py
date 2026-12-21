"""Deterministic protocol double. No physics, ROS, network, or model required."""
from copy import deepcopy
from uuid import uuid4

from .world import DRAWER, TABLE_Z


class MockBackend:
    def __init__(self, inject="none"):
        self.inject = inject
        self.held = None
        self.state = {
            "trajectory": 1, "steps": 0, "running": True,
            "base_pose": {"position": [-2.55, -1.95, 0.205], "yaw": 1.57},
            "objects": {"pear": {"position": [-3.42, -1.40, 0.953]},
                        "lemon": {"position": [-3.42, -1.55, 0.947]}},
            "articulations": {"kitchen_counter": {"middle_slide_top": 0.0}},
            "tcp_pose": {"position": [-2.55, -1.335, 1.09]}, "gripper_width": [0.04, 0.04],
        }

    def observe(self):
        return deepcopy(self.state)

    def execute(self, name, params, *, guard=None):
        if guard:
            guard(self.observe())
        state = self.state
        state["steps"] += 1

        def reply(success=True, message="ok"):
            return {"request_id": uuid4().hex, "success": success, "message": message, "info": {}}

        if self.inject == "timeout":
            raise TimeoutError("模拟回执超时，动作结果未知")
        if self.inject == "reject":
            self.inject = "none"
            return reply(False, "命令被拒绝")
        if name == "navigate":
            x, y, yaw = params["target"]
            state["base_pose"] = {"position": [x, y, 0.205], "yaw": yaw}
        elif name in ("pick", "rl_pick_move"):
            if self.inject == "miss":
                self.inject = "none"
                return reply(False, "模拟第一次空抓")
            if self.held:
                return reply(False, "夹爪已有物体")
            self.held = params["object"]
            obj = state["objects"][self.held]
            obj["position"] = list(params.get("goal", [*obj["position"][:2], TABLE_Z + 0.15]))
            state["tcp_pose"] = deepcopy(obj)
            state["gripper_width"] = [0.0225, 0.0225]
        elif name in ("place", "rl_place"):
            if not self.held:
                return reply(False, "夹爪为空")
            if self.inject == "false-success":
                return reply(message="模拟回执成功但物体没有移动")
            state["objects"][self.held]["position"] = [*params["target"], TABLE_Z + 0.034]
            state["gripper_width"] = [0.04, 0.04]
            self.held = None
        elif name in ("open", "close"):
            if self.held or params != DRAWER:
                return reply(False, "夹爪被占用或抽屉不匹配")
            state["articulations"]["kitchen_counter"]["middle_slide_top"] = 0.25 if name == "open" else 0.0
        elif name != "reset_arm":
            raise ValueError(f"未知技能 {name}")
        return reply()

    def close(self):
        pass

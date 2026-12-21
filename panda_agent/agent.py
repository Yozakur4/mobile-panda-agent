"""Single-robot skill loop; each high-level decision follows a fresh observation."""
from dataclasses import dataclass, field
from typing import Protocol

from .tool_registry import candidates
from .tools import disturbed, params_for, settled, stages, verify
from .world import Goal, World


class Backend(Protocol):
    def observe(self) -> dict: ...
    def execute(self, name: str, params: dict, *, guard=None) -> dict: ...
    def close(self) -> None: ...


@dataclass
class Episode:
    success: bool = False
    reason: str = ""
    events: list = field(default_factory=list)


def available(goal, state, actions, completed):
    """Recompute preconditions, including the open-before-close temporal constraint."""
    if not state.at(goal.dock):
        return ["navigate"]
    if goal.kind == "visit":
        return []
    if goal.kind == "move":
        if not state.clear(goal):
            raise ValueError("目标区域被占用，请检查场景")
        if completed:
            if not state.grasped(goal.item):
                raise ValueError("已失去持物证据，停止放置并检查夹爪")
            return [actions[1]]
        if actions[0] == "rl_pick_move" and not state.ppo_eligible(goal):
            raise ValueError("物体已离开 PPO 工作区")
        if state.width < 0.065:
            raise ValueError("夹爪未完全打开，无法确认空手")
        if not candidates(goal, state):
            raise ValueError("物体不在当前台面或抓取条件已变化")
        return [actions[0], "reset_arm", "navigate"]
    if state.width < 0.065:
        raise ValueError("开关抽屉需要空手")
    if goal.kind == "cycle" and not completed:
        return ["open", "reset_arm"]
    return [actions[-1], "reset_arm"]


def run(backend: Backend, goal: Goal, *, mode="react", model=None, strategy="classical",
        max_steps=10, emit=None, expected_trajectory=None) -> Episode:
    result = Episode()
    actions = stages(goal, strategy)
    completed = 0  # Only verified task stages advance this cursor.
    state = World.read(backend.observe())
    initial = state
    if expected_trajectory is not None and initial.trajectory != expected_trajectory:
        return Episode(reason="规划后场景已重置，终止本次任务")
    if goal.item and goal.item not in state.positions:
        raise ValueError(f"场景中找不到 {goal.item}")
    if strategy == "ppo" and not state.ppo_eligible(goal):
        raise ValueError("PPO 仅支持 B 区移放且物体须在训练工作区")
    if mode == "once":
        plan = ([] if state.at(goal.dock) else ["navigate"]) + actions
        if model and plan:
            plan = model.decide(goal, state.summary(goal), plan, [], once=True)

    for _ in range(max_steps):
        try:
            options = available(goal, state, actions, completed)
        except ValueError as exc:
            result.reason = str(exc)
            return result
        if not options:
            result.success, result.reason = True, "已到达"
            return result
        if mode == "once":
            if not plan:
                result.reason = "计划用尽，目标未完成"
                return result
            name = plan.pop(0)
        elif model:
            name = model.decide(goal, state.summary(goal), options, result.events, once=False)[0]
        else:
            # Deterministic offline policy. Recover from a missed grasp by homing first.
            missed = (result.events and not result.events[-1]["ok"]
                      and result.events[-1]["action"] in ("pick", "rl_pick_move"))
            name = "reset_arm" if missed and "reset_arm" in options else options[0]
        if name not in options:
            result.reason = f"不满足动作前置条件 {name}"
            return result

        def guard(raw):
            current = World.read(raw)
            if state.trajectory != current.trajectory:
                raise ValueError("思考期间场景已重置，停止下发")
            if goal.item and goal.item not in current.positions:
                raise ValueError("目标已不在场景中")
            if name not in available(goal, current, actions, completed):
                raise ValueError("状态已变化，动作不再可用")

        params = params_for(name, goal)
        if name == "navigate":
            subgoal = f"reach:{goal.dock}"
        else:
            subgoal = f"{goal.kind}:{completed + 1}:{actions[completed]}"
        event = dict(step_id=len(result.events) + 1, subgoal=subgoal, action=name,
                     params=params, before=state.summary(goal))
        stop = False
        try:
            receipt = backend.execute(name, params, guard=guard)
            event["rejected"] = (receipt.get("info") or {}).get("rejected") is True
            event["request_id"] = receipt.get("request_id")
            after = World.read(backend.observe())
            if goal.item and goal.item not in after.positions:
                raise ValueError("动作后状态缺少目标物体")
            ok = receipt["success"] is True and verify(name, goal, state, after)
            reset = after.trajectory != state.trajectory
            if ok and name in ("place", "rl_place"):
                sample = World.read(backend.observe())
                reset |= sample.trajectory != state.trajectory
                ok = settled(goal, after, sample)
                after = sample
            message = receipt.get("message", "")
            if reset:
                ok, stop, message = False, True, "仿真场景已重置"
                event["uncertain"] = True
            elif receipt["success"] and not ok:
                stop, message = True, "回执成功但状态复核未通过"
            elif ok and name in ("place", "rl_place"):
                moved = disturbed(goal, initial, after)
                if moved:
                    ok, stop, message = False, True, f"邻物位移超过 2 cm {moved}"
            elif not ok and name in ("place", "rl_place"):
                event["uncertain"] = True
                stop, message = True, f"放置后状态不确定，停止重复下发。{message}"
            event.update(ok=ok, message=message, after=after.summary(goal))
            state = after
        except (TimeoutError, ValueError) as exc:
            event.update(ok=False, message=str(exc), uncertain=True)
            stop = True
        result.events.append(event)
        if emit:
            emit(event)
        if not event["ok"]:
            if stop or mode == "once" or sum(not e["ok"] for e in result.events) >= 3:
                result.reason = event["message"] or "执行失败"
                return result
            continue
        if actions and name == actions[completed]:
            completed += 1
        if (goal.kind == "visit" and state.at(goal.dock)) or (actions and completed == len(actions)):
            result.success, result.reason = True, "目标已核验"
            return result
    result.reason = "达到动作上限"
    return result

"""A controls the allowed transfer methods. D's recommendation has no actuator access."""
from dataclasses import dataclass

from .contracts import Recommendation, StrategyTool, TrialContext
from .ppo_adapter import eligible
from .world import Goal, TABLE_Z, World


def candidates(goal: Goal, state: World) -> tuple[str, ...]:
    """Coarse preflight only. Docking and physical reach are checked by the skills."""
    pose = state.positions.get(goal.item)
    if (goal.kind != "move" or not pose or not state.clear(goal) or state.width < 0.065
            or not TABLE_Z <= pose[2] < TABLE_Z + 0.08):
        return ()
    return ("classical", "ppo") if eligible(goal, state) else ("classical",)


@dataclass(frozen=True)
class Choice:
    selected: str | None
    reason: str
    advice: Recommendation | None = None
    trajectory: int | None = None

    @property
    def recommended(self):
        return self.advice["recommended"] if self.advice else None


def select_transfer(goal: Goal, context: TrialContext, observe, tool: StrategyTool, model=None) -> Choice:
    """Select a complete pick/place pair, with at most one read-only consultation."""
    if goal.kind != "move":
        return Choice(None, "非移放任务，直接使用对应技能")
    before = World.read(observe())
    choice = _decide(goal, context, before, tool, model)
    if choice.selected is None:
        return choice

    # Fixed baselines must stop if ineligible. Never silently change experiment groups.
    fresh = World.read(observe())
    if fresh.trajectory != before.trajectory:
        return Choice(None, "决策期间场景重置，取消执行", choice.advice)
    allowed = candidates(goal, fresh)
    if choice.selected not in allowed:
        if context.group in ("ucb", "llm") and "classical" in allowed:
            return Choice("classical", "复核时 PPO 已不可用，改选传统策略", choice.advice, fresh.trajectory)
        return Choice(None, "复核时原策略已不可用，停止下发", choice.advice)
    return Choice(choice.selected, choice.reason, choice.advice, fresh.trajectory)


def _decide(goal, context, before, tool, model):
    options = candidates(goal, before)
    if not options:
        return Choice(None, "当前场景没有可用的移放策略")
    if context.group in ("classical", "ppo"):
        if context.group not in options:
            raise ValueError("固定策略不适用于当前物体、区域或初始状态")
        return Choice(context.group, "固定策略对照组")
    if context.group not in ("llm", "ucb") or (context.group == "llm" and model is None):
        raise ValueError("自主选择组需要配置模型")
    if len(options) == 1:
        return Choice(options[0], "只有一种策略可用，跳过咨询")

    # The model may decline consultation. The offline rule policy asks whenever eligible.
    choices = list(options)
    if context.group == "ucb":
        choices.append("consult")
    selected, reason = ("consult", "") if model is None else model.select_strategy(
        goal, before.summary(goal), choices, None)
    advice = None
    if selected == "consult" and "consult" in choices:
        advice = tool.recommend_strategy(context, options)
        if advice["recommended"] not in options:
            raise ValueError("推荐工具返回了候选范围外的策略")
        selected, reason = advice["recommended"], "规则规划器采纳建议"
        if model is not None:
            selected, reason = model.select_strategy(goal, before.summary(goal), list(options), advice)
    if selected not in options:
        raise ValueError("Agent 选择的策略无效")

    return Choice(selected, reason, advice)

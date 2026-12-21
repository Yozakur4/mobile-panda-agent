"""A's task runner. B provides the backend, D provides a replaceable StrategyTool."""
from dataclasses import asdict
from time import monotonic

from .agent import Backend, Episode, run
from .contracts import StrategyTool, TrialContext
from .tool_registry import Choice, select_transfer
from .world import Goal


def _retries(events):
    """A recovery motion or an unretried failure is not itself another attempt."""
    failed = set()
    retries = 0
    for event in events:
        action = event["action"]
        if action in failed:
            retries += 1
            failed.remove(action)
        if not event["ok"]:
            failed.add(action)
    return retries


def run_trial(backend: Backend, goal: Goal, context: TrialContext, tool: StrategyTool,
              *, model=None, max_steps=10, emit=None) -> dict:
    """One goal and at most one transfer. In-task recovery keeps the same trial ID."""
    if (context.item, context.zone) != (goal.item, goal.zone):
        raise ValueError("试次物体或区域与目标不一致")
    if (model is None) != (context.planner == "rule"):
        raise ValueError("规划器与实验组配置不一致")
    started = monotonic()
    choice = Choice(None, "尚未选定策略")
    events = []

    def send(event, **fields):
        row = {**asdict(context), "event": event, **fields}
        if emit is not None:
            emit(row)
        return row

    def on_step(event):
        events.append(event)
        send("step", **event)

    def finish(outcome, reason):
        attempted = any(e["action"] in ("pick", "rl_pick_move") and e.get("request_id")
                        and not e.get("rejected") for e in events)
        success = outcome == "success"
        recorded = False
        if attempted and outcome != "unknown":
            recorded = tool.record_result(context, choice.selected, success)
        return send("finish", recommended_strategy=choice.recommended,
                    selected_strategy=choice.selected, choice_reason=choice.reason,
                    outcome=outcome, success=success, reason=reason,
                    grasp_attempted=attempted, recorded=recorded,
                    disturbance=getattr(backend, "disturbance", False),
                    steps=len(events), retries=_retries(events),
                    seconds=round(monotonic() - started, 4))

    try:
        choice = select_transfer(goal, context, backend.observe, tool, model)
        send("start", goal=asdict(goal), strategy=choice.selected, choice_reason=choice.reason,
             recommended_strategy=choice.recommended, selected_strategy=choice.selected)
        if choice.advice:
            send("recommendation", **choice.advice)
        if goal.kind == "move" and choice.selected is None:
            result = Episode(reason=choice.reason)
        else:
            result = run(backend, goal, mode=context.mode, model=model, max_steps=max_steps,
                         strategy=choice.selected or "classical", emit=on_step,
                         expected_trajectory=choice.trajectory)
    except (ValueError, RuntimeError, OSError) as exc:
        finish("unknown", str(exc))
        raise
    outcome = "success" if result.success else "failure"
    if any(event.get("uncertain") for event in events):
        outcome = "unknown"
    return finish(outcome, result.reason)

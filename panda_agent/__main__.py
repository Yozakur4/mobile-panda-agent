"""Run an offline demo, or explicitly select the course ROS simulator."""
import argparse
from contextlib import closing
import json
import sqlite3
import sys
from uuid import uuid4

from .contracts import TrialContext
from .memory import PreferenceStore
from .mock_backend import MockBackend
from .planner import ChatPlanner, parse_task, resolve
from .ros_backend import RosBackend
from .strategy import ContextUCB
from .trial import run_trial


def arguments(argv):
    parser = argparse.ArgumentParser(description="移动机械臂单任务演示，默认离线运行")
    parser.add_argument("task", help="例如 把梨放到玄关台A区")
    parser.add_argument("--backend", choices=["mock", "ros"], default="mock")
    parser.add_argument("--planner", choices=["rule", "llm"], default="rule")
    parser.add_argument("--mode", choices=["once", "react"], default="react")
    parser.add_argument("--strategy", choices=["classical", "ppo", "llm", "ucb"], default="classical",
                        help="固定传统、固定 PPO、模型自主选择或 Agent 可咨询 UCB")
    parser.add_argument("--scenario", default="default", help="试验条件标签，按标签隔离策略统计")
    parser.add_argument("--inject", choices=["none", "miss", "reject", "timeout", "false-success", "shift"],
                        default="none", help="仅用于 mock")
    parser.add_argument("--correct", choices=["A", "B"], help="当前任务执行前改放区域")
    parser.add_argument("--user", default="default")
    parser.add_argument("--db", default="runs/agent.sqlite3")
    parser.add_argument("--timeout", type=float, default=120, help="ROS 单次等待秒数")
    parser.add_argument("--max-steps", type=int, default=10)
    args = parser.parse_args(argv)
    if args.backend == "ros" and args.inject != "none":
        parser.error("异常注入仅可用于 mock")
    if args.strategy == "llm" and args.planner != "llm":
        parser.error("--strategy llm 需要 --planner llm")
    if not args.scenario.strip():
        parser.error("--scenario 不能为空")
    if not 1 <= args.max_steps <= 50:
        parser.error("动作预算范围为 1 到 50")
    return args


def log(event, **fields):
    print(json.dumps({"event": event, **fields}, ensure_ascii=False, allow_nan=False), flush=True)


def main(argv=None):
    args = arguments(argv)
    try:
        model = ChatPlanner() if args.planner == "llm" else None
        task = parse_task(args.task, model)
        with closing(PreferenceStore(args.db)) as preferences:
            goal = resolve(task, preferences, args.user, args.correct)
            if goal.kind == "remember":
                preferences.remember(args.user, goal.item, goal.zone)
                log("preference_saved", item=goal.item, zone=goal.zone)
                return 0
        if args.strategy in ("ppo", "llm") and goal.kind != "move":
            raise ValueError("策略对照只支持移放任务")
        if args.inject == "shift" and goal.kind != "move":
            raise ValueError("移动物体干扰仅适用于移放任务")
        context = TrialContext(task_id=uuid4().hex, trial_id=uuid4().hex,
                               backend=args.backend, mode=args.mode, planner=args.planner,
                               group=args.strategy, inject=args.inject, item=goal.item,
                               zone=goal.zone, scenario=args.scenario)
        backend = (MockBackend(args.inject, shift_item=goal.item) if args.backend == "mock"
                   else RosBackend(args.timeout))
        with closing(backend), closing(ContextUCB(args.db)) as selector:
            def emit(row):
                if row["event"] == "finish" and row["recorded"]:
                    log("stats", task_id=context.task_id, trial_id=context.trial_id,
                        context=context.key, counts=selector.stats(context.key))
                log(**row)

            result = run_trial(backend, goal, context, selector, model=model,
                               max_steps=args.max_steps, emit=emit)
            return 0 if result["success"] else 1
    except (ValueError, RuntimeError, OSError, ImportError, sqlite3.Error) as exc:
        print(f"无法完成任务。{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

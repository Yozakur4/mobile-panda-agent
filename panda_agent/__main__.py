"""Run an offline demo, or explicitly select the course ROS simulator."""
import argparse
from contextlib import closing
from dataclasses import asdict
import json
import sqlite3
import sys
from time import monotonic

from .agent import run
from .memory import PreferenceStore
from .mock_backend import MockBackend
from .planner import ChatPlanner, parse_task, resolve
from .ros_backend import RosBackend
from .strategy import ContextUCB
from .world import World


def arguments(argv):
    parser = argparse.ArgumentParser(description="移动机械臂单任务演示，默认离线运行")
    parser.add_argument("task", help="例如 把梨放到玄关台A区")
    parser.add_argument("--backend", choices=["mock", "ros"], default="mock")
    parser.add_argument("--planner", choices=["rule", "llm"], default="rule")
    parser.add_argument("--mode", choices=["once", "react"], default="react")
    parser.add_argument("--strategy", choices=["classical", "ppo", "ucb"], default="classical")
    parser.add_argument("--inject", choices=["none", "miss", "reject", "timeout", "false-success"],
                        default="none", help="仅用于 mock")
    parser.add_argument("--correct", choices=["A", "B"], help="当前任务执行前改放区域")
    parser.add_argument("--user", default="default")
    parser.add_argument("--db", default="runs/agent.sqlite3")
    parser.add_argument("--timeout", type=float, default=120, help="ROS 单次等待秒数")
    parser.add_argument("--max-steps", type=int, default=10)
    args = parser.parse_args(argv)
    if args.backend == "ros" and args.inject != "none":
        parser.error("异常注入仅可用于 mock")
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
        if args.strategy != "classical" and (goal.kind != "move" or goal.zone != "B"):
            raise ValueError("PPO 和 UCB 对照仅支持玄关台 B 区移放")
        start = monotonic()
        backend = MockBackend(args.inject) if args.backend == "mock" else RosBackend(args.timeout)
        with closing(backend), closing(ContextUCB(args.db)) as selector:
            context = "/".join((args.backend, args.mode, args.planner, args.inject, goal.item, goal.zone))
            selected = args.strategy
            if selected == "ucb":
                world = World.read(backend.observe())
                if goal.item not in world.positions or not world.ppo_eligible(goal):
                    raise ValueError("两策略对照要求目标物体在共同工作区内")
                selected = selector.choose(context)
            log("start", backend=args.backend, mode=args.mode, planner=args.planner, goal=asdict(goal),
                strategy=selected, inject=args.inject)
            result = run(backend, goal, mode=args.mode, model=model, strategy=selected,
                         max_steps=args.max_steps, emit=lambda e: log("step", **e))
            if (args.strategy == "ucb" and not any(e.get("uncertain") for e in result.events)
                    and any(e["action"] in ("pick", "rl_pick_move") for e in result.events)):
                selector.record(context, selected, result.success)
                log("stats", context=context, counts=selector.stats(context))
            log("finish", success=result.success, reason=result.reason, steps=len(result.events),
                seconds=round(monotonic() - start, 3))
            return 0 if result.success else 1
    except (ValueError, RuntimeError, OSError, ImportError, sqlite3.Error) as exc:
        print(f"无法完成任务。{exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

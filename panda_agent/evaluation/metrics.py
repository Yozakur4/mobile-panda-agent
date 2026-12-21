"""Aggregate finish events without importing ROS or opening the agent database."""

from collections import defaultdict
from collections.abc import Iterable
import json
from math import isfinite
from statistics import fmean

from ..contracts import GROUP_FIELDS, STRATEGIES


def _validate(row):
    for key in ("trial_id", *GROUP_FIELDS):
        if not isinstance(row[key], str) or (key == "trial_id" and not row[key].strip()):
            raise ValueError(f"{key} 应为字符串，trial_id 不能为空")
    for key in ("recommended_strategy", "selected_strategy"):
        if row[key] is not None and row[key] not in STRATEGIES:
            raise ValueError(f"{key} 只接受 classical、ppo 或 null")
    for key in ("success", "grasp_attempted", "disturbance"):
        if type(row[key]) is not bool:
            raise ValueError(f"{key} 应为布尔值")
    if row["outcome"] not in ("success", "failure", "unknown") or row["success"] != (row["outcome"] == "success"):
        raise ValueError("outcome 无效或与 success 不一致")
    for key in ("steps", "retries"):
        if type(row[key]) is not int or row[key] < 0:
            raise ValueError(f"{key} 应为非负整数")
    seconds = row["seconds"]
    if type(seconds) not in (float, int) or not isfinite(seconds) or seconds < 0:
        raise ValueError("seconds 应为非负有限数")


def _rate(count, total):
    return count / total if total else None


def _metrics(rows):
    """Choices precede execution. Unknown outcomes count towards cost, not success rates."""
    recommended = [r for r in rows if r["recommended_strategy"] is not None]
    adopted = sum(r["selected_strategy"] == r["recommended_strategy"] for r in recommended)
    overrides = sum(r["selected_strategy"] is not None for r in recommended) - adopted
    successes = sum(r["success"] for r in rows)
    unknown = sum(r["outcome"] == "unknown" for r in rows)
    known = len(rows) - unknown
    disturbed = [r for r in rows if r["disturbance"]]
    recovered = sum(r["success"] for r in disturbed)
    disturbed_unknown = sum(r["outcome"] == "unknown" for r in disturbed)
    strategies = {}
    for name in STRATEGIES:
        chosen = [r for r in rows if r["selected_strategy"] == name]
        attempts = [r for r in chosen if r["grasp_attempted"] and r["outcome"] != "unknown"]
        wins = sum(r["success"] for r in attempts)
        strategies[name] = dict(
            recommendations=sum(r["recommended_strategy"] == name for r in recommended),
            adoptions=sum(r["recommended_strategy"] == name for r in chosen),
            selections=len(chosen), attempts=len(attempts), successes=wins,
            unknown=sum(r["grasp_attempted"] and r["outcome"] == "unknown" for r in chosen),
            success_rate=_rate(wins, len(attempts)),
        )
    return dict(
        trials=len(rows), successes=successes, failures=known - successes, unknown=unknown,
        success_rate=_rate(successes, known), recommendations=len(recommended), adoptions=adopted,
        adoption_rate=_rate(adopted, len(recommended)), overrides=overrides, strategies=strategies,
        disturbed=len(disturbed), recovered=recovered, disturbed_unknown=disturbed_unknown,
        recovery_rate=_rate(recovered, len(disturbed) - disturbed_unknown),
        avg_steps=fmean(r["steps"] for r in rows), avg_retries=fmean(r["retries"] for r in rows),
        avg_seconds=fmean(r["seconds"] for r in rows),
    )


def summarize(lines: Iterable[str]) -> dict:
    """Read JSONL, ignoring non-finish events. Conflicting IDs are data errors."""
    trials = {}
    duplicates = 0
    groups = defaultdict(list)
    for line_number, line in enumerate(lines, 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("每行应为 JSON 对象")
            if row.get("event") != "finish":
                continue
            _validate(row)
            trial_id = row["trial_id"]
            if trial_id in trials:
                if row != trials[trial_id]:
                    raise ValueError(f"trial_id {trial_id} 的多条结束记录不一致")
                duplicates += 1
                continue
            trials[trial_id] = row
            groups[tuple(row[key] for key in GROUP_FIELDS)].append(row)
        except KeyError as exc:
            raise ValueError(f"第 {line_number} 行缺少字段 {exc}") from exc
        except (ValueError, OverflowError) as exc:
            raise ValueError(f"第 {line_number} 行格式错误，{exc}") from exc
    return {
        "trials": len(trials),
        "duplicates": duplicates,
        "groups": [dict(zip(GROUP_FIELDS, key)) | _metrics(rows) for key, rows in groups.items()],
    }

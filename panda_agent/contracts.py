"""Shared A/D boundary. No CLI, model, ROS or database imports."""
from dataclasses import dataclass
import json
from typing import Protocol, Sequence, TypedDict


GROUP_FIELDS = ("backend", "group", "mode", "planner", "inject", "scenario", "item", "zone")
STRATEGIES = ("classical", "ppo")


@dataclass(frozen=True)
class TrialContext:
    task_id: str
    trial_id: str
    backend: str = "mock"
    mode: str = "react"
    planner: str = "rule"
    group: str = "ucb"
    inject: str = "none"
    item: str = ""
    zone: str = ""
    scenario: str = "default"

    def __post_init__(self):
        for value in (self.task_id, self.trial_id):
            if not isinstance(value, str) or not value.strip():
                raise ValueError("task_id 和 trial_id 不能为空")

    @property
    def key(self) -> str:
        # Identifiers are for joining events and deduplication, never for UCB grouping.
        return json.dumps([getattr(self, field) for field in GROUP_FIELDS], separators=(",", ":"))


class Recommendation(TypedDict):
    recommended: str
    statistics: dict
    reason: str


class StrategyTool(Protocol):
    def recommend_strategy(self, context: TrialContext, candidates: Sequence[str]) -> Recommendation: ...
    def record_result(self, context: TrialContext, strategy: str, success: bool) -> bool: ...

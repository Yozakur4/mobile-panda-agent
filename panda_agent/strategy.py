"""UCB1 over two interchangeable strategies, with separate counts per context."""
from collections.abc import Sequence
from math import log, sqrt
from pathlib import Path

from .contracts import STRATEGIES, Recommendation, TrialContext
from .memory import open_database


class ContextUCB:
    def __init__(self, path: str | Path):
        self._db = open_database(path)
        self._db.execute("""
            CREATE TABLE IF NOT EXISTS strategy_stats (
                context TEXT NOT NULL, strategy TEXT NOT NULL,
                attempts INTEGER NOT NULL, successes INTEGER NOT NULL,
                PRIMARY KEY (context, strategy)
            )
        """)
        self._db.execute("""
            CREATE TABLE IF NOT EXISTS counted_trials (trial_id TEXT PRIMARY KEY NOT NULL)
        """)

    def stats(self, context: str) -> dict:
        rows = self._db.execute(
            "SELECT strategy, attempts, successes FROM strategy_stats WHERE context = ?",
            (context,),
        )
        result = {name: dict(attempts=0, successes=0, success_rate=None) for name in STRATEGIES}
        for name, attempts, successes in rows:
            result[name] = dict(attempts=attempts, successes=successes,
                                success_rate=successes / attempts)
        return result

    def choose(self, context: str) -> str:
        return self._recommend(context, STRATEGIES)["recommended"]

    def recommend_strategy(self, context: TrialContext, candidates: Sequence[str]) -> Recommendation:
        """Read the current statistics without reserving a trial or issuing any action."""
        if not isinstance(context, TrialContext):
            raise TypeError("context must be a TrialContext")
        if (not isinstance(candidates, Sequence) or isinstance(candidates, (str, bytes))
                or not candidates or any(name not in STRATEGIES for name in candidates)):
            raise ValueError("候选策略必须是非空列表，只能包含 classical 或 ppo")
        return self._recommend(context.key, candidates)

    def _recommend(self, key: str, candidates: Sequence[str]) -> Recommendation:
        stats = self.stats(key)
        total = sum(arm["attempts"] for arm in stats.values())
        # Stable order also breaks ties independently of the caller's candidate order.
        allowed = {name: stats[name] for name in STRATEGIES if name in candidates}
        for arm in allowed.values():
            n = arm["attempts"]
            arm["ucb_score"] = arm["success_rate"] + sqrt(2 * log(total) / n) if n else None
        for name, arm in allowed.items():
            if not arm["attempts"]:
                return Recommendation(recommended=name, statistics=allowed,
                                      reason=f"当前情境尚未尝试 {name}，优先探索。")
        best = max(allowed, key=lambda name: allowed[name]["ucb_score"])
        return Recommendation(recommended=best, statistics=allowed,
                              reason=f"{best} 的成功率加探索奖励后，UCB1 分数最高。")

    def record(self, context: str, strategy: str, success: bool) -> None:
        """Legacy API for callers without trial IDs. Each call counts once."""
        self._record(context, strategy, success, trial_id=None)

    def record_result(self, context: TrialContext, strategy: str, success: bool) -> bool:
        """Count the executed strategy once per trial, even if it differs from the advice."""
        if not isinstance(context, TrialContext):
            raise TypeError("context must be a TrialContext")
        return self._record(context.key, strategy, success, context.trial_id)

    def _record(self, context: str, strategy: str, success: bool, trial_id: str | None) -> bool:
        if strategy not in STRATEGIES:
            raise ValueError(f"unknown strategy: {strategy}")
        if not isinstance(success, bool):
            raise TypeError("success must be a boolean")
        # Reserve the ID and update totals in one transaction, so either both persist or neither.
        with self._db:
            if trial_id is not None:
                inserted = self._db.execute(
                    "INSERT INTO counted_trials (trial_id) VALUES (?) ON CONFLICT DO NOTHING",
                    (trial_id,),
                )
                if not inserted.rowcount:
                    return False
            self._db.execute("""
                INSERT INTO strategy_stats (context, strategy, attempts, successes)
                VALUES (?, ?, 1, ?)
                ON CONFLICT (context, strategy) DO UPDATE SET
                    attempts = attempts + 1,
                    successes = successes + excluded.successes
            """, (context, strategy, int(success)))
        return True

    def close(self) -> None:
        self._db.close()

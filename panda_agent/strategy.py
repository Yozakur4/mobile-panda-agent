"""UCB1 over two interchangeable strategies, with separate counts per context."""
from math import log, sqrt
from pathlib import Path

from .memory import open_database


STRATEGIES = ("classical", "ppo")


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
        """Try each strategy once before trading off success rate and uncertainty."""
        stats = self.stats(context)
        for name in STRATEGIES:
            if stats[name]["attempts"] == 0:
                return name
        total = sum(stats[name]["attempts"] for name in STRATEGIES)

        def score(name):
            arm = stats[name]
            return arm["success_rate"] + sqrt(2 * log(total) / arm["attempts"])

        return max(STRATEGIES, key=score)

    def record(self, context: str, strategy: str, success: bool) -> None:
        """Update only the strategy actually executed, once its result is known."""
        if strategy not in STRATEGIES:
            raise ValueError(f"unknown strategy: {strategy}")
        if not isinstance(success, bool):
            raise TypeError("success must be a boolean")
        with self._db:
            self._db.execute("""
                INSERT INTO strategy_stats (context, strategy, attempts, successes)
                VALUES (?, ?, 1, ?)
                ON CONFLICT (context, strategy) DO UPDATE SET
                    attempts = attempts + 1,
                    successes = successes + excluded.successes
            """, (context, strategy, int(success)))

    def close(self) -> None:
        self._db.close()

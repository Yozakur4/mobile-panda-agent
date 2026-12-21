"""Generate real mock-backend JSONL for A/D integration without modifying runs/."""
from pathlib import Path
from tempfile import TemporaryDirectory

from panda_agent.__main__ import main


def demo():
    # The paired runs share history only within the same condition. The second
    # recommendation is PPO. Under shift the Agent must override it.
    cases = [
        ("B", "none", "react", 0),
        ("B", "none", "react", 0),
        ("B", "shift", "react", 0),
        ("B", "shift", "react", 0),
        ("A", "none", "react", 0),
        ("B", "reject", "once", 1),
        ("B", "timeout", "react", 1),
        ("B", "miss", "once", 1),
        ("B", "miss", "react", 0),
    ]
    with TemporaryDirectory() as folder:
        for zone, inject, mode, expected in cases:
            status = main([f"把梨放到{zone}区", "--strategy", "ucb", "--mode", mode,
                           "--inject", inject, "--db", str(Path(folder) / "demo.sqlite3")])
            if status != expected:
                raise SystemExit(f"{zone}/{inject}/{mode} 预期退出码 {expected}，实际为 {status}")


if __name__ == "__main__":
    demo()

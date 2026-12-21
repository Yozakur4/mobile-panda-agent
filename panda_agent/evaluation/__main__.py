"""Summarize a JSONL file or a stream from stdin."""

import argparse
from contextlib import nullcontext
import json
import sys

from .metrics import summarize


def main(argv=None):
    parser = argparse.ArgumentParser(description="汇总移动机械臂试次，输出 JSON")
    parser.add_argument("file", metavar="FILE", help="JSONL 日志文件，使用 - 从标准输入读取")
    args = parser.parse_args(argv)
    try:
        source = nullcontext(sys.stdin) if args.file == "-" else open(args.file, encoding="utf-8")
        with source as lines:
            report = summarize(lines)
        print(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2))
    except (OSError, ValueError, OverflowError) as exc:
        print(f"无法汇总 {args.file}，{exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

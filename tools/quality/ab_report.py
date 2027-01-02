"""AB試聴の記録JSONからプリセット・モデル対別の集計を出力する。"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from pareto_eval import summarize_blind_ab_pairs


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("trials", type=Path, help="試聴記録のJSON配列")
    args = parser.parse_args()
    try:
        trials = json.loads(args.trials.read_text(encoding="utf-8"))
        if not isinstance(trials, list) or not all(isinstance(t, dict) for t in trials):
            raise ValueError("試聴記録はオブジェクトの配列で指定してください。")
        report = summarize_blind_ab_pairs(trials)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

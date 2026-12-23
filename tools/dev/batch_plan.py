"""バッチ計画(artifacts/batch-plan.json)を作る・表示する・新しいバッチへ切り替える。

使い方:
  python3 tools/dev/batch_plan.py init --batch-id ID --issue N --branch BRANCH [--under-eight-reason 理由]
  python3 tools/dev/batch_plan.py show
  python3 tools/dev/batch_plan.py reset --batch-id ID [--under-eight-reason 理由]

- 計画ファイルの既定: 環境変数 YOURSINGER_BATCH_PLAN、なければ artifacts/batch-plan.json
- init: 同じ batch_id の計画に独立単位を1件追記する。計画が無ければ作る。別の batch_id が残っている時は拒否する
- show: 計画と、台帳で起動済みの件数を表示する
- reset: units を空にした新しい計画に切り替える（前のバッチの台帳は batch_id が違うので数えない）
- 独立単位が8件未満のバッチは --under-eight-reason が必要。フック(.claude/hooks/delegate_impl.py)がこの計画で起動件数を止める
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_PLAN = "artifacts/batch-plan.json"
DEFAULT_LEDGER = "artifacts/agent-ledger.jsonl"
PLAN_ENV = "YOURSINGER_BATCH_PLAN"
LEDGER_ENV = "YOURSINGER_AGENT_LEDGER"
MIN_UNITS = 8


# {
#   "責務": {
#     "plan_path": "計画ファイルの実際のパスを決める"
#   },
#   "処理": [
#     "環境変数 YOURSINGER_BATCH_PLAN、なければ既定の artifacts/batch-plan.json を使う",
#     "相対パスはリポジトリのルート基準にする"
#   ],
#   "引数": {
#     "value": "指定されたパス（None なら既定）"
#   },
#   "戻り値": {
#     "path": "計画ファイルの絶対パス"
#   }
# }
def plan_path(value: str | None = None) -> Path:
    raw = value or os.environ.get(PLAN_ENV) or DEFAULT_PLAN
    path = Path(raw)
    return path if path.is_absolute() else ROOT / path


# {
#   "責務": {
#     "ledger_path": "台帳の実際のパスを決める"
#   },
#   "処理": [
#     "環境変数 YOURSINGER_AGENT_LEDGER、なければ既定の台帳を使う",
#     "相対パスはリポジトリのルート基準にする"
#   ],
#   "戻り値": {
#     "path": "台帳の絶対パス"
#   }
# }
def ledger_path() -> Path:
    raw = os.environ.get(LEDGER_ENV) or DEFAULT_LEDGER
    path = Path(raw)
    return path if path.is_absolute() else ROOT / path


# {
#   "責務": {
#     "load_plan": "計画ファイルを読む"
#   },
#   "処理": [
#     "ファイルが無ければ None を返す",
#     "JSON の辞書として読み、units がリストか確かめる"
#   ],
#   "引数": {
#     "path": "計画ファイルのパス"
#   },
#   "戻り値": {
#     "plan": "計画の辞書。ファイルが無ければ None"
#   },
#   "エラー": "読めない時や形式が違う時は ValueError を出す（呼び出し側で扱う）"
# }
def load_plan(path: Path) -> dict | None:
    if not path.exists():
        return None
    plan = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(plan, dict) or not isinstance(plan.get("units"), list):
        raise ValueError(f"計画の形式が正しくありません: {path}")
    return plan


# {
#   "責務": {
#     "save_plan": "計画ファイルを書く"
#   },
#   "処理": [
#     "親フォルダを作る",
#     "JSON として書く"
#   ],
#   "引数": {
#     "path": "保存先のパス",
#     "plan": "計画の辞書"
#   },
#   "戻り値": {},
#   "副作用": {
#     "file": "計画ファイルを上書きする"
#   }
# }
def save_plan(path: Path, plan: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# {
#   "責務": {
#     "count_started": "台帳で指定バッチの起動許可件数を数える"
#   },
#   "処理": [
#     "台帳が無ければ 0 とする",
#     "kind=agent かつ decision=allow かつ batch_id が一致する行を数える"
#   ],
#   "引数": {
#     "batch_id": "バッチの識別子"
#   },
#   "戻り値": {
#     "count": "起動済みの件数"
#   }
# }
def count_started(batch_id: str) -> int:
    path = ledger_path()
    if not path.exists():
        return 0
    count = 0
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("kind") == "agent" and row.get("decision") == "allow":
            count += row.get("batch_id") == batch_id
    return count


# {
#   "責務": {
#     "cmd_init": "独立単位を1件追記する（計画が無ければ作る）"
#   },
#   "処理": [
#     "同じ batch_id の計画だけに追記する",
#     "issue の重複を拒否する",
#     "理由が指定されたら上書きする"
#   ],
#   "引数": {
#     "args": "解析済みの引数"
#   },
#   "戻り値": {
#     "exit_code": "終了コード。拒否した時は 1"
#   },
#   "副作用": {
#     "file": "計画ファイルを書く"
#   },
#   "エラー": "別の batch_id が残っている、issue が重複している時は 1 を返し、理由を標準エラーに出す"
# }
def cmd_init(args: argparse.Namespace) -> int:
    path = plan_path(args.plan)
    plan = load_plan(path) or {"batch_id": args.batch_id, "units": [], "under_eight_reason": ""}
    if plan.get("batch_id") != args.batch_id:
        print(
            f"計画の batch_id が {plan.get('batch_id')!r} のままです。新しいバッチは reset で切り替えてください。",
            file=sys.stderr,
        )
        return 1
    if any(unit.get("issue") == args.issue for unit in plan["units"]):
        print(f"Issue #{args.issue} は既に登録されています。", file=sys.stderr)
        return 1
    plan["units"].append({"issue": args.issue, "branch": args.branch})
    if args.under_eight_reason is not None:
        plan["under_eight_reason"] = args.under_eight_reason
    save_plan(path, plan)
    print(f"登録しました: batch_id={args.batch_id} units={len(plan['units'])}件")
    return 0


# {
#   "責務": {
#     "cmd_show": "計画と起動済み件数を表示する"
#   },
#   "処理": [
#     "計画を読んで JSON で表示する",
#     "台帳の起動済み件数を添える"
#   ],
#   "引数": {
#     "args": "解析済みの引数"
#   },
#   "戻り値": {
#     "exit_code": "終了コード。計画が無ければ 1"
#   }
# }
def cmd_show(args: argparse.Namespace) -> int:
    path = plan_path(args.plan)
    plan = load_plan(path)
    if plan is None:
        print(f"計画がありません: {path}", file=sys.stderr)
        return 1
    plan["started"] = count_started(plan.get("batch_id"))
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    return 0


# {
#   "責務": {
#     "cmd_reset": "新しい空のバッチ計画に切り替える"
#   },
#   "処理": [
#     "batch_id と理由で units が空の計画を作って上書きする"
#   ],
#   "引数": {
#     "args": "解析済みの引数"
#   },
#   "戻り値": {
#     "exit_code": "終了コード"
#   },
#   "副作用": {
#     "file": "計画ファイルを上書きする"
#   }
# }
def cmd_reset(args: argparse.Namespace) -> int:
    path = plan_path(args.plan)
    plan = {
        "batch_id": args.batch_id,
        "units": [],
        "under_eight_reason": args.under_eight_reason or "",
    }
    save_plan(path, plan)
    print(f"新しいバッチに切り替えました: batch_id={args.batch_id}")
    return 0


# {
#   "責務": {
#     "parse_args": "コマンドライン引数を解析する"
#   },
#   "処理": [
#     "サブコマンドと各オプションを定義する"
#   ],
#   "引数": {
#     "argv": "引数リスト（None なら sys.argv）"
#   },
#   "戻り値": {
#     "args": "解析結果"
#   }
# }
def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="バッチ計画(並列単位の登録)を管理する")
    parser.add_argument(
        "--plan", default=None, help="計画ファイルのパス（既定: artifacts/batch-plan.json）"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    init = sub.add_parser("init", help="独立単位を1件追記する")
    init.add_argument("--batch-id", required=True)
    init.add_argument("--issue", type=int, required=True)
    init.add_argument("--branch", required=True)
    init.add_argument("--under-eight-reason", default=None, help=f"{MIN_UNITS}件未満の理由")
    init.set_defaults(func=cmd_init)

    show = sub.add_parser("show", help="計画と起動済み件数を表示する")
    show.set_defaults(func=cmd_show)

    reset = sub.add_parser("reset", help="新しいバッチへ切り替える")
    reset.add_argument("--batch-id", required=True)
    reset.add_argument("--under-eight-reason", default=None)
    reset.set_defaults(func=cmd_reset)
    return parser.parse_args(argv)


# {
#   "責務": {
#     "main": "コマンドを実行する"
#   },
#   "処理": [
#     "引数を解析し、サブコマンドを呼ぶ"
#   ],
#   "引数": {
#     "argv": "引数リスト（None なら sys.argv）"
#   },
#   "戻り値": {
#     "exit_code": "終了コード"
#   }
# }
def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())

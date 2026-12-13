"""サブエージェントの使い方を台帳から集計し、目安から外れていないかを検査する。

使い方: python tools/dev/agent_usage.py [--ledger PATH]

- 台帳の既定: 環境変数 YOURSINGER_AGENT_LEDGER、なければ artifacts/agent-ledger.jsonl
- kind="agent" かつ decision="allow" の実装担当3種（haiku/sonnet/opus）を数える
- sonnet と opus が目安を超えたときだけ警告する（haiku は多くても問題にしない）
- kind="edit" かつ decision="deny" の件数（主担当の直接編集の拒否）を表示する
- 目安超過があれば終了コード1、なければ0。台帳がなければ0
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_LEDGER = "artifacts/agent-ledger.jsonl"
LEDGER_ENV = "YOURSINGER_AGENT_LEDGER"
OTHER = "その他"

# 実装担当の種別と、台帳の model に含まれるべき語（小文字）。
IMPLEMENTERS = {
    "implementer": "haiku",
    "implementer-sonnet": "sonnet",
    "implementer-opus": "opus",
}

# 実装担当の起動に対する割合の目安（%）。
# 理由: 作業の大半を安価な haiku に任せる方針のため、haiku は下限（60%以上）を目安として
# 示すだけで警告しない。sonnet は複数ファイル・難しい不具合に限るため上限30%、
# opus は設計をまたぐ難所に限るため上限10%を超えたときだけ警告する。
TARGET_PERCENT = {
    "haiku": {"min": 60.0},
    "sonnet": {"max": 30.0},
    "opus": {"max": 10.0},
}


# {
#   責務: [parse_args: コマンドライン引数を解析する]
#   処理: [--ledger を受け取り、省略時は未指定のままにする]
#   引数: [argv: 引数リスト（None なら sys.argv）]
#   戻り値: [argparse.Namespace: ledger 属性（文字列または None）]
# }
def parse_args(argv: list[str] | None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="サブエージェント利用の台帳を集計する")
    parser.add_argument("--ledger", default=None, help="台帳のパス")
    return parser.parse_args(argv)


# {
#   責務: [resolve_ledger_path: 台帳の実際のパスを決める]
#   処理: [--ledger、環境変数、既定値の順に採用し、相対パスはリポジトリのルート基準にする]
#   引数: [cli_value: --ledger の値（なければ None）]
#   戻り値: [Path: 台帳の絶対パス]
# }
def resolve_ledger_path(cli_value: str | None) -> Path:
    value = cli_value or os.environ.get(LEDGER_ENV) or DEFAULT_LEDGER
    path = Path(value)
    if not path.is_absolute():
        path = ROOT / path
    return path


# {
#   責務: [read_ledger: 台帳を1行ずつ読み、JSONとして解釈できた行を返す]
#   処理: [空行と壊れた行を飛ばし、壊れた行の数を別に返す]
#   引数: [path: 台帳のパス]
#   戻り値: [tuple[list[dict], int]: (行ごとの辞書一覧, 読めなかった行数)]
# }
def read_ledger(path: Path) -> tuple[list[dict], int]:
    rows: list[dict] = []
    broken = 0
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            text = line.strip()
            if not text:
                continue
            try:
                value = json.loads(text)
            except json.JSONDecodeError:
                broken += 1
                continue
            if isinstance(value, dict):
                rows.append(value)
            else:
                broken += 1
    return rows, broken


# {
#   責務: [classify_implementer: 実装担当の起動行を種別名へ分類する]
#   処理: [subagent_type が実装担当3種で、model がその種別のモデルを含むときだけ種別名を返し、それ以外は「その他」]
#   引数: [row: 台帳の1行]
#   戻り値: [str: implementer / implementer-sonnet / implementer-opus / その他]
# }
def classify_implementer(row: dict) -> str:
    subagent_type = row.get("subagent_type")
    model = row.get("model")
    if subagent_type not in IMPLEMENTERS or not isinstance(model, str):
        return OTHER
    expected = IMPLEMENTERS[subagent_type]
    if expected not in model.lower():
        return OTHER
    return subagent_type


# {
#   責務: [count_agents: 許可された実装担当の起動を種別ごとに数える]
#   処理: [kind="agent" かつ decision="allow" の行を classify_implementer で分類して集計する]
#   引数: [rows: 台帳の行一覧]
#   戻り値: [Counter: 種別名（implementer など、その他を含む）から件数への集計]
# }
def count_agents(rows: list[dict]) -> Counter:
    counts: Counter = Counter()
    for row in rows:
        if row.get("kind") == "agent" and row.get("decision") == "allow":
            counts[classify_implementer(row)] += 1
    return counts


# {
#   責務: [count_direct_edit_denials: 主担当の直接編集の拒否件数を数える]
#   処理: [kind="edit" かつ decision="deny" の行を数える]
#   引数: [rows: 台帳の行一覧]
#   戻り値: [int: 拒否件数]
# }
def count_direct_edit_denials(rows: list[dict]) -> int:
    return sum(1 for row in rows if row.get("kind") == "edit" and row.get("decision") == "deny")


# {
#   責務: [share_percent: 実装担当の合計に対する割合を計算する]
#   処理: [合計が0なら0.0を返し、それ以外は件数÷合計×100を返す]
#   引数: [count: 対象種別の件数, total: 実装担当3種の合計]
#   戻り値: [float: 割合（%）]
# }
def share_percent(count: int, total: int) -> float:
    if total == 0:
        return 0.0
    return count * 100.0 / total


# {
#   責務: [judge: 割合が目安の範囲内かを判定する]
#   処理: [haiku は警告しない。sonnet と opus は上限超過のとき警告にする]
#   引数: [model: haiku/sonnet/opus, percent: 割合（%）]
#   戻り値: [str: "OK" または "警告"（haiku は "参考"）]
# }
def judge(model: str, percent: float) -> str:
    target = TARGET_PERCENT[model]
    if "max" in target:
        return "OK" if percent <= target["max"] else "警告"
    return "OK" if percent >= target["min"] else "参考（下限未満）"


# {
#   責務: [render_report: 集計結果を日本語の短い表の文字列にする]
#   処理: [種別ごとの件数と割合、目安との比較、直接編集の拒否件数を組み立てる]
#   引数: [counts: 種別ごとの件数, denials: 直接編集の拒否件数, broken: 読めなかった行数]
#   戻り値: [tuple[str, bool]: (表の本文, 目安超過があるか)]
# }
def render_report(counts: Counter, denials: int, broken: int) -> tuple[str, bool]:
    total = sum(counts[name] for name in IMPLEMENTERS)
    lines = ["サブエージェント利用の集計（kind=agent, decision=allow）", ""]
    lines.append(f"{'種別':<20}{'件数':>8}{'割合':>10}  目安")
    warned = False
    for name, model in IMPLEMENTERS.items():
        count = counts[name]
        percent = share_percent(count, total)
        status = judge(model, percent)
        if status == "警告":
            warned = True
        target = TARGET_PERCENT[model]
        goal = f"{target['max']:.0f}%以下" if "max" in target else f"{target['min']:.0f}%以上"
        lines.append(f"{name:<20}{count:>8}{percent:>9.1f}%  {goal} -> {status}")
    other = counts[OTHER]
    lines.append(f"{OTHER:<20}{other:>8}{'-':>10}  対象外（比較しない）")
    lines.append("")
    lines.append(f"実装担当の合計: {total}件")
    lines.append(f"主担当の直接編集（拒否）: {denials}件（目標0件）")
    if broken:
        lines.append(f"読めなかった台帳の行: {broken}件")
    lines.append("判定: " + ("目安超過あり（警告）" if warned else "目安内"))
    return "\n".join(lines), warned


# {
#   責務: [main: 台帳を読み、集計表を出力して終了コードを返す]
#   処理: [台帳の有無を確認し、なければ案内して0を返す。あれば集計し、目安超過なら1を返す]
#   引数: [argv: 引数リスト（None なら sys.argv）]
#   戻り値: [int: 終了コード（0: 目安内または台帳なし、1: 目安超過）]
# }
def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    path = resolve_ledger_path(args.ledger)
    if not path.is_file():
        print("台帳がありません")
        return 0
    rows, broken = read_ledger(path)
    counts = count_agents(rows)
    denials = count_direct_edit_denials(rows)
    report, warned = render_report(counts, denials, broken)
    print(report)
    return 1 if warned else 0


if __name__ == "__main__":
    sys.exit(main())

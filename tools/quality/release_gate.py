"""基準経路と候補経路の評価報告を比べ、候補を既定にしてよいかを決めるゲート。

既定では候補を使わない。候補は、全評価分割・全指標で実測が足り、重大退行がなく、
改善が示され、かつ policy で候補の有効化を明示した場合だけ選ばれる。
数値の閾値は呼び出し側の policy で与え、このファイルでは既定値を置かない。
"""

from __future__ import annotations

import argparse
import json
import math
import sys
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import gold_schema

GATE_VERSION = "1"
# 指標ごとの向きと、その指標を集計する指標群(evaluate.py の task 名)。True は小さいほど良い。
METRIC_SPEC = {
    "raw_pitch_accuracy": ("f0", False),
    "voicing_recall": ("f0", False),
    "voicing_precision": ("f0", False),
    "gross_pitch_error": ("f0", True),
    "octave_error": ("f0", True),
    "cer": ("cer", True),
}
# 報告の対象外で、このゲートでは測れない領域。結果に毎回載せ、改善確定と読めないようにする。
UNMEASURED_AREAS = (
    "speaker_der_jer",
    "speech_singing_macro_f1_abstain",
    "residual_bgm_voice_quality",
    "speaker_similarity",
    "generated_talk_and_singing",
    "vram_time_size_profiles",
)
IDENTITY_KEYS = ("set_id", "set_version", "manifest_sha256", "metric_version")


# {
#   "責務": "check_policy: 事前登録された判定条件を確認する",
#   "処理": ["最少実測数を正の整数にする", "分割を既知の名前に限る", "許容差を既知の指標に限り、有限の非負値にする"],
#   "引数": ["policy: 判定条件の辞書"],
#   "戻り値": ["policy: 確認済みの辞書"],
#   "エラー": ["不正な場合 ValueError。既定値は補わない"]
# }
def check_policy(policy: object) -> dict:
    if not isinstance(policy, dict):
        raise ValueError("policy がオブジェクトではありません。")
    minimum, splits, margins = (
        policy.get("min_measured"),
        policy.get("splits"),
        policy.get("margins"),
    )
    if not isinstance(minimum, int) or isinstance(minimum, bool) or minimum < 1:
        raise ValueError("min_measured は1以上の整数で指定してください。")
    if (
        not isinstance(splits, list)
        or not splits
        or any(x not in gold_schema.SPLITS for x in splits)
    ):
        raise ValueError("splits は評価分割の空でない一覧にしてください。")
    if not isinstance(margins, dict) or not margins:
        raise ValueError("margins は空でない指標名の辞書にしてください。")
    for name, value in margins.items():
        if name not in METRIC_SPEC:
            raise ValueError(f"未対応の指標です: {name}")
        valid = isinstance(value, (int, float)) and not isinstance(value, bool)
        if not valid or not math.isfinite(value) or value < 0:
            raise ValueError(f"{name} の許容差は0以上の有限値にしてください。")
    if not isinstance(policy.get("candidate_enabled", False), bool):
        raise ValueError("candidate_enabled は真偽値にしてください。")
    return policy


# {
#   "責務": "check_reports: 基準と候補が同じ評価データ・同じ指標版の報告か確認する",
#   "処理": ["識別子の項目を比べる", "食い違えば拒否する"],
#   "引数": ["baseline: 基準の報告", "candidate: 候補の報告"],
#   "戻り値": [],
#   "エラー": ["評価データや指標版が違う場合 ValueError"]
# }
def check_reports(baseline: object, candidate: object) -> None:
    if not isinstance(baseline, dict) or not isinstance(candidate, dict):
        raise ValueError("評価報告がオブジェクトではありません。")
    for key in IDENTITY_KEYS:
        if baseline.get(key) is None or baseline.get(key) != candidate.get(key):
            raise ValueError(f"基準と候補の {key} が一致しません。")


# {
#   "責務": "_judge_cell: 1つの分割・指標について、基準と候補を比べて状態を決める",
#   "処理": ["両方の実測数が最少数に届かなければ未検証", "悪化方向の差が許容差を超えれば退行", "改善方向に許容差を超えれば改善", "failure_rate が増えても退行"],
#   "引数": ["base: 基準の分割集計", "cand: 候補の分割集計", "name: 指標名", "minimum: 最少実測数", "margin: 許容差"],
#   "戻り値": ["cell: 状態と数値の辞書"]
# }
def _judge_cell(base: dict, cand: dict, name: str, minimum: int, margin: float) -> dict:
    task, lower_better = METRIC_SPEC[name]
    b_measured = base[task]["statuses"]["measured"]
    c_measured = cand[task]["statuses"]["measured"]
    b_value = base[task].get("rates", {}).get(name)
    c_value = cand[task].get("rates", {}).get(name)
    cell = {
        "metric": name,
        "baseline": b_value,
        "candidate": c_value,
        "measured": [b_measured, c_measured],
    }
    if b_measured < minimum or c_measured < minimum or b_value is None or c_value is None:
        cell["state"] = "unverified"
        return cell
    b_fail, c_fail = base[task]["failure_rate"], cand[task]["failure_rate"]
    if c_fail is not None and c_fail > (b_fail or 0.0):
        cell["state"] = "regression"
        cell["reason"] = "失敗率が基準より増えました。"
        return cell
    worse = (c_value - b_value) if lower_better else (b_value - c_value)
    if worse > margin:
        cell["state"] = "regression"
        cell["reason"] = "悪化方向の差が許容差を超えました。"
    elif -worse > margin:
        cell["state"] = "improved"
    else:
        cell["state"] = "same"
    return cell


# {
#   "責務": "decide: 基準と候補の報告から、採用・基準維持・判断保留のどれかを決める",
#   "処理": ["識別子と policy を確認する", "分割と指標ごとに判定する", "退行があれば基準へ戻す", "未検証が残れば判断保留で基準を使う", "改善が無ければ基準を維持する", "候補有効化の明示が無ければ採用しても経路は基準のまま"],
#   "引数": ["baseline: 基準の評価報告", "candidate: 候補の評価報告", "policy: 事前登録した判定条件"],
#   "戻り値": ["result: decision・route・rollback_to・cells・reasons・unmeasured_areas の辞書"],
#   "エラー": ["入力が不正な場合 ValueError"]
# }
def decide(baseline: dict, candidate: dict, policy: dict) -> dict:
    check_reports(baseline, candidate)
    rules = check_policy(policy)
    cells, reasons = [], []
    for split in rules["splits"]:
        base, cand = baseline["splits"][split], candidate["splits"][split]
        for name, margin in sorted(rules["margins"].items()):
            cell = _judge_cell(base, cand, name, rules["min_measured"], margin)
            cell["split"] = split
            cells.append(cell)
    states = {c["state"] for c in cells}
    if "regression" in states:
        decision = "keep_baseline"
        reasons.append("重大退行の可能性があるため基準経路へ戻します。")
    elif "unverified" in states:
        decision = "inconclusive"
        reasons.append("実測数または指標が不足する項目があり、改善を確定できません。")
    elif "improved" not in states:
        decision = "keep_baseline"
        reasons.append("許容差を超える改善が示されませんでした。")
    else:
        decision = "adopt"
        reasons.append("全分割・指標で実測があり、退行がなく、改善が示されました。")
    enabled = rules.get("candidate_enabled", False)
    route = "candidate" if decision == "adopt" and enabled else "baseline"
    if decision == "adopt" and not enabled:
        reasons.append("候補の有効化が policy で明示されていないため、経路は基準のままです。")
    return {
        "gate_version": GATE_VERSION,
        "decision": decision,
        "route": route,
        "rollback_to": None if route == "candidate" else "baseline",
        "cells": cells,
        "reasons": reasons,
        "unmeasured_areas": list(UNMEASURED_AREAS),
    }


# {
#   "責務": "main: 基準・候補の報告と policy をJSONで読み、判定結果を出力する",
#   "処理": ["3つのJSONを読む", "判定する", "標準出力へ書く"],
#   "引数": ["argv: コマンドライン引数(baseline, candidate, policy の順)"],
#   "戻り値": ["code: 0 は判定完了、2 は入力の不正"]
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("baseline", type=Path)
    parser.add_argument("candidate", type=Path)
    parser.add_argument("policy", type=Path)
    arguments = parser.parse_args(argv)
    try:
        result = decide(
            json.loads(arguments.baseline.read_text(encoding="utf-8")),
            json.loads(arguments.candidate.read_text(encoding="utf-8")),
            json.loads(arguments.policy.read_text(encoding="utf-8")),
        )
    except (OSError, ValueError, KeyError, TypeError):
        print("判定できません。報告と policy の形式を確認してください。", file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())

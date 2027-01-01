"""最終音声の多目的評価・最低品質ゲート・Pareto比較・ブラインドAB集計(#295)。

自然さ等の単一指標だけでプリセット(classic 等)を切り捨てず、
最低品質ゲート通過と欠損指標の明示を前提に Pareto 非劣解を求める。
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

# 既定の指標向き。True は小さいほど良い。
DEFAULT_DIRECTIONS: dict[str, bool] = {
    "cer": True,
    "f0_gross_error": True,
    "f0_octave_error": True,
    "phoneme_boundary_error_ms": True,
    "distortion": True,
    "speaker_similarity": False,
    "naturalness": False,
    "preset_fit": False,
}


@dataclass(frozen=True)
class GateRule:
    """最低品質ゲート条件。lower_better=True なら metric <= threshold、False なら metric >= threshold。"""

    metric: str
    threshold: float
    lower_better: bool


def _is_valid_number(value: object) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _dominates(
    left: Mapping[str, float],
    right: Mapping[str, float],
    directions: Mapping[str, bool],
) -> bool:
    """left が right を Pareto 支配する(全指標で劣らず、少なくとも1指標で厳密に優れる)か判定する。"""
    strictly_better = False
    for metric, lower_better in directions.items():
        lv, rv = left[metric], right[metric]
        if lower_better:
            if lv > rv:
                return False
            if lv < rv:
                strictly_better = True
        else:
            if lv < rv:
                return False
            if lv > rv:
                strictly_better = True
    return strictly_better


def evaluate_pareto_candidates(
    candidates: Sequence[Mapping[str, object]],
    *,
    directions: Mapping[str, bool] | None = None,
    gates: Sequence[GateRule] = (),
) -> dict[str, object]:
    """候補をゲート検証・欠損チェックした上で Pareto 非劣解集合を返す。"""
    chosen_dirs = dict(directions) if directions is not None else dict(DEFAULT_DIRECTIONS)
    if not chosen_dirs:
        raise ValueError("directions は空にできません。")

    eligible: list[dict[str, object]] = []
    gate_failed: list[dict[str, object]] = []
    incomplete: list[dict[str, object]] = []

    required_metrics = sorted(set(chosen_dirs) | {g.metric for g in gates})

    for entry in candidates:
        candidate_id = str(entry.get("candidate_id", ""))
        preset = str(entry.get("preset", "unspecified"))
        raw_metrics = entry.get("metrics")
        if not isinstance(raw_metrics, Mapping):
            incomplete.append(
                {
                    "candidate_id": candidate_id,
                    "preset": preset,
                    "missing_metrics": required_metrics,
                }
            )
            continue

        missing = [m for m in required_metrics if not _is_valid_number(raw_metrics.get(m))]
        if missing:
            incomplete.append(
                {
                    "candidate_id": candidate_id,
                    "preset": preset,
                    "missing_metrics": missing,
                }
            )
            continue

        numeric_metrics = {m: float(raw_metrics[m]) for m in required_metrics}
        failed_reasons: list[str] = []
        for rule in gates:
            val = numeric_metrics[rule.metric]
            if rule.lower_better and val > rule.threshold:
                failed_reasons.append(f"{rule.metric}={val} > {rule.threshold}")
            elif not rule.lower_better and val < rule.threshold:
                failed_reasons.append(f"{rule.metric}={val} < {rule.threshold}")

        record = {"candidate_id": candidate_id, "preset": preset, "metrics": numeric_metrics}
        if failed_reasons:
            gate_failed.append({**record, "reasons": failed_reasons})
        else:
            eligible.append(record)

    frontier: list[dict[str, object]] = []
    dominated: list[dict[str, object]] = []
    for idx, cand in enumerate(eligible):
        dominated_by = [
            str(other["candidate_id"])
            for jdx, other in enumerate(eligible)
            if idx != jdx and _dominates(other["metrics"], cand["metrics"], chosen_dirs)
        ]
        if dominated_by:
            dominated.append({**cand, "dominated_by": sorted(dominated_by)})
        else:
            frontier.append(cand)

    return {
        "directions": chosen_dirs,
        "frontier": frontier,
        "dominated": dominated,
        "gate_failed": gate_failed,
        "incomplete": incomplete,
    }


def summarize_blind_ab(trials: Sequence[Mapping[str, object]]) -> dict[str, object]:
    """同一歌詞・音符のランダム化 AB 試聴結果をプリセット別に集計する。"""
    by_preset: dict[str, dict[str, object]] = {}
    for trial in trials:
        preset = str(trial.get("preset", "unspecified"))
        model_a = trial.get("model_a")
        model_b = trial.get("model_b")
        winner = trial.get("winner")
        if (
            winner not in ("a", "b", "tie")
            or not isinstance(model_a, str)
            or not isinstance(model_b, str)
            or not model_a.strip()
            or not model_b.strip()
            or model_a.strip() == model_b.strip()
        ):
            raise ValueError("AB試聴には異なるモデルIDと a / b / tie の判定が必要です。")
        model_a, model_b = model_a.strip(), model_b.strip()
        bucket = by_preset.setdefault(
            preset,
            {"total": 0, "ties": 0, "wins": {}, "pair_counts": {}},
        )
        bucket["total"] = int(bucket["total"]) + 1
        wins: dict[str, int] = bucket["wins"]  # type: ignore[assignment]
        pair_counts: dict[str, int] = bucket["pair_counts"]  # type: ignore[assignment]
        pair_key = " vs ".join(sorted((model_a, model_b)))
        pair_counts[pair_key] = pair_counts.get(pair_key, 0) + 1
        if winner == "a":
            wins[model_a] = wins.get(model_a, 0) + 1
        elif winner == "b":
            wins[model_b] = wins.get(model_b, 0) + 1
        else:
            bucket["ties"] = int(bucket["ties"]) + 1

    summary: dict[str, object] = {}
    for preset, bucket in sorted(by_preset.items()):
        total = int(bucket["total"])
        wins = dict(bucket["wins"])  # type: ignore[arg-type]
        summary[preset] = {
            "total": total,
            "ties": int(bucket["ties"]),
            "tie_rate": int(bucket["ties"]) / total if total else 0.0,
            "wins": wins,
            "win_rates": {k: v / total for k, v in sorted(wins.items())} if total else {},
            "pair_counts": dict(bucket["pair_counts"]),  # type: ignore[arg-type]
        }
    return summary


def summarize_blind_ab_pairs(trials: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    """プリセットとモデル対ごとに勝敗を集計し、異なる対の分母を分離する。"""
    groups: dict[tuple[str, str, str], dict[str, int]] = {}
    for trial in trials:
        a, b, winner = trial.get("model_a"), trial.get("model_b"), trial.get("winner")
        if (
            not isinstance(a, str)
            or not isinstance(b, str)
            or not a.strip()
            or not b.strip()
            or a.strip() == b.strip()
            or winner not in ("a", "b", "tie")
        ):
            raise ValueError("AB試聴には異なるモデルIDと a / b / tie の判定が必要です。")
        a, b = a.strip(), b.strip()
        first, second = sorted((a, b))
        key = (str(trial.get("preset", "unspecified")), first, second)
        counts = groups.setdefault(key, {first: 0, second: 0, "": 0})
        selected = a if winner == "a" else b if winner == "b" else ""
        counts[selected] += 1
    results: list[dict[str, object]] = []
    for (preset, first, second), counts in sorted(groups.items()):
        total = sum(counts.values())
        results.append(
            {
                "preset": preset,
                "models": [first, second],
                "total": total,
                "wins": {first: counts[first], second: counts[second]},
                "ties": counts[""],
                "win_rates": {first: counts[first] / total, second: counts[second] / total},
                "tie_rate": counts[""] / total,
            }
        )
    return results

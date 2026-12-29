"""正解と予測の差を数える指標。定義を変えたら METRIC_VERSION を上げる。"""

from __future__ import annotations

import bisect
import math
import unicodedata

METRIC_VERSION = "1"
# 50 cent(半音の半分)以内を正しい音高とし、周波数の比で 20% を超える差を大きな誤りとする。
PITCH_TOLERANCE_CENTS = 50.0
GROSS_ERROR_RATIO = 0.2
# 現行の F0 は 10 ms 間隔なので、その半分より離れた予測は同じ時刻とみなさない。
TIME_TOLERANCE_SECONDS = 0.0051
F0_COUNTS = (
    "points",
    "uncovered",
    "gold_voiced",
    "gold_unvoiced",
    "true_voiced",
    "false_voiced",
    "pitch_correct",
    "gross_errors",
    "octave_errors",
)


# {
#   "責務": "f0_counts: 正解の各時刻に最も近い予測を当て、有声と音高の件数を数える",
#   "処理": ["有声か無声か分かる正解点だけを使う", "近い予測が無い点は uncovered にする", "両方有声の点で音高の差を分類する"],
#   "引数": ["gold: time・voiced・hz の一覧", "frames: 時刻順の予測の time・voiced・hz の一覧"],
#   "戻り値": ["counts: F0_COUNTS の件数"]
# }
def f0_counts(gold: list[dict], frames: list[dict]) -> dict:
    counts = dict.fromkeys(F0_COUNTS, 0)
    times = [x["time"] for x in frames]
    for point in gold:
        if point["voiced"] is None:
            continue
        counts["points"] += 1
        counts["gold_voiced" if point["voiced"] else "gold_unvoiced"] += 1
        nearest = _nearest(times, point["time"])
        if nearest is None:
            counts["uncovered"] += 1
            continue
        predicted = frames[nearest]
        if not predicted["voiced"]:
            continue
        if not point["voiced"]:
            counts["false_voiced"] += 1
            continue
        counts["true_voiced"] += 1
        cents = 1200 * math.log2(predicted["hz"] / point["hz"])
        counts["pitch_correct"] += abs(cents) <= PITCH_TOLERANCE_CENTS
        counts["gross_errors"] += abs(predicted["hz"] / point["hz"] - 1) > GROSS_ERROR_RATIO
        octaves = round(cents / 1200)
        counts["octave_errors"] += (
            octaves != 0 and abs(cents - octaves * 1200) <= PITCH_TOLERANCE_CENTS
        )
    return counts


# {
#   "責務": "f0_rates: 件数から割合を作る。分母が無い指標は null にする",
#   "処理": ["正解有声に対する割合と、両方有声に対する割合を分ける"],
#   "引数": ["counts: F0_COUNTS の件数"],
#   "戻り値": ["rates: 指標名から割合か None"]
# }
def f0_rates(counts: dict) -> dict:
    voiced = counts["true_voiced"]
    return {
        "raw_pitch_accuracy": _ratio(counts["pitch_correct"], counts["gold_voiced"]),
        "voicing_recall": _ratio(voiced, counts["gold_voiced"]),
        "voicing_precision": _ratio(voiced, voiced + counts["false_voiced"]),
        "gross_pitch_error": _ratio(counts["gross_errors"], voiced),
        "octave_error": _ratio(counts["octave_errors"], voiced),
    }


# {
#   "責務": "character_counts: 正規化した文字列の編集距離と正解の文字数を返す",
#   "処理": ["NFKC にして空白と句読点を除く", "Levenshtein 距離を求める"],
#   "引数": ["gold: 正解の文字列", "predicted: 予測の文字列"],
#   "戻り値": ["counts: errors と characters"]
# }
def character_counts(gold: str, predicted: str) -> dict:
    expected, actual = _normalize(gold), _normalize(predicted)
    previous = list(range(len(actual) + 1))
    for row, left in enumerate(expected, 1):
        current = [row]
        for column, right in enumerate(actual, 1):
            substitute = previous[column - 1] + (left != right)
            current.append(min(substitute, previous[column] + 1, current[-1] + 1))
        previous = current
    return {"errors": previous[-1], "characters": len(expected)}


def _normalize(text: str) -> str:
    folded = unicodedata.normalize("NFKC", text).lower()
    return "".join(x for x in folded if unicodedata.category(x)[0] not in "PZC")


def _ratio(count: int, total: int) -> float | None:
    return count / total if total else None


# {
#   "責務": "_nearest: 指定時刻に最も近い予測の位置を返す",
#   "処理": ["二分探索で前後を比べる", "許容差を超える場合は無しにする"],
#   "引数": ["times: 昇順の時刻", "time: 正解の時刻"],
#   "戻り値": ["index: 位置か None"]
# }
def _nearest(times: list[float], time: float) -> int | None:
    position = bisect.bisect_left(times, time)
    candidates = [i for i in (position - 1, position) if 0 <= i < len(times)]
    if not candidates:
        return None
    best = min(candidates, key=lambda i: abs(times[i] - time))
    return best if abs(times[best] - time) <= TIME_TOLERANCE_SECONDS else None


# {
#   "責務": "boundary_counts: 正解と予測の音素/区間境界を比較し、誤差分布と異常件数を返す",
#   "引数": ["gold: start/end/labelを持つ境界一覧", "predicted: start/end/labelを持つ予測境界一覧"],
#   "戻り値": ["counts: matched/missing_boundaries/extra_boundaries/invalid_intervals/boundary_points/within_20ms/sum_abs_error_ms"]
# }
def boundary_counts(gold: list[dict], predicted: list[dict]) -> dict:
    invalid = sum(
        1
        for item in predicted
        if not isinstance(item.get("start"), (int, float))
        or not isinstance(item.get("end"), (int, float))
        or item["end"] <= item["start"]
    )
    pair_count = min(len(gold), len(predicted))
    errors_ms: list[float] = []
    within_20ms = 0
    for idx in range(pair_count):
        g, p = gold[idx], predicted[idx]
        if (
            not isinstance(p.get("start"), (int, float))
            or not isinstance(p.get("end"), (int, float))
            or p["end"] <= p["start"]
        ):
            continue
        for key in ("start", "end"):
            err = abs(float(p[key]) - float(g[key])) * 1000.0
            errors_ms.append(err)
            if err <= 20.0:
                within_20ms += 1
    return {
        "matched": pair_count,
        "missing_boundaries": max(0, len(gold) - len(predicted)),
        "extra_boundaries": max(0, len(predicted) - len(gold)),
        "invalid_intervals": invalid,
        "boundary_points": len(errors_ms),
        "within_20ms": within_20ms,
        "sum_abs_error_ms": sum(errors_ms),
    }


# {
#   "責務": "boundary_rates: 境界集計件数から平均誤差・20ms以内率・異常率を求める",
# }
def boundary_rates(counts: dict) -> dict:
    points = counts["boundary_points"]
    total = counts["matched"] + counts["extra_boundaries"]
    return {
        "mean_abs_error_ms": counts["sum_abs_error_ms"] / points if points else None,
        "within_20ms_rate": counts["within_20ms"] / points if points else None,
        "invalid_rate": counts["invalid_intervals"] / total if total else None,
    }


# {
#   "責務": "diarization_counts: 正解話者区間と予測話者区間からDER構成要素(秒)を算出する",
#   "引数": ["gold: start/end/speakerを持つ区間一覧", "predicted: start/end/speakerを持つ区間一覧", "step_sec: フレーム刻み(秒)"],
#   "戻り値": ["counts: gold_speech_sec/missed_sec/false_alarm_sec/confusion_sec"]
# }
def diarization_counts(gold: list[dict], predicted: list[dict], step_sec: float = 0.01) -> dict:
    if not gold and not predicted:
        return {
            "gold_speech_sec": 0.0,
            "missed_sec": 0.0,
            "false_alarm_sec": 0.0,
            "confusion_sec": 0.0,
        }
    end_sec = max(
        [float(x["end"]) for x in gold] + [float(x["end"]) for x in predicted],
        default=0.0,
    )
    steps = max(0, int(round(end_sec / step_sec)))
    label_map = _match_speakers(gold, predicted, steps, step_sec)
    gold_sec = missed = false_alarm = confusion = 0.0
    for idx in range(steps):
        t = (idx + 0.5) * step_sec
        g_set = {x["speaker"] for x in gold if float(x["start"]) <= t < float(x["end"])}
        p_set = {
            label_map.get(x["speaker"], x["speaker"])
            for x in predicted
            if float(x["start"]) <= t < float(x["end"])
        }
        if not g_set and not p_set:
            continue
        gold_sec += len(g_set) * step_sec
        if len(g_set) > len(p_set):
            missed += (len(g_set) - len(p_set)) * step_sec
        elif len(p_set) > len(g_set):
            false_alarm += (len(p_set) - len(g_set)) * step_sec
        common = len(g_set & p_set)
        confusion += max(0, min(len(g_set), len(p_set)) - common) * step_sec
    return {
        "gold_speech_sec": round(gold_sec, 6),
        "missed_sec": round(missed, 6),
        "false_alarm_sec": round(false_alarm, 6),
        "confusion_sec": round(confusion, 6),
    }


def _match_speakers(
    gold: list[dict], predicted: list[dict], steps: int, step_sec: float
) -> dict[str, str]:
    overlap: dict[tuple[str, str], int] = {}
    for idx in range(steps):
        t = (idx + 0.5) * step_sec
        g_set = {x["speaker"] for x in gold if float(x["start"]) <= t < float(x["end"])}
        p_set = {x["speaker"] for x in predicted if float(x["start"]) <= t < float(x["end"])}
        for p in p_set:
            for g in g_set:
                overlap[(p, g)] = overlap.get((p, g), 0) + 1
    mapping: dict[str, str] = {}
    used_gold: set[str] = set()
    for (p, g), _ in sorted(overlap.items(), key=lambda kv: -kv[1]):
        if p in mapping or g in used_gold:
            continue
        mapping[p] = g
        used_gold.add(g)
    return mapping


# {
#   "責務": "diarization_rate: DER構成要素から話者ダイアリゼーション誤り率(DER)を求める",
# }
def diarization_rate(counts: dict) -> dict:
    denom = counts["gold_speech_sec"]
    err = counts["missed_sec"] + counts["false_alarm_sec"] + counts["confusion_sec"]
    return {"der": err / denom if denom > 0 else None}

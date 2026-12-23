from __future__ import annotations

import array
import math
from collections.abc import Callable, Mapping, Sequence

from .audio_features import _estimate_pitch, _rms

# 2つの推定器の差がこの値(セント)以内なら同じ音高とみなす。
DEFAULT_TOLERANCE_CENTS = 50.0
# YIN の CMNDF 閾値。これより小さい最初の谷を基本周期として採る。
YIN_THRESHOLD = 0.15
# 無声判定に使う最小RMS。自己相関の推定と揃える。
MIN_RMS = 250.0


# {
#   責務: [
#     estimate_yin_pitch: YIN法(差分関数・累積平均正規化)で基本周波数と信頼度を推定する
#   ]
#   処理: [
#     1: 無音に近いフレームを除外する
#     2: FFT相互相関で差分関数を求め、累積平均で正規化する
#     3: 閾値未満で最初の谷を基本周期とし、放物線補間で小数の周期を求める
#     4: 閾値を超える場合は最小の谷を見るが、信頼が低いため未検出を返す
#   ]
#   引数: [
#     frame: PCM16音声フレーム
#     sample_rate: サンプルレート
#   ]
#   戻り値: [
#     pitch: 推定F0(Hz)または未検出(None)
#     confidence: 1から正規化差分を引いた値(0から1)
#   ]
#   補足: [
#     主経路は自己相関のままとし、本関数は比較用の第2推定器として使う。
#   ]
# }
def estimate_yin_pitch(frame: array.array, sample_rate: int) -> tuple[float | None, float]:
    if sample_rate <= 0 or len(frame) < 3 or _rms(frame) < MIN_RMS:
        return None, 0.0

    import numpy as np

    from .pitch_period import refine_lag

    min_lag = max(2, int(sample_rate / 1200))
    max_lag = min(len(frame) // 2, int(sample_rate / 60))
    if max_lag <= min_lag:
        return None, 0.0

    x = np.asarray(frame, dtype=np.float64)
    window = len(x) - max_lag
    # 差分関数 d(tau) = Σ(x[j] - x[j+tau])^2 を、相互相関と二乗和の累積で求める。
    fft_size = 1 << (len(x) + window).bit_length()
    cross = np.fft.irfft(
        np.fft.rfft(x, n=fft_size) * np.conjugate(np.fft.rfft(x[:window], n=fft_size)),
        n=fft_size,
    )[: max_lag + 1]
    squares = np.concatenate(([0.0], np.cumsum(x * x)))
    head_energy = squares[window]
    tail_energy = squares[window : window + max_lag + 1] - squares[: max_lag + 1]
    difference = np.maximum(head_energy + tail_energy - 2.0 * cross, 0.0)

    # 累積平均正規化差分(CMNDF)。d'(0)=1とし、小さい周期の誤った谷を抑える。
    running = np.cumsum(difference[1:])
    normalized = np.ones(max_lag + 1)
    normalized[1:] = np.divide(
        difference[1:] * np.arange(1, max_lag + 1),
        running,
        out=np.ones(max_lag),
        where=running > 1e-12,
    )

    lag = _first_yin_valley(normalized, min_lag, max_lag)
    if lag is None:
        return None, _clamp(1.0 - float(normalized[min_lag : max_lag + 1].min()))
    refined = refine_lag(lag, -normalized, lag)
    return sample_rate / refined, _clamp(1.0 - float(normalized[lag]))


# {
#   責務: [
#     _first_yin_valley: CMNDFが閾値を下回る最初の谷の遅延を選ぶ
#   ]
#   処理: [
#     1: 最小遅延から閾値未満の最初の点を探す
#     2: その点から谷が終わる位置まで進める
#     3: 谷が見つからない場合はNoneを返す
#   ]
#   引数: [
#     normalized: 遅延ごとのCMNDF
#     min_lag: 探索する最小遅延
#     max_lag: 探索する最大遅延
#   ]
#   戻り値: [lag: 谷の遅延(整数)またはNone]
# }
def _first_yin_valley(normalized, min_lag: int, max_lag: int) -> int | None:
    tau = min_lag
    while tau < max_lag:
        if normalized[tau] < YIN_THRESHOLD:
            while tau + 1 < max_lag and normalized[tau + 1] < normalized[tau]:
                tau += 1
            return tau
        tau += 1
    return None


# {
#   責務: [
#     estimate_frame_series: 同じフレーム格子で複数の推定器の音高系列を求める
#   ]
#   処理: [
#     1: 40ミリ秒窓・10ミリ秒間隔で元音声を走査する
#     2: 各推定器を各フレームへ適用する
#     3: 推定器が例外を出した場合は、その系列を利用不可として記録する
#   ]
#   引数: [
#     samples: PCM16モノラル音声(元音声の時刻に対応させる)
#     sample_rate: サンプルレート
#     estimators: 推定器名から (frame, sample_rate) -> (pitch, confidence) への対応
#   ]
#   戻り値: [
#     series: 推定器名ごとの {status, reason, frames}。frames は {time_sec, hz, confidence} の列
#   ]
#   補足: [
#     同じ格子で求めるため、推定器どうしの時刻は一致する。分離音声は元音声の格子に合わせて渡す。
#   ]
# }
def estimate_frame_series(
    samples: array.array,
    sample_rate: int,
    estimators: Mapping[str, Callable[[array.array, int], tuple[float | None, float]]],
) -> dict[str, dict]:
    frame_size = max(1, int(sample_rate * 0.040))
    hop_size = max(1, int(sample_rate * 0.010))
    starts = list(range(0, max(0, len(samples) - frame_size + 1), hop_size))
    frames = [samples[start : start + frame_size] for start in starts]

    series: dict[str, dict] = {}
    for name, estimator in estimators.items():
        try:
            records = []
            for start, frame in zip(starts, frames):
                pitch, confidence = estimator(frame, sample_rate)
                records.append(
                    {
                        "time_sec": start / sample_rate,
                        "hz": pitch,
                        "confidence": confidence,
                    }
                )
            series[name] = {"status": "ok", "reason": None, "frames": records}
        except (ImportError, OSError, RuntimeError, ValueError) as error:
            # モデル未導入などで推定器が動かない場合も、他の推定器の結果は残す。
            series[name] = {"status": "unavailable", "reason": str(error), "frames": []}
    return series


# {
#   責務: [
#     classify_octave_relation: 2つの推定F0の関係を、オクターブ誤りを含めて分類する
#   ]
#   処理: [
#     1: 両方が未検出なら無声、片方だけなら有声不一致とする
#     2: 両方の比をセントに変換し、0・+1200・-1200セントとの差で判定する
#     3: 該当しない比は平均せず不一致として返す
#   ]
#   引数: [
#     primary_hz: 主系列のF0(Hz)または未検出
#     secondary_hz: 比較系列のF0(Hz)または未検出
#     tolerance_cents: 同一とみなす許容差(セント)
#   ]
#   戻り値: [
#     relation: agree / octave_up / octave_down / disagree / voicing_mismatch / unvoiced のいずれか
#   ]
# }
def classify_octave_relation(
    primary_hz: float | None,
    secondary_hz: float | None,
    tolerance_cents: float = DEFAULT_TOLERANCE_CENTS,
) -> str:
    if primary_hz is None and secondary_hz is None:
        return "unvoiced"
    if primary_hz is None or secondary_hz is None:
        return "voicing_mismatch"
    cents = 1200.0 * math.log2(secondary_hz / primary_hz)
    if abs(cents) <= tolerance_cents:
        return "agree"
    if abs(cents - 1200.0) <= tolerance_cents:
        return "octave_up"
    if abs(cents + 1200.0) <= tolerance_cents:
        return "octave_down"
    return "disagree"


# {
#   責務: [
#     judge_frames: 主系列と比較系列を同じフレームで照合し、採用可能な区間を選ぶ
#   ]
#   処理: [
#     1: 片方の推定器が利用不可なら、そのフレームを unavailable とする
#     2: フレームごとに classify_octave_relation で関係を判定する
#     3: 一致したフレームだけ主系列のF0を採用し、平均値は作らない
#   ]
#   引数: [
#     primary: estimate_frame_series の主推定器の結果
#     secondary: estimate_frame_series の比較推定器の結果
#     tolerance_cents: 同一とみなす許容差(セント)
#   ]
#   戻り値: [
#     judged: {time_sec, primary_hz, secondary_hz, relation, adopted_hz} の列
#   ]
#   エラー: [フレーム数または時刻が一致しない場合は ValueError]
# }
def judge_frames(
    primary: Mapping[str, object],
    secondary: Mapping[str, object],
    tolerance_cents: float = DEFAULT_TOLERANCE_CENTS,
) -> list[dict]:
    if primary["status"] != "ok" or secondary["status"] != "ok":
        length = len(primary["frames"]) if primary["status"] == "ok" else len(secondary["frames"])
        return [
            {
                "time_sec": None,
                "primary_hz": None,
                "secondary_hz": None,
                "relation": "unavailable",
                "adopted_hz": None,
            }
            for _ in range(length)
        ]

    judged: list[dict] = []
    for left, right in zip(primary["frames"], secondary["frames"]):
        if abs(left["time_sec"] - right["time_sec"]) > 1e-9:
            raise ValueError("推定器のフレーム時刻が一致しません")
        relation = classify_octave_relation(left["hz"], right["hz"], tolerance_cents)
        judged.append(
            {
                "time_sec": left["time_sec"],
                "primary_hz": left["hz"],
                "secondary_hz": right["hz"],
                "relation": relation,
                # 一致したフレームだけ主系列を採る。不一致の平均は偽の中間音高になるため作らない。
                "adopted_hz": left["hz"] if relation == "agree" else None,
            }
        )
    return judged


# {
#   責務: [
#     summarize_relations: 照合結果の関係ごとの件数と採用率を求める
#   ]
#   処理: [
#     1: 各フレームの relation を数える
#     2: 採用されたフレームの割合を求める
#   ]
#   引数: [judged: judge_frames の戻り値]
#   戻り値: [summary: 関係ごとの件数、総数、採用率]
# }
def summarize_relations(judged: Sequence[Mapping[str, object]]) -> dict:
    counts: dict[str, int] = {}
    adopted = 0
    for item in judged:
        relation = str(item["relation"])
        counts[relation] = counts.get(relation, 0) + 1
        if item["adopted_hz"] is not None:
            adopted += 1
    total = len(judged)
    return {
        "counts": counts,
        "total": total,
        "adoption_rate": adopted / total if total else 0.0,
    }


# {
#   責務: [
#     score_against_reference: 基準F0のある歌唱で、推定F0のRPA・オクターブ誤り・有声一致を求める
#   ]
#   処理: [
#     1: 基準が有声のフレームで、推定が許容差内に入る割合をRPAとする
#     2: 基準が有声で推定が基準の2倍または1/2倍の割合をオクターブ誤りとする
#     3: 有声判定の一致率・再現率・誤有声率を求める
#   ]
#   引数: [
#     reference: 基準の {time_sec, hz} 列(hzが未検出はNone)
#     estimate: 推定の {time_sec, hz} 列(同じフレーム格子)
#     tolerance_cents: 正解とみなす許容差(セント)
#   ]
#   戻り値: [score: rpa, octave_error_rate, voicing_agreement, voicing_recall, voicing_false_rate と件数]
#   エラー: [フレーム数が一致しない場合は ValueError]
# }
def score_against_reference(
    reference: Sequence[Mapping[str, object]],
    estimate: Sequence[Mapping[str, object]],
    tolerance_cents: float = DEFAULT_TOLERANCE_CENTS,
) -> dict:
    if len(reference) != len(estimate):
        raise ValueError("基準と推定のフレーム数が一致しません")

    voiced_ref = 0
    correct = 0
    octave_errors = 0
    agree = 0
    voiced_match = 0
    unvoiced_ref = 0
    false_voiced = 0
    for ref, est in zip(reference, estimate):
        ref_hz = ref["hz"]
        est_hz = est["hz"]
        ref_voiced = ref_hz is not None and ref_hz > 0
        est_voiced = est_hz is not None and est_hz > 0
        if ref_voiced == est_voiced:
            agree += 1
        if ref_voiced:
            voiced_ref += 1
            if est_voiced:
                voiced_match += 1
                cents = 1200.0 * math.log2(est_hz / ref_hz)
                if abs(cents) <= tolerance_cents:
                    correct += 1
                elif min(abs(cents - 1200.0), abs(cents + 1200.0)) <= tolerance_cents:
                    octave_errors += 1
        else:
            unvoiced_ref += 1
            if est_voiced:
                false_voiced += 1

    total = len(reference)
    return {
        "frames": total,
        "voiced_reference_frames": voiced_ref,
        "rpa": correct / voiced_ref if voiced_ref else None,
        "octave_error_rate": octave_errors / voiced_ref if voiced_ref else None,
        "voicing_agreement": agree / total if total else None,
        "voicing_recall": voiced_match / voiced_ref if voiced_ref else None,
        "voicing_false_rate": false_voiced / unvoiced_ref if unvoiced_ref else None,
    }


# {
#   責務: [
#     resample_pcm16: 分離音声などを元音声のサンプルレートへ線形補間で揃える
#   ]
#   処理: [
#     1: 変換前後のレートが同じなら、そのまま複製して返す
#     2: 変換後の長さを元音声の秒数に合わせて求める
#     3: 変換後の各サンプルを変換前の位置で線形補間する
#   ]
#   引数: [
#     samples: PCM16モノラル音声
#     src_rate: 変換前のサンプルレート
#     dst_rate: 変換後のサンプルレート
#   ]
#   戻り値: [resampled: dst_rate のPCM16モノラル音声]
#   エラー: [サンプルレートが1以上でない場合は ValueError]
#   補足: [
#     周波数の成分は線形補間の範囲で保たれる。高域の折り返しを防ぐフィルタは掛けないため、用途はF0推定の時刻整列に限る。
#   ]
# }
def resample_pcm16(samples: array.array, src_rate: int, dst_rate: int) -> array.array:
    if src_rate <= 0 or dst_rate <= 0:
        raise ValueError("サンプルレートは1以上である必要があります")
    if src_rate == dst_rate:
        return array.array("h", samples)

    import numpy as np

    source = np.asarray(samples, dtype=np.float64)
    if len(source) == 0:
        return array.array("h")
    target_length = int(round(len(source) * dst_rate / src_rate))
    positions = np.arange(target_length) * (src_rate / dst_rate)
    values = np.interp(positions, np.arange(len(source)), source)
    clipped = np.clip(np.round(values), -32768, 32767).astype(np.int16)
    return array.array("h", clipped.tobytes())


# {
#   責務: [
#     compare_with_baseline: 採用F0と自己相関単独のF0を、同じ基準で比べる
#   ]
#   処理: [
#     1: f0_records の候補からベースライン(autocorrelation)のF0列を取り出す
#     2: 採用F0列を作り、どちらも score_against_reference で照合する
#   ]
#   引数: [
#     reference: 基準の {time_sec, hz} 列
#     f0_records: annotate_f0_records 後のF0 record列(candidates_hz と adopted_hz を持つ)
#     baseline_name: ベースラインに使う候補名
#     tolerance_cents: 正解とみなす許容差(セント)
#   ]
#   戻り値: [
#     result: baseline と adopted の score_against_reference 結果
#   ]
#   エラー: [フレーム数が一致しない場合は ValueError]
#   補足: [
#     採用F0は一致区間だけ値を持つため、未採用フレームは有声なし扱いになる。RPAは採用率と合わせて読む。
#   ]
# }
def compare_with_baseline(
    reference: Sequence[Mapping[str, object]],
    f0_records: Sequence[Mapping[str, object]],
    baseline_name: str = "autocorrelation",
    tolerance_cents: float = DEFAULT_TOLERANCE_CENTS,
) -> dict:
    baseline = [
        {"time_sec": item["time_sec"], "hz": item["candidates_hz"].get(baseline_name)}
        for item in f0_records
    ]
    adopted = [{"time_sec": item["time_sec"], "hz": item["adopted_hz"]} for item in f0_records]
    return {
        "baseline": score_against_reference(reference, baseline, tolerance_cents),
        "adopted": score_against_reference(reference, adopted, tolerance_cents),
    }


# {
#   責務: [
#     default_estimators: 標準で使う2つの推定器(自己相関とYIN)を返す
#   ]
#   処理: [
#     1: 主経路の自己相関推定器を登録する
#     2: 比較用のYIN推定器を登録する
#   ]
#   戻り値: [estimators: 推定器名から推定関数への対応]
#   補足: [RMVPE系は資源が未導入のため含めない。導入後にこの対応へ追加する。]
# }
def default_estimators() -> dict[str, Callable[[array.array, int], tuple[float | None, float]]]:
    return {"autocorrelation": _estimate_pitch, "yin": estimate_yin_pitch}


# {
#   責務: [_clamp: 数値を0から1の範囲へ制限する]
#   処理: [1: floatへ変換し下限と上限を適用する]
#   引数: [value: 制限する数値]
#   戻り値: [clamped: 0以上1以下の数値]
# }
def _clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


# 補完する欠損の最大フレーム数(10ミリ秒間隔で3フレーム=30ミリ秒)。
DEFAULT_MAX_FILL_FRAMES = 3
# 補完の両端が離れすぎている場合は音域跳躍とみなして補完しない(セント)。
MAX_FILL_SPAN_CENTS = 300.0
# 採用の根拠は推定器間の一致であり、基準F0に対する正解率ではない。
SCORE_KIND = "estimator_agreement"
_RELATION_REASONS = {
    "agree": "2推定器が許容差内で一致",
    "unvoiced": "両推定器が未検出(無声)",
    "octave_up": "比較推定器が主推定器の約2倍(オクターブ誤りの疑い)",
    "octave_down": "比較推定器が主推定器の約1/2倍(オクターブ誤りの疑い)",
    "disagree": "オクターブ以外の不一致",
    "voicing_mismatch": "片方の推定器だけが有声と判定",
    "unavailable": "推定器が利用不可",
}


# {
#   責務: [
#     annotate_f0_records: 既存のF0 recordへ複数推定器の照合結果を由来付きで追加する
#   ]
#   処理: [
#     1: 同じフレーム格子で各推定器の系列を求め、judge_frames で照合する
#     2: 各recordへ候補F0・関係・理由・採用F0・score_kindを追記する(既存キーは変更しない)
#     3: 一致区間の間の短い欠損だけ、両端が近い場合に限り補完値を別キーで保存する
#     4: 採用区間と未解決区間を時刻範囲で集計する
#   ]
#   引数: [
#     f0_values: _extract_frame_features が返したF0 record列(直接更新する)
#     samples: PCM16モノラル音声
#     sample_rate: サンプルレート
#     estimators: 推定器の対応(省略時は default_estimators)。先頭を主推定器、2番目を比較に使う
#     max_fill_frames: 補完する欠損の最大フレーム数
#   ]
#   戻り値: [
#     provenance: estimators状態、score_kind、adopted_segments、unresolved_segments、relation件数
#   ]
#   副作用: [f0_values の各recordへキーを追加する]
#   補足: [
#     補完は両端の採用F0のセント空間での線形補間で、2推定器の平均ではない。
#     推定器が2つ揃わない場合は照合できないため採用なしとして記録し、元のF0は変えない。
#   ]
# }
def annotate_f0_records(
    f0_values: list[dict],
    samples: array.array,
    sample_rate: int,
    estimators: Mapping[str, Callable[[array.array, int], tuple[float | None, float]]]
    | None = None,
    max_fill_frames: int = DEFAULT_MAX_FILL_FRAMES,
) -> dict:
    chosen = dict(estimators) if estimators is not None else default_estimators()
    names = list(chosen)
    series = estimate_frame_series(samples, sample_rate, chosen)
    primary = series[names[0]]
    secondary = series[names[1]] if len(names) > 1 else {"status": "unavailable", "frames": []}
    if primary["status"] == "ok" and secondary["status"] == "ok":
        judged = judge_frames(primary, secondary)
    else:
        judged = [{"relation": "unavailable", "adopted_hz": None}] * len(f0_values)
    if len(judged) != len(f0_values):
        # 格子が一致しない場合は照合を行わず、理由を残す。
        judged = [{"relation": "unavailable", "adopted_hz": None}] * len(f0_values)

    adopted = [item["adopted_hz"] for item in judged]
    filled = _fill_short_gaps(adopted, judged, max_fill_frames)
    for index, (record, item) in enumerate(zip(f0_values, judged)):
        candidates = {
            name: (
                series[name]["frames"][index]["hz"]
                if series[name]["status"] == "ok" and index < len(series[name]["frames"])
                else None
            )
            for name in names
        }
        record["candidates_hz"] = candidates
        record["octave_relation"] = item["relation"]
        record["octave_reason"] = _RELATION_REASONS.get(item["relation"], item["relation"])
        record["adopted_hz"] = item["adopted_hz"]
        record["interpolated_hz"] = filled.get(index)
        record["score_kind"] = SCORE_KIND

    adopted_flags = [value is not None for value in adopted]
    unresolved_flags = [
        item["relation"] not in ("agree", "unvoiced") and index not in filled
        for index, item in enumerate(judged)
    ]
    return {
        "score_kind": SCORE_KIND,
        "estimators": {
            name: {"status": entry["status"], "reason": entry["reason"]}
            for name, entry in series.items()
        },
        "max_fill_frames": max_fill_frames,
        "filled_frames": len(filled),
        "adopted_segments": _flag_segments(adopted_flags, f0_values),
        "unresolved_segments": _flag_segments(unresolved_flags, f0_values),
        "relations": summarize_relations(judged)["counts"],
    }


# {
#   責務: [_fill_short_gaps: 採用F0の間にある短い欠損だけをセント空間の線形補間で補う]
#   処理: [
#     1: 採用されなかったフレームの連続区間を探す
#     2: 両端が採用済み・長さが上限以内・両端差が上限以内の区間だけ補間する
#     3: 無声フレームを含む区間は音の切れ目なので補完しない
#   ]
#   引数: [adopted: フレームごとの採用F0, judged: 照合結果, max_fill_frames: 最大長]
#   戻り値: [filled: フレーム番号から補完F0(Hz)への対応]
# }
def _fill_short_gaps(
    adopted: Sequence[float | None], judged: Sequence[Mapping[str, object]], max_fill_frames: int
) -> dict[int, float]:
    filled: dict[int, float] = {}
    index = 0
    total = len(adopted)
    while index < total:
        if adopted[index] is not None:
            index += 1
            continue
        end = index
        while end < total and adopted[end] is None:
            end += 1
        length = end - index
        left = index - 1
        if (
            left >= 0
            and end < total
            and length <= max_fill_frames
            and all(judged[i]["relation"] != "unvoiced" for i in range(index, end))
        ):
            start_hz = float(adopted[left])
            end_hz = float(adopted[end])
            span = 1200.0 * math.log2(end_hz / start_hz)
            if abs(span) <= MAX_FILL_SPAN_CENTS:
                for offset, position in enumerate(range(index, end), start=1):
                    ratio = offset / (length + 1)
                    filled[position] = start_hz * 2.0 ** (span * ratio / 1200.0)
        index = end
    return filled


# {
#   責務: [_flag_segments: 真のフレームの連続区間を開始・終了時刻の列にする]
#   引数: [flags: フレームごとの真偽, records: time_sec を持つF0 record列]
#   戻り値: [segments: {start_sec, end_sec, frames} の列]
# }
def _flag_segments(flags: Sequence[bool], records: Sequence[Mapping[str, object]]) -> list[dict]:
    segments: list[dict] = []
    index = 0
    while index < len(flags):
        if not flags[index]:
            index += 1
            continue
        end = index
        while end < len(flags) and flags[end]:
            end += 1
        segments.append(
            {
                "start_sec": records[index]["time_sec"],
                "end_sec": records[end - 1]["time_sec"],
                "frames": end - index,
            }
        )
        index = end
    return segments

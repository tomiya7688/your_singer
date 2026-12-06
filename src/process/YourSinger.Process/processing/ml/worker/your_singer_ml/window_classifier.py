"""窓単位で歌唱・音声・曖昧・無音を判定する分類器。

1.0秒の窓を0.5秒ずつずらし、ピッチ安定度・有声比・スペクトル変化量・ZCR分散・トーン性を組み合わせて判定する。
閾値はすべて暫定値であり、実音声での校正は行っていない。
"""

from __future__ import annotations

from array import array
from collections.abc import Sequence

from .audio_features import _estimate_pitch

# 窓の長さと移動幅（秒）。
WINDOW_SECONDS = 1.0
HOP_SECONDS = 0.5
# 特徴計算に使う短いフレームの長さと移動幅（秒）。
FRAME_SECONDS = 0.040
FRAME_HOP_SECONDS = 0.020
# 受け付ける最小サンプルレート。これ未満は ValueError にする。
MIN_SAMPLE_RATE = 8000
# 窓全体のRMSがこの値（PCM16スケール）未満なら無音とみなす。暫定値。
SILENCE_RMS = 100.0
# 窓の中央値F0から±この割合以内を安定とみなす。
PITCH_TOLERANCE = 0.03
# ピッチ安定度を計算するのに必要な有声フレーム数の最小値。
MIN_VOICED_FRAMES = 3
# 歌唱の判定条件（暫定値）。
PITCH_STABLE_MIN = 0.80
VOICED_RATIO_MIN = 0.60
TONAL_RATIO_MIN = 0.35
# 音声の判定条件（暫定値）。
PITCH_VARIED_MAX = 0.50
FLUX_SPEECH_MIN = 0.20
ZCR_VARIANCE_SPEECH_MIN = 0.01
# トーン性を測る周波数帯（Hz）。
TONE_BAND_HZ = (60.0, 4000.0)
# 信頼度の基準値と上限。上限は0.85で、確実性は主張しない。
CONFIDENCE_BASE = 0.5
CONFIDENCE_SPAN = 0.35
AMBIGUOUS_CONFIDENCE = 0.5
TOO_SHORT_CONFIDENCE = 0.0


# {
#   "責務": "classify_windows: PCM16モノラル音声を1.0秒窓に分け、窓ごとにlabelを付ける",
#   "処理": [
#     "サンプルレートを検証する",
#     "0.5秒ずつ窓をずらして切り出す",
#     "窓ごとに特徴を計算し、判定規則を適用する"
#   ],
#   "引数": [
#     "samples: PCM16モノラルのサンプル列",
#     "sample_rate: サンプルレート(Hz)"
#   ],
#   "戻り値": [
#     "windows: start_sec, end_sec, label, confidence, reasons を持つ辞書の一覧"
#   ],
#   "エラー": ["sample_rateが整数でない、または8000未満の場合にValueErrorを投げる"]
# }
def classify_windows(samples: Sequence[int] | array, sample_rate: int) -> list[dict]:
    if not isinstance(sample_rate, int) or sample_rate < MIN_SAMPLE_RATE:
        raise ValueError(
            f"サンプルレートは{MIN_SAMPLE_RATE}Hz以上の整数で指定してください: {sample_rate}"
        )

    pcm = array("h", samples)
    total = len(pcm)
    # 空の入力も「判定不能」の窓として1件返し、呼び出し側が欠落に気づけるようにする。
    if total == 0:
        return [_classify_window(pcm, sample_rate, 0, 0)]

    window_len = round(WINDOW_SECONDS * sample_rate)
    hop_len = round(HOP_SECONDS * sample_rate)

    windows: list[dict] = []
    for start in range(0, total, hop_len):
        end = min(start + window_len, total)
        windows.append(_classify_window(pcm[start:end], sample_rate, start, end))
        # 末尾まで届いた窓の後ろは、同じ区間を含む窓を作らない。
        if end >= total:
            break

    return windows


# {
#   "責務": "merge_windows: 同じlabelが連続する窓を1区間にまとめ、曖昧な窓の割合を求める",
#   "処理": [
#     "labelが変わるまで連続する窓をグループにする",
#     "各グループの開始・終了時刻と平均信頼度を求める",
#     "全窓に対するambiguousの割合を求める"
#   ],
#   "引数": ["windows: classify_windowsの戻り値"],
#   "戻り値": [
#     "segments: start_sec, end_sec, label, window_count, mean_confidence の一覧",
#     "ambiguous_fraction: 全窓のうちambiguousの割合（無音の窓も分母に含む）",
#     "window_count: 窓の総数"
#   ],
#   "エラー": ["なし。空の入力は空の区間と割合0.0を返す"]
# }
def merge_windows(windows: list[dict]) -> dict:
    groups: list[list[dict]] = []
    for window in windows:
        # 直前のグループと同じlabelなら同じ区間として続ける。
        if groups and groups[-1][0]["label"] == window["label"]:
            groups[-1].append(window)
        else:
            groups.append([window])

    segments = [
        {
            "start_sec": group[0]["start_sec"],
            "end_sec": group[-1]["end_sec"],
            "label": group[0]["label"],
            "window_count": len(group),
            "mean_confidence": round(sum(item["confidence"] for item in group) / len(group), 3),
        }
        for group in groups
    ]

    ambiguous_count = sum(1 for window in windows if window["label"] == "ambiguous")
    ambiguous_fraction = ambiguous_count / len(windows) if windows else 0.0

    return {
        "segments": segments,
        "ambiguous_fraction": round(ambiguous_fraction, 3),
        "window_count": len(windows),
    }


# {
#   "責務": "_classify_window: 1つの窓の特徴から無音・短すぎ・判定のいずれかの結果を作る",
#   "処理": [
#     "窓が1.0秒未満なら判定せず曖昧として返す",
#     "特徴を計算する",
#     "RMSが無音閾値未満なら無音として返す",
#     "判定規則を適用して結果を作る"
#   ],
#   "引数": [
#     "window: 窓のPCM16サンプル",
#     "sample_rate: サンプルレート(Hz)",
#     "start_index: 元音声での開始サンプル位置",
#     "end_index: 元音声での終了サンプル位置(未満)"
#   ],
#   "戻り値": ["window: start_sec, end_sec, label, confidence, reasons を持つ辞書"],
#   "エラー": ["なし"]
# }
def _classify_window(window: array, sample_rate: int, start_index: int, end_index: int) -> dict:
    start_sec = start_index / sample_rate
    end_sec = end_index / sample_rate
    window_len = round(WINDOW_SECONDS * sample_rate)

    # 短い窓は特徴が安定しないので判定しない。
    if len(window) < window_len:
        return _window_result(
            start_sec,
            end_sec,
            "ambiguous",
            TOO_SHORT_CONFIDENCE,
            [f"窓が{WINDOW_SECONDS}秒未満({len(window) / sample_rate:.2f}秒)のため判定しない"],
        )

    features = _window_features(window, sample_rate)

    # 無音は歌唱にも音声にも数えない。
    if features["rms"] < SILENCE_RMS:
        confidence = CONFIDENCE_BASE + CONFIDENCE_SPAN * max(
            0.0, min(1.0, 1.0 - features["rms"] / SILENCE_RMS)
        )
        return _window_result(
            start_sec,
            end_sec,
            "silence",
            confidence,
            [f"RMS {features['rms']:.1f} が無音閾値 {SILENCE_RMS:.1f} 未満"],
        )

    label, confidence, reasons = _decide(features)
    return _window_result(start_sec, end_sec, label, confidence, reasons)


# {
#   "責務": "_window_features: 窓から判定に使う5つの特徴と有声フレーム数を計算する",
#   "処理": [
#     "RMSを求める",
#     "短いフレームごとにF0をRMS閾値付きの自己相関で推定する",
#     "F0の中央値に対する安定度と有声比を求める",
#     "フレームごとのハン窓付きスペクトルからトーン性とスペクトル変化量を求める",
#     "フレームごとのZCRの分散を求める"
#   ],
#   "引数": ["window: 窓のPCM16サンプル", "sample_rate: サンプルレート(Hz)"],
#   "戻り値": [
#     "rms, voiced_ratio, pitch_stability, tonal_ratio, flux_mean, zcr_variance, voiced_count を持つ辞書"
#   ],
#   "エラー": ["なし。有効なフレームが無い場合は0.0の特徴を返す"]
# }
def _window_features(window: array, sample_rate: int) -> dict:
    import numpy as np

    samples = np.asarray(window, dtype=np.float64)
    rms = float(np.sqrt(np.mean(samples * samples)))

    frame_len = max(8, round(FRAME_SECONDS * sample_rate))
    frame_hop = max(1, round(FRAME_HOP_SECONDS * sample_rate))
    frames = [
        window[start : start + frame_len]
        for start in range(0, len(window) - frame_len + 1, frame_hop)
    ]
    if not frames:
        return {
            "rms": rms,
            "voiced_ratio": 0.0,
            "pitch_stability": 0.0,
            "tonal_ratio": 0.0,
            "flux_mean": 0.0,
            "zcr_variance": 0.0,
            "voiced_count": 0,
        }

    # 既存のF0推定を使い、推定できたフレームだけを有声とする。
    voiced_pitches: list[float] = []
    for frame in frames:
        pitch, _ = _estimate_pitch(frame, sample_rate)
        if pitch is not None:
            voiced_pitches.append(pitch)

    voiced_ratio = len(voiced_pitches) / len(frames)
    pitch_stability = _pitch_stability(voiced_pitches)

    # 周波数帯のパワースペクトルから、トーン性とフレーム間のスペクトル変化を求める。
    low_hz, high_hz = TONE_BAND_HZ
    freqs = np.fft.rfftfreq(frame_len, d=1.0 / sample_rate)
    band = (freqs >= low_hz) & (freqs <= high_hz)
    hann = np.hanning(frame_len)

    tonal_values: list[float] = []
    spectra: list[np.ndarray] = []
    zcr_values: list[float] = []
    for frame in frames:
        x = np.asarray(frame, dtype=np.float64)
        # ゼロ交差率はフレームごとの符号変化の割合。
        zcr_values.append(float(np.mean(np.signbit(x[1:]) != np.signbit(x[:-1]))))

        power = np.abs(np.fft.rfft(x * hann)) ** 2
        band_power = power[band]
        total_power = float(band_power.sum())
        # 帯域内が無音のフレームは、トーン性とスペクトル変化の計算から外す。
        if total_power <= 1e-9:
            continue

        # ピーク周辺の±2ビンに帯域内エネルギーが集中するほどトーン性が高い。
        peak = int(np.argmax(band_power))
        peak_energy = float(band_power[max(0, peak - 2) : peak + 3].sum())
        tonal_values.append(peak_energy / total_power)
        spectra.append(band_power / total_power)

    tonal_ratio = float(np.mean(tonal_values)) if tonal_values else 0.0

    # 正規化したスペクトルの増加分の合計を、隣接フレームで平均する。
    flux_values = [
        float(np.sum(np.maximum(0.0, current - previous)))
        for previous, current in zip(spectra, spectra[1:])
    ]
    flux_mean = float(np.mean(flux_values)) if flux_values else 0.0

    zcr_variance = float(np.var(zcr_values)) if zcr_values else 0.0

    return {
        "rms": rms,
        "voiced_ratio": voiced_ratio,
        "pitch_stability": pitch_stability,
        "tonal_ratio": tonal_ratio,
        "flux_mean": flux_mean,
        "zcr_variance": zcr_variance,
        "voiced_count": len(voiced_pitches),
    }


# {
#   "責務": "_pitch_stability: 有声フレームのF0が窓の中央値から±3%以内に収まる割合を求める",
#   "処理": [
#     "有声フレームが最小数に満たなければ0.0を返す",
#     "F0の中央値を求める",
#     "中央値から許容幅以内のフレームの割合を求める"
#   ],
#   "引数": ["pitches: 有声フレームのF0(Hz)の一覧"],
#   "戻り値": ["stability: 0.0から1.0の安定度"],
#   "エラー": ["なし"]
# }
def _pitch_stability(pitches: list[float]) -> float:
    import numpy as np

    if len(pitches) < MIN_VOICED_FRAMES:
        return 0.0

    median = float(np.median(pitches))
    if median <= 0.0:
        return 0.0

    tolerance = PITCH_TOLERANCE * median
    within = sum(1 for pitch in pitches if abs(pitch - median) <= tolerance)
    return within / len(pitches)


# {
#   "責務": "_decide: 特徴を歌唱・音声の条件に当てはめ、labelと信頼度と理由を決める",
#   "処理": [
#     "各条件を満たすかと理由を並べる",
#     "歌唱条件と音声的なスペクトル変化が同時に出た場合は矛盾として曖昧にする",
#     "歌唱条件だけ、または音声条件だけを満たす場合はそのlabelにする",
#     "どちらも満たさない場合は曖昧にする"
#   ],
#   "引数": ["features: _window_featuresの戻り値"],
#   "戻り値": ["label: singing/speech/ambiguous", "confidence: 0.0から0.85の信頼度", "reasons: 判定理由の一覧"],
#   "エラー": ["なし"]
# }
def _decide(features: dict) -> tuple[str, float, list[str]]:
    stability = features["pitch_stability"]
    voiced = features["voiced_ratio"]
    tonal = features["tonal_ratio"]
    flux = features["flux_mean"]
    zcr_var = features["zcr_variance"]

    # 歌唱の条件（ピッチが安定し、有声が多く、トーン性が持続する）。
    singing_checks = [
        _check("ピッチ安定度", stability, PITCH_STABLE_MIN, ">=", stability >= PITCH_STABLE_MIN),
        _check("有声フレーム比", voiced, VOICED_RATIO_MIN, ">=", voiced >= VOICED_RATIO_MIN),
        _check("トーン性", tonal, TONAL_RATIO_MIN, ">=", tonal >= TONAL_RATIO_MIN),
    ]
    # 音声の条件（ピッチが揺れ、スペクトル変化とZCR分散が音声的）。
    flux_speech = flux >= FLUX_SPEECH_MIN
    zcr_speech = zcr_var >= ZCR_VARIANCE_SPEECH_MIN
    speech_checks = [
        _check(
            "ピッチの揺れ(安定度)", stability, PITCH_VARIED_MAX, "<=", stability <= PITCH_VARIED_MAX
        ),
        _check("スペクトル変化量", flux, FLUX_SPEECH_MIN, ">=", flux_speech),
        _check("ZCR分散", zcr_var, ZCR_VARIANCE_SPEECH_MIN, ">=", zcr_speech),
    ]

    singing_met = all(check["ok"] for check in singing_checks)
    speech_met = all(check["ok"] for check in speech_checks)
    reasons = [check["text"] for check in singing_checks + speech_checks]

    # 歌唱条件を満たしても音声的な変化が両方出ている場合は、特徴が矛盾するので断定しない。
    if singing_met and flux_speech and zcr_speech:
        reasons.append(
            "歌唱条件を満たすが音声的なスペクトル変化とZCR分散も出ているため矛盾として曖昧にする"
        )
        return "ambiguous", AMBIGUOUS_CONFIDENCE, reasons

    if singing_met:
        reasons.append("歌唱条件を全て満たすため singing とする")
        return "singing", _label_confidence(singing_checks), reasons

    if speech_met:
        reasons.append("音声条件を全て満たすため speech とする")
        return "speech", _label_confidence(speech_checks), reasons

    reasons.append("歌唱・音声のどちらの条件も全て満たさないため曖昧とする")
    return "ambiguous", AMBIGUOUS_CONFIDENCE, reasons


# {
#   "責務": "_check: 1つの条件の判定結果と説明文を作る",
#   "処理": [
#     "値と閾値の比較結果を求める",
#     "閾値からの余裕を0から1で求める",
#     "判定結果を日本語の一文にする"
#   ],
#   "引数": [
#     "name: 特徴の名称",
#     "value: 測定値",
#     "threshold: 閾値",
#     "op: 比較記号(>= または <=)",
#     "ok: 条件を満たすか"
#   ],
#   "戻り値": ["check: ok, margin, text を持つ辞書"],
#   "エラー": ["なし"]
# }
def _check(name: str, value: float, threshold: float, op: str, ok: bool) -> dict:
    # 閾値からの相対的な余裕。閾値が0に近い場合も0除算しないよう下限を置く。
    margin = min(1.0, abs(value - threshold) / max(abs(threshold), 0.05))
    status = "満たす" if ok else "満たさない"
    return {
        "ok": ok,
        "margin": margin,
        "text": f"{name} {value:.3f} {op} {threshold:.2f}: {status}",
    }


# {
#   "責務": "_label_confidence: 条件の余裕から判定の信頼度を求める。確実性は主張せず上限を0.85とする",
#   "処理": [
#     "各条件の余裕の平均を求める",
#     "基準値に余裕の平均を重みづけして足す",
#     "上限で切る"
#   ],
#   "引数": ["checks: 満たした条件の一覧"],
#   "戻り値": ["confidence: 0.5から0.85の信頼度"],
#   "エラー": ["なし"]
# }
def _label_confidence(checks: list[dict]) -> float:
    mean_margin = sum(check["margin"] for check in checks) / len(checks)
    confidence = CONFIDENCE_BASE + CONFIDENCE_SPAN * mean_margin
    return min(CONFIDENCE_BASE + CONFIDENCE_SPAN, confidence)


# {
#   "責務": "_window_result: 窓の判定結果を公開用の辞書にまとめる",
#   "処理": ["時刻を丸める", "信頼度を0から0.85の範囲に収める", "辞書を組み立てる"],
#   "引数": [
#     "start_sec: 開始時刻(秒)",
#     "end_sec: 終了時刻(秒)",
#     "label: singing/speech/ambiguous/silence",
#     "confidence: 信頼度",
#     "reasons: 判定理由の一覧"
#   ],
#   "戻り値": ["window: start_sec, end_sec, label, confidence, reasons を持つ辞書"],
#   "エラー": ["なし"]
# }
def _window_result(
    start_sec: float,
    end_sec: float,
    label: str,
    confidence: float,
    reasons: list[str],
) -> dict:
    return {
        "start_sec": round(start_sec, 3),
        "end_sec": round(end_sec, 3),
        "label": label,
        "confidence": round(max(0.0, min(CONFIDENCE_BASE + CONFIDENCE_SPAN, confidence)), 3),
        "reasons": list(reasons),
    }

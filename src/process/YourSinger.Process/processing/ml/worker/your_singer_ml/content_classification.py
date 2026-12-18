from __future__ import annotations

import math
import wave
from array import array
from pathlib import Path

from .audio_features import _estimate_pitch as _shared_estimate_pitch
from .mixed_content import detect_mixed_regions, multi_feature_candidates, reconcile_candidates
from .window_classifier import MIN_SAMPLE_RATE, classify_windows

# 分類で音高を採用する信頼度の下限。従来の分類側の有声判定と同じ値を保つ。
_CLASSIFICATION_PITCH_CONFIDENCE = 0.55


def classify_content(payload: dict) -> dict:
    stage_version = str(payload["stage_version"])
    segments = list(payload.get("segments") or [])

    classifications = [
        _classify_segment(
            str(item["segment_id"]),
            Path(item["audio_path"]),
        )
        for item in segments
    ]

    return {
        "stage_version": stage_version,
        "classifications": classifications,
        "overrides": [],
    }


def _classify_segment(segment_id: str, path: Path) -> dict:
    sample_rate, samples = _load_pcm16_mono(path)

    if not samples:
        return _result(segment_id, "ambiguous", 0.0, 0.5, 0.5)

    frame_size = max(1, int(sample_rate * 0.040))
    hop_size = max(1, int(sample_rate * 0.020))

    voiced_frames = 0
    pitch_values: list[float] = []
    f0_track: list[float | None] = []
    energy_values: list[float] = []
    zero_crossing_values: list[float] = []

    for start in range(0, max(1, len(samples) - frame_size + 1), hop_size):
        frame = samples[start : start + frame_size]
        if len(frame) < frame_size:
            break

        rms = _rms(frame)
        energy_values.append(rms)

        if rms < 300.0:
            f0_track.append(None)
            continue

        voiced_frames += 1
        pitch = _estimate_pitch(frame, sample_rate)
        f0_track.append(pitch)
        if pitch is not None:
            pitch_values.append(pitch)

        zero_crossing_values.append(_zero_crossing_rate(frame))

    total_frames = max(1, len(energy_values))
    voiced_ratio = voiced_frames / total_frames

    pitch_ratio = len(pitch_values) / max(1, voiced_frames)
    pitch_stability = _pitch_stability(pitch_values)
    sustained_voicing = _sustained_voicing_score(pitch_values)
    zcr = sum(zero_crossing_values) / max(1, len(zero_crossing_values))
    dynamic_range = _dynamic_range_score(energy_values)

    singing_score = _clamp(
        0.32 * pitch_ratio
        + 0.30 * pitch_stability
        + 0.22 * sustained_voicing
        + 0.10 * voiced_ratio
        + 0.06 * (1.0 - dynamic_range)
    )

    speech_score = _clamp(
        0.28 * voiced_ratio
        + 0.28 * (1.0 - pitch_stability)
        + 0.20 * dynamic_range
        + 0.14 * _clamp(zcr * 8.0)
        + 0.10 * (1.0 - sustained_voicing)
    )

    difference = singing_score - speech_score

    if max(singing_score, speech_score) < 0.52 or abs(difference) < 0.12:
        content_type = "ambiguous"
        confidence = _clamp(abs(difference) * 2.0)
    elif difference > 0:
        content_type = "singing"
        confidence = _clamp(0.5 + abs(difference) * 0.8)
    else:
        content_type = "speech"
        confidence = _clamp(0.5 + abs(difference) * 0.8)

    result = _result(
        segment_id,
        content_type,
        confidence,
        speech_score,
        singing_score,
    )
    result["mixed_detection"] = _mixed_detection(
        result, samples, sample_rate, f0_track, hop_size / sample_rate
    )
    return result


# {
#   "責務": "_mixed_detection: 区間内の混在検出と多特徴候補をbaselineと照合し、追加キー用の辞書を作る",
#   "処理": [
#     "窓分類が使える(8000Hz以上)場合だけ混在区間を検出する",
#     "F0列から多特徴候補を作り、baselineと照合する",
#     "baselineのcontent_typeは書き換えず、reconciled_typeに結果を残す"
#   ],
#   "引数": ["baseline: 規則ベースの結果", "samples: PCM16", "sample_rate: Hz", "f0_track: フレームF0", "hop_sec: フレーム間隔"],
#   "戻り値": ["status, reconciled_type, score_kind, regions, candidates, reasons を持つ辞書"],
#   "エラー": ["なし。特徴を出せない場合はstatus=unavailableでbaselineを維持"]
# }
def _mixed_detection(baseline, samples, sample_rate, f0_track, hop_sec) -> dict:
    regions = []
    if sample_rate >= MIN_SAMPLE_RATE and len(samples) > 0:
        regions = detect_mixed_regions(classify_windows(samples, sample_rate))
    multi = multi_feature_candidates(f0_track, hop_sec) if hop_sec > 0 else None
    reconciled = reconcile_candidates(baseline, multi, regions)
    return {
        "schema_version": 1,
        "status": "ok" if multi and multi.get("candidates") else "unavailable",
        "reconciled_type": reconciled["content_type"],
        "score_kind": reconciled["score_kind"],
        "reasons": reconciled["reasons"],
        "regions": regions,
        "candidates": (multi or {}).get("candidates", []),
    }


def _load_pcm16_mono(path: Path) -> tuple[int, array]:
    with wave.open(str(path), "rb") as wav:
        if wav.getsampwidth() != 2:
            raise ValueError(f"PCM16 WAVのみ分類できます: {path}")

        sample_rate = wav.getframerate()
        channels = wav.getnchannels()
        samples = array("h", wav.readframes(wav.getnframes()))

    if channels == 1:
        return sample_rate, samples

    mono = array("h")
    for index in range(0, len(samples), channels):
        mono.append(int(sum(samples[index : index + channels]) / channels))

    return sample_rate, mono


# {
#   責務: [
#     _estimate_pitch: 分類用に1フレームの基本周波数を推定する。音高の推定は audio_features の主経路に委ねる
#   ]
#   処理: [
#     1: audio_features._estimate_pitch で基音と信頼度を求める(整数倍の周期を避ける修正済みの経路)
#     2: 分類の有声判定の閾値 0.55 未満の信頼度は無声として None を返す
#   ]
#   引数: [
#     frame: PCM16モノラル音声フレーム
#     sample_rate: サンプルレート
#   ]
#   戻り値: [
#     pitch: 推定F0、または有声と判定できない場合は None
#   ]
# }
def _estimate_pitch(frame: array, sample_rate: int) -> float | None:
    pitch, confidence = _shared_estimate_pitch(frame, sample_rate)
    # 分類では従来どおり信頼度0.55以上の有声フレームだけを音高として扱う。
    if pitch is None or confidence < _CLASSIFICATION_PITCH_CONFIDENCE:
        return None
    return pitch


def _pitch_stability(values: list[float]) -> float:
    if len(values) < 3:
        return 0.0

    cents = [1200.0 * math.log2(value / 440.0) for value in values if value > 0]
    if len(cents) < 3:
        return 0.0

    mean = sum(cents) / len(cents)
    variance = sum((value - mean) ** 2 for value in cents) / len(cents)
    stddev = math.sqrt(variance)

    return _clamp(1.0 - stddev / 220.0)


def _sustained_voicing_score(values: list[float]) -> float:
    if len(values) < 2:
        return 0.0

    stable_pairs = 0
    for previous, current in zip(values, values[1:]):
        if previous <= 0 or current <= 0:
            continue
        cents = abs(1200.0 * math.log2(current / previous))
        if cents <= 80.0:
            stable_pairs += 1

    return stable_pairs / max(1, len(values) - 1)


def _zero_crossing_rate(frame: array) -> float:
    if len(frame) < 2:
        return 0.0

    crossings = 0
    previous = frame[0]
    for current in frame[1:]:
        if (previous < 0 <= current) or (previous >= 0 > current):
            crossings += 1
        previous = current

    return crossings / (len(frame) - 1)


def _dynamic_range_score(values: list[float]) -> float:
    if len(values) < 4:
        return 0.0

    ordered = sorted(values)
    low = ordered[max(0, int(len(ordered) * 0.20) - 1)]
    high = ordered[min(len(ordered) - 1, int(len(ordered) * 0.80))]

    if high <= 1e-9:
        return 0.0

    return _clamp((high - low) / high)


def _rms(samples: array) -> float:
    if not samples:
        return 0.0

    return math.sqrt(sum(float(value) * float(value) for value in samples) / len(samples))


def _result(
    segment_id: str,
    content_type: str,
    confidence: float,
    speech_score: float,
    singing_score: float,
) -> dict:
    return {
        "segment_id": segment_id,
        "content_type": content_type,
        "confidence": _clamp(confidence),
        "speech_score": _clamp(speech_score),
        "singing_score": _clamp(singing_score),
        "user_overridden": False,
    }


def _clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))

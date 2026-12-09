from __future__ import annotations

import math
import wave
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

# 無音と判定する振幅（-50dBFS）。
SILENCE_RMS = 10 ** (-50 / 20)
# 目標フレームのうち非無音が占めるべき最小割合。
MIN_NONSILENT_RATIO = 0.5
# F0追従を合格にする、目標が有声のフレームに対する一致率の下限。
MIN_VOICED_MATCH_RATIO = 0.8
# 1フレームを一致とみなす、目標F0からの許容誤差（cent）。
CENT_TOLERANCE = 50.0
# 有声判定に使う正規化自己相関の下限。
VOICING_CORRELATION = 0.6
F0_MIN_HZ = 65.0
F0_MAX_HZ = 1000.0
# F0推定の解析窓（サンプル数）。
FRAME_LENGTH = 2048


# {
#   責務: [
#     RenderMeasurement: 1件の歌唱出力WAVを目標F0と照合した測定結果を保持する
#   ]
#   フィールド: [
#     valid: WAVとして読めたか
#     reasons: 不合格の理由コード（測れない項目も含む）
#     sample_rate: 読めたWAVのサンプルレート（読めない場合は None）
#     duration_sec: 音声の長さ（秒）
#     nonsilent_ratio: 目標フレームのうち非無音の割合
#     nonsilent_passed: 非無音の判定に合格したか
#     scored_frames: 目標が有声で、追従の評価に使ったフレーム数
#     voiced_match_ratio: 有声フレームのうち目標F0と許容誤差内で一致した割合
#     median_cent_error: 推定できた有声フレームの誤差中央値（cent）。測れない場合は None
#     f0_tracking_passed: F0追従の判定に合格したか
#   ]
#   補足: [
#     判定を満たさない項目や測れない項目は合格にしない。
#     内部推論の成功や歌唱モデルの完成を、この測定だけでは示さない。
#   ]
# }
@dataclass
class RenderMeasurement:
    valid: bool
    reasons: list[str] = field(default_factory=list)
    sample_rate: int | None = None
    duration_sec: float = 0.0
    nonsilent_ratio: float = 0.0
    nonsilent_passed: bool = False
    scored_frames: int = 0
    voiced_match_ratio: float = 0.0
    median_cent_error: float | None = None
    f0_tracking_passed: bool = False


# {
#   責務: [measure_render: 歌唱出力WAVを目標F0と照合し、非無音・F0追従・形式を測る]
#   引数: [
#     path: 検査するWAVファイル
#     target_f0_hz: フレームごとの目標F0（Hz）。0は無声
#     hop_sec: フレーム間隔（秒）
#     expected_sample_rate: 期待するサンプルレート。None なら確認しない
#   ]
#   戻り値: [RenderMeasurement: 測定結果と不合格理由]
#   処理: [
#     1: WAVを読み、モノラル16bit以外は unsupported_format とする
#     2: 期待サンプルレートと違えば sample_rate_mismatch とし、以降の測定をしない
#     3: 目標フレームごとのRMSで非無音を測る
#     4: 有声の目標フレームだけF0を推定し、一致率と誤差中央値を測る
#   ]
#   副作用: [ファイルを読むだけで、書き込みはしない]
#   エラー: [WAVとして読めない入力は valid=False と invalid_wav で返す]
# }
def measure_render(
    path: str | Path,
    target_f0_hz: list[float],
    hop_sec: float,
    expected_sample_rate: int | None = None,
) -> RenderMeasurement:
    try:
        with wave.open(str(path), "rb") as wav:
            channels = wav.getnchannels()
            sample_width = wav.getsampwidth()
            sample_rate = wav.getframerate()
            raw = wav.readframes(wav.getnframes())
    except (wave.Error, EOFError, OSError):
        return RenderMeasurement(valid=False, reasons=["invalid_wav"])

    if channels != 1 or sample_width != 2:
        return RenderMeasurement(
            valid=False, sample_rate=sample_rate, reasons=["unsupported_format"]
        )

    samples = np.frombuffer(raw, dtype="<i2").astype(np.float64) / 32768.0
    duration = len(samples) / sample_rate if sample_rate > 0 else 0.0
    if expected_sample_rate is not None and sample_rate != expected_sample_rate:
        # 期待と違うレートでは目標との時刻対応が保証されないため、追従を測らない。
        return RenderMeasurement(
            valid=True,
            sample_rate=sample_rate,
            duration_sec=duration,
            reasons=["sample_rate_mismatch"],
        )

    target = np.asarray(target_f0_hz, dtype=np.float64)
    centers = np.arange(len(target)) * hop_sec * sample_rate
    frame_rms = _frame_rms(samples, centers)
    nonsilent = frame_rms >= SILENCE_RMS
    nonsilent_ratio = float(nonsilent.mean()) if len(target) else 0.0
    nonsilent_passed = nonsilent_ratio >= MIN_NONSILENT_RATIO

    estimated = estimate_f0(samples, sample_rate, centers)
    voiced_target = target > 0
    scored = int(voiced_target.sum())
    voiced_match_ratio = 0.0
    median_error: float | None = None
    if scored > 0:
        est = estimated[voiced_target]
        ref = target[voiced_target]
        has_pitch = est > 0
        cent = np.zeros_like(ref)
        cent[has_pitch] = np.abs(1200.0 * np.log2(est[has_pitch] / ref[has_pitch]))
        matched = has_pitch & (cent <= CENT_TOLERANCE)
        voiced_match_ratio = float(matched.sum()) / scored
        if has_pitch.any():
            median_error = float(np.median(cent[has_pitch]))

    f0_passed = (
        scored > 0
        and voiced_match_ratio >= MIN_VOICED_MATCH_RATIO
        and median_error is not None
        and median_error <= CENT_TOLERANCE
    )

    reasons: list[str] = []
    if not nonsilent_passed:
        reasons.append("mostly_silent")
    if not f0_passed:
        reasons.append("f0_tracking_failed")

    return RenderMeasurement(
        valid=True,
        reasons=reasons,
        sample_rate=sample_rate,
        duration_sec=duration,
        nonsilent_ratio=nonsilent_ratio,
        nonsilent_passed=nonsilent_passed,
        scored_frames=scored,
        voiced_match_ratio=voiced_match_ratio,
        median_cent_error=median_error,
        f0_tracking_passed=f0_passed,
    )


# {
#   責務: [_frame_rms: フレーム中心ごとの窓内RMSを求める]
#   引数: [samples: モノラル音声（-1〜1）, centers: 各フレームの中心サンプル位置]
#   戻り値: [フレームごとのRMS。音声の外側は0]
# }
def _frame_rms(samples: np.ndarray, centers: np.ndarray) -> np.ndarray:
    half = FRAME_LENGTH // 2
    out = np.zeros(len(centers))
    for index, center in enumerate(centers):
        start = int(round(center)) - half
        segment = _window_segment(samples, start, FRAME_LENGTH)
        out[index] = math.sqrt(float(np.mean(segment * segment)))
    return out


# {
#   責務: [estimate_f0: フレームごとのF0を正規化自己相関のピークから推定する]
#   引数: [samples: モノラル音声（-1〜1）, sample_rate: サンプルレート, centers: 各フレームの中心サンプル位置]
#   戻り値: [フレームごとのF0（Hz）。無声・推定不能は 0]
#   処理: [
#     1: 窓内RMSが無音閾値未満なら無声とする
#     2: Hanning窓をかけた自己相関をFFTで求め、65〜1000Hzの範囲で最大のピークを探す
#     3: 有声判定の下限を満たしたピークを放物線補間し、F0に直す
#   ]
# }
def estimate_f0(samples: np.ndarray, sample_rate: int, centers: np.ndarray) -> np.ndarray:
    half = FRAME_LENGTH // 2
    window = np.hanning(FRAME_LENGTH)
    lag_min = max(2, int(math.floor(sample_rate / F0_MAX_HZ)))
    lag_max = min(FRAME_LENGTH // 2 - 2, int(math.ceil(sample_rate / F0_MIN_HZ)))
    out = np.zeros(len(centers))
    for index, center in enumerate(centers):
        start = int(round(center)) - half
        segment = _window_segment(samples, start, FRAME_LENGTH)
        if math.sqrt(float(np.mean(segment * segment))) < SILENCE_RMS:
            continue
        windowed = segment * window
        spectrum = np.fft.rfft(windowed, 2 * FRAME_LENGTH)
        corr = np.fft.irfft(np.abs(spectrum) ** 2, 2 * FRAME_LENGTH)[:FRAME_LENGTH]
        if corr[0] <= 0:
            continue
        corr = corr / corr[0]
        peak = lag_min + int(np.argmax(corr[lag_min : lag_max + 1]))
        if corr[peak] < VOICING_CORRELATION or peak <= lag_min or peak >= lag_max:
            continue
        left, mid, right = corr[peak - 1], corr[peak], corr[peak + 1]
        denominator = left - 2 * mid + right
        delta = 0.5 * (left - right) / denominator if denominator != 0 else 0.0
        lag = peak + delta
        if lag <= 0:
            continue
        f0 = sample_rate / lag
        if F0_MIN_HZ <= f0 <= F0_MAX_HZ:
            out[index] = f0
    return out


# {
#   責務: [_window_segment: 範囲外をゼロ埋めして固定長の窓を切り出す]
#   引数: [samples: 音声, start: 窓の先頭サンプル位置（負・超過可）, length: 窓の長さ]
#   戻り値: [長さ length の float 配列]
# }
def _window_segment(samples: np.ndarray, start: int, length: int) -> np.ndarray:
    segment = np.zeros(length)
    src_start = max(0, start)
    src_end = min(len(samples), start + length)
    if src_end > src_start:
        segment[src_start - start : src_end - start] = samples[src_start:src_end]
    return segment

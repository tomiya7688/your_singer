from __future__ import annotations

import array

# 素材の診断と候補の計画に使う閾値。実素材での校正は未実施のため暫定値である。
SHORT_CLIP_SEC = 1.0
SILENCE_RMS = 250.0
TONAL_PEAK_RATIO = 12.0
MUSIC_TONAL_FRACTION = 0.5
FRAME_SEC = 0.040
HOP_SEC = 0.020


# {
#   責務: [
#     diagnose_audio: 原音から音量・無音率・調性の割合を測り、素材の種類を暫定判定する
#   ]
#   処理: [
#     1: 短い音声と無音を判定する
#     2: 有声フレームの調性(ピーク対平均のスペクトル比)を測る
#     3: 調性の割合から会話・音楽混入・判定不能に分ける
#   ]
#   引数: [
#     samples: PCM16モノラル, sample_rate: サンプルレート
#   ]
#   戻り値: [
#     diagnosis: 判定種別・指標・理由
#   ]
#   補足: [閾値は合成音で確認した暫定値。実素材の校正は未実施]
# }
def diagnose_audio(samples: array.array, sample_rate: int) -> dict:
    import numpy as np

    duration = len(samples) / sample_rate if sample_rate > 0 else 0.0
    if sample_rate <= 0 or duration < SHORT_CLIP_SEC:
        return _result("too_short", 0.0, 0.0, ["音声が短すぎるため判定できません"], duration)

    frame = max(1, int(sample_rate * FRAME_SEC))
    hop = max(1, int(sample_rate * HOP_SEC))
    x = np.asarray(samples, dtype=np.float64)
    rms_values = []
    tonal_flags = []
    window = np.hanning(frame)
    for start in range(0, len(x) - frame + 1, hop):
        block = x[start : start + frame]
        rms = float(np.sqrt(np.mean(block * block)))
        rms_values.append(rms)
        if rms < SILENCE_RMS:
            continue
        spectrum = np.abs(np.fft.rfft(block * window)) ** 2 + 1e-12
        tonal_flags.append(float(spectrum.max() / spectrum.mean()) >= TONAL_PEAK_RATIO)

    if not rms_values or max(rms_values) < SILENCE_RMS:
        return _result("no_signal", 1.0, 0.0, ["有効な音量のフレームがありません"], duration)

    silence_ratio = sum(1 for v in rms_values if v < SILENCE_RMS) / len(rms_values)
    if not tonal_flags:
        return _result(
            "speech_like", silence_ratio, 0.0, ["有声フレームが少なく調性を測れません"], duration
        )

    tonal_fraction = sum(tonal_flags) / len(tonal_flags)
    if tonal_fraction >= MUSIC_TONAL_FRACTION:
        return _result(
            "music_present",
            silence_ratio,
            tonal_fraction,
            ["持続的な調性が多く、伴奏混入の可能性があります"],
            duration,
        )
    return _result(
        "speech_like", silence_ratio, tonal_fraction, ["調性が少なく、会話寄りの素材です"], duration
    )


# {
#   責務: [
#     plan_candidates: 判定種別から生成する音声候補の種類を決める。失敗しても原音は必ず残す
#   ]
#   引数: [
#     diagnosis: diagnose_audioの結果
#   ]
#   戻り値: [
#     plan: candidatesの一覧(raw, separated, light_cleaned)と理由
#   ]
#   処理: [
#     1: 原音は常に含める 2: 音楽混入と判定不能は分離候補を加える(安全側) 3: 会話寄りは分離を掛けず軽整音だけ加える
#   ]
# }
def plan_candidates(diagnosis: dict) -> dict:
    kind = diagnosis["kind"]
    if kind == "speech_like":
        candidates = ["raw", "light_cleaned"]
    elif kind in ("music_present", "unknown"):
        # 判定できない素材は安全側に倒し、従来どおり分離を通す
        candidates = ["raw", "separated"]
    else:
        # 無音・短い入力は分離しても意味が無いため、原音だけ残す
        candidates = ["raw"]
    return {"candidates": candidates, "reason": kind, "original_kept": True}


# {
#   責務: [
#     _result: 診断結果の辞書を組み立てる
#   ]
#   引数: [kind: 種別, silence_ratio: 無音率, tonal_fraction: 調性の割合, reasons: 理由, duration: 長さ(秒)]
#   戻り値: [diagnosis: 診断結果]
# }
def _result(
    kind: str, silence_ratio: float, tonal_fraction: float, reasons: list[str], duration: float
) -> dict:
    return {
        "kind": kind,
        "duration_sec": round(duration, 3),
        "silence_ratio": round(silence_ratio, 4),
        "tonal_fraction": round(tonal_fraction, 4),
        "reasons": reasons,
    }

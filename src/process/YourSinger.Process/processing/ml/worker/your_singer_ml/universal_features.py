from __future__ import annotations

from pathlib import Path

from .f0_octave import annotate_f0_records
from .mfa_alignment import ALIGNMENT_METHOD, MfaForcedAligner
from .mfa_alignment_result import MfaLyricError
from .audio_features import (
    _coefficient_of_variation,
    _extract_frame_features,
    _load_pcm16_mono,
    _pitch_range_semitones,
    _relative,
    _stddev,
    _write_feature,
)
from .transcription_alignment import (
    _phonemize,
    _transcribe,
    align_phonemes as _align_phonemes_impl,
)


# {
#   責務: [
#     extract_universal_features: 音声区間から文字起こし・音素・音響特徴量を抽出する
#   ]
#   処理: [
#     1: 入力音声と作業領域を読み込む
#     2: 文字起こしまたは修正歌詞から音素境界を実測する
#     3: 音響特徴量を保存し集約値を返す
#   ]
#   引数: [
#     payload: segment ID、音声パス、作業領域、キャッシュキー、任意の修正歌詞を含む要求
#   ]
#   戻り値: [
#     feature: 文字起こし、音素、特徴量パス、品質値を含む抽出結果
#   ]
#   エラー: [
#     音声の読み込みまたは特徴量抽出に失敗した場合に失敗する
#   ]
# }
def extract_universal_features(payload: dict) -> dict:
    segment_id = str(payload["segment_id"])
    source_id = str(payload["source_id"])
    audio_path = Path(payload["audio_path"]).resolve()
    workspace = Path(payload["workspace_path"]).resolve()
    cache_key = str(payload["cache_key"])

    sample_rate, samples = _load_pcm16_mono(audio_path)
    duration_sec = len(samples) / max(1, sample_rate)

    transcript, asr_confidence, alignment_units = _resolve_transcript(payload, audio_path)
    # 修正歌詞は再認識しないため、ASR信頼度0は算出不可であり低信頼ではない。
    asr_confidence_status = (
        "unavailable" if payload.get("transcript_override") is not None else "measured"
    )
    phonemes = _phonemize(transcript)
    (
        phoneme_timings,
        alignment_confidence,
        alignment_method,
        alignment_warning,
        measurement_reference,
        lyric_status,
    ) = _align_training_phonemes(
        audio_path, workspace, phonemes, duration_sec, asr_confidence, alignment_units
    )

    # 音声フレームごとのF0、エネルギー、有声判定を抽出する。
    f0_values, energy_values, voicing_values = _extract_frame_features(
        samples,
        sample_rate,
    )
    # 複数推定器の照合結果をF0 recordへ追加する(既存キーは変えない)。
    f0_provenance = annotate_f0_records(f0_values, samples, sample_rate)
    f0_path, energy_path, voicing_path = _write_feature_series(
        workspace, segment_id, f0_values, energy_values, voicing_values
    )
    summary = _summarize_feature_series(f0_values, energy_values, voicing_values)
    voiced_ratio = summary["voiced_ratio"]

    # 音響系列と音素数から区間全体の韻律要約を作る。
    style = {
        "speaking_rate": len(phonemes) / max(duration_sec, 0.001),
        "pitch_range_semitones": summary["pitch_range_semitones"],
        "energy_variation": summary["energy_variation"],
        "pause_ratio": 1.0 - voiced_ratio,
    }

    # C#側のUniversalVoiceSegment形式に合わせて抽出結果を返す。
    return {
        "segment_id": segment_id,
        "source_id": source_id,
        "speaker_id": None,
        "content_type": "ambiguous",
        "audio_path": _relative(audio_path, workspace),
        "cache_key": cache_key,
        "transcript": transcript,
        "asr_confidence": asr_confidence,
        "asr_confidence_status": asr_confidence_status,
        "phonemes": phoneme_timings,
        "alignment_confidence": alignment_confidence,
        "alignment_confidence_status": _alignment_confidence_status(
            alignment_method, phoneme_timings, asr_confidence_status
        ),
        "alignment_method": alignment_method,
        "alignment_warning": alignment_warning,
        "alignment_measurement": measurement_reference,
        "lyric_status": lyric_status,
        "f0_provenance": f0_provenance,
        "f0_feature_path": f0_path,
        "energy_feature_path": energy_path,
        "voicing_feature_path": voicing_path,
        "pitch_reliability": summary["pitch_reliability"],
        "mean_f0_hz": summary["mean_f0_hz"],
        "f0_std_dev_hz": summary["f0_std_dev_hz"],
        "mean_energy": summary["mean_energy"],
        "voiced_ratio": voiced_ratio,
        "style_prosody": style,
        "speaker_embedding": [],
    }


# {
#   責務: [_resolve_transcript: 文字起こしを再認識するか利用者の修正歌詞を採用するか決める]
#   処理: [1: 修正歌詞が無ければ音声を認識する 2: 修正歌詞があれば再認識せずそのまま採用する]
#   引数: [payload: transcript_override を含む要求, audio_path: 認識対象の音声]
#   戻り値: [transcription: 文字起こし、認識信頼度、ASR単語時刻]
#   エラー: [修正歌詞が文字列でない場合は ValueError]
# }
def _resolve_transcript(payload: dict, audio_path: Path) -> tuple[str, float, list[dict]]:
    transcript_override = payload.get("transcript_override")
    if transcript_override is None:
        return _transcribe(audio_path)
    # 利用者の修正歌詞を再認識結果で上書きせず、その発音列を再実測する。
    if not isinstance(transcript_override, str):
        raise ValueError("文字起こし修正は文字列で指定してください。")
    return transcript_override, 0.0, []


# {
#   責務: [_alignment_confidence_status: 音素境界の信頼度が実測値か未校正かを返す]
#   処理: [1: MFA実測方式は信頼度が未校正なのでuncalibrated 2: 音素が無ければunavailable 3: 推定方式は算出した値なのでmeasured]
#   引数: [alignment_method: 境界の求め方, phoneme_timings: 音素時刻, asr_confidence_status: ASR信頼度の状態]
#   戻り値: [status: measured / uncalibrated / unavailable]
# }
def _alignment_confidence_status(
    alignment_method: str, phoneme_timings: list[dict], asr_confidence_status: str
) -> str:
    if alignment_method == ALIGNMENT_METHOD:
        return "uncalibrated"
    if not phoneme_timings:
        return "unavailable"
    # 推定方式の信頼度はASR信頼度から算出する。ASRが算出不可なら推定値も算出不可。
    return "unavailable" if asr_confidence_status == "unavailable" else "measured"


# {
#   責務: [_write_feature_series: F0・エネルギー・有声判定の系列を別ファイルに保存する]
#   処理: [1: 後続工程が個別に読み込めるよう系列ごとに features 配下へ書き出す]
#   引数: [workspace: 作業領域, segment_id: 区間ID, f0_values: F0系列, energy_values: エネルギー系列, voicing_values: 有声判定系列]
#   戻り値: [paths: F0・エネルギー・有声判定の作業領域相対パス]
#   エラー: [書き込みに失敗した場合は呼出元へ伝える]
# }
def _write_feature_series(
    workspace: Path,
    segment_id: str,
    f0_values: list[dict],
    energy_values: list[dict],
    voicing_values: list[dict],
) -> tuple[str, str, str]:
    return tuple(
        _write_feature(
            workspace / "features" / series_name / f"{segment_id}.json", series_values, workspace
        )
        for series_name, series_values in (
            ("f0", f0_values),
            ("energy", energy_values),
            ("voicing", voicing_values),
        )
    )


# {
#   責務: [_summarize_feature_series: 音響系列から区間全体の集約値を計算する]
#   処理: [1: 有声F0の平均・標準偏差・音域・信頼度を求める 2: エネルギー平均と変動、有声率を求める]
#   引数: [f0_values: F0系列, energy_values: エネルギー系列, voicing_values: 有声判定系列]
#   戻り値: [summary: 平均F0、F0標準偏差、音域、信頼度、平均エネルギー、エネルギー変動、有声率]
#   エラー: [なし(空の系列は0として扱う)]
# }
def _summarize_feature_series(
    f0_values: list[dict], energy_values: list[dict], voicing_values: list[dict]
) -> dict:
    voiced_f0_items = [item for item in f0_values if item["value"] > 0.0]
    voiced_f0 = [item["value"] for item in voiced_f0_items]
    energy_series = [item["value"] for item in energy_values]
    return {
        "mean_f0_hz": sum(voiced_f0) / max(1, len(voiced_f0)),
        "f0_std_dev_hz": _stddev(voiced_f0),
        "pitch_range_semitones": _pitch_range_semitones(voiced_f0),
        "pitch_reliability": sum(item.get("confidence", 0.0) for item in voiced_f0_items)
        / max(1, len(voiced_f0)),
        "mean_energy": sum(energy_series) / max(1, len(energy_series)),
        "energy_variation": _coefficient_of_variation(energy_series),
        "voiced_ratio": sum(1 for item in voicing_values if item["value"] >= 0.5)
        / max(1, len(voicing_values)),
    }


# {
#   責務: [_align_training_phonemes: 実測を優先し音素時刻の方式と限界を返す]
#   処理: [1: 同梱MFAで音素境界を実測する 2: 未対応発音や不正出力を推定値と区別する]
#   引数: [audio_path: 音声, workspace: 作業領域, phonemes: 内部音素列, duration_sec: 音声長, asr_confidence: 認識信頼度, alignment_units: ASR単語時刻]
#   戻り値: [alignment: 音素時刻、未校正の信頼度、方式、警告、実測記録参照（推定時はNone）、歌詞状態（matched / lyric_mismatch / unsupported_phoneme / invalid_format、音素なし・歌詞由来でない失敗はNone）]
#   エラー: [必須資源の欠落やMFA実行失敗は呼出元へ伝える]
# }
def _align_training_phonemes(
    audio_path: Path,
    workspace: Path,
    phonemes: list[str],
    duration_sec: float,
    asr_confidence: float,
    alignment_units: list[dict],
) -> tuple[list[dict], float, str, str | None, dict | None, str | None]:
    if not phonemes:
        return [], 0.0, "unavailable", "文字起こしから音素を取得できませんでした。", None, None
    try:
        measurement = MfaForcedAligner().measure(audio_path, phonemes, duration_sec, workspace)
    except ValueError as error:
        # 推定値には実測方式を付けず、歌唱学習の既存検証で拒否できるようにする。
        timings, confidence, method = _align_phonemes(
            phonemes, duration_sec, asr_confidence, alignment_units
        )
        # 歌詞状態は歌詞由来の不一致だけを記録し、それ以外の失敗は未評価(None)とする。
        lyric_status = error.lyric_status if isinstance(error, MfaLyricError) else None
        return timings, confidence, method, str(error), None, lyric_status
    # 保存・参照の失敗を推定値の成功へ変換しない。
    return (
        measurement.timings,
        0.0,
        ALIGNMENT_METHOD,
        "MFA境界の正確さは未確認です。信頼度は未校正のため0を記録しています。",
        measurement.reference(workspace),
        "matched",
    )


# {
#   責務: [
#     _align_phonemes: 互換用音素化関数を注入して音素時刻を推定する
#   ]
#   処理: [1: モジュール内のアラインメント処理へ音素化関数を渡す]
#   引数: [
#     phonemes: 音素列
#     duration_sec: 区間長（秒）
#     asr_confidence: ASR信頼度
#     alignment_units: ASR単語時刻
#   ]
#   戻り値: [alignment: 音素時刻・信頼度・推定方式]
# }
def _align_phonemes(
    phonemes: list[str],
    duration_sec: float,
    asr_confidence: float,
    alignment_units: list[dict] | None = None,
) -> tuple[list[dict], float, str]:
    return _align_phonemes_impl(
        phonemes,
        duration_sec,
        asr_confidence,
        alignment_units,
        _phonemize,
    )

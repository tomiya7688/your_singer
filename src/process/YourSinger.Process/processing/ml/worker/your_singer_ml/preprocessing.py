from __future__ import annotations

import os
import re
import subprocess
import wave
from datetime import datetime, timezone
from pathlib import Path

from .audio_features import _load_pcm16_mono
from .audio_quality import AudioQualityAnalyzer
from .candidate_routing import diagnose_audio, plan_candidates
from .mdx_separation import MDX_MODEL_FILES, MdxVocalSeparator, weights_path_for
from .separation_weights import ensure_separation_weights
from .vocal_separation import DemucsVocalSeparator
from .voice_activity_segmentation import VoiceActivitySegmenter
from .window_classifier import (
    HOP_SECONDS,
    MIN_SAMPLE_RATE,
    WINDOW_SECONDS,
    classify_windows,
    merge_windows,
)

# 窓単位判定の記録形式の版。読む側は版と status を見て扱いを決める。
WINDOW_SEGMENT_SCHEMA_VERSION = 1


# {
#   責務: [
#     preprocess_audio: 入力音声を分離・整音し学習候補区間と品質情報を作る
#   ]
#   処理: [
#     1: 要求値と出力先を検証する
#     2: 原音の軽整音を作ってから歌声分離・整音・区間分割を行う
#     3: 失敗した場合は理由を設定し、作れた成果物の履歴を返す
#   ]
#   引数: [payload: source_id、input_path、workspace_path、stage_versionを含む要求]
#   戻り値: [音声パス、候補区間、品質情報、処理履歴を含む抽出結果。分離以降の失敗はerror_messageを持ち分離・整音のパスを空にする]
#   エラー: [入力音声またはsource_idが不正な場合に失敗する]
# }
def preprocess_audio(payload: dict) -> dict:
    # 出力ファイル名へ安全に使えるsource_idだけを受け付ける。
    source_id = str(payload["source_id"])
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,127}", source_id) is None:
        raise ValueError("source_idは英数字、アンダースコア、ハイフンで構成してください。")

    # 入力と作業領域を絶対パスに正規化してから存在確認する。
    input_path = Path(payload["input_path"]).resolve()
    workspace = Path(payload["workspace_path"]).resolve()
    stage_version = str(payload["stage_version"])
    if not input_path.exists():
        raise FileNotFoundError(f"入力音声が見つかりません: {input_path}")

    # 前処理段階ごとに出力先を分ける。
    separated_path = workspace / "separated" / f"{source_id}.wav"
    cleaned_path = workspace / "cleaned" / f"{source_id}.wav"
    raw_cleaned_path = workspace / "cleaned_raw" / f"{source_id}.wav"
    segments_dir = workspace / "segments"
    for directory in (
        separated_path.parent,
        cleaned_path.parent,
        raw_cleaned_path.parent,
        segments_dir,
    ):
        directory.mkdir(parents=True, exist_ok=True)

    history: list[dict] = []
    # 分離が使えない素材でも原音側の候補が残るよう、分離より先に作る。
    raw_cleanup_error = _clean_raw(input_path, raw_cleaned_path, workspace, history)
    result = {
        "source_id": source_id,
        "stage_version": stage_version,
        "raw_audio_path": _relative(input_path, workspace),
        "separated_audio_path": None,
        "cleaned_audio_path": None,
        "segments": [],
        "history": history,
        "raw_cleanup_error": raw_cleanup_error,
        "window_segments": None,
        "error_message": None,
        # 分離モデルの重みを初回に揃える。取得できなくても既存の分離経路は止めない。
        "separation_weights": ensure_separation_weights(),
    }
    try:
        result.update(
            _process_vocals(input_path, separated_path, cleaned_path, segments_dir, result)
        )
    # Demucsは失敗をSystemExitで返すことがあるため、あわせて受ける。
    except (Exception, SystemExit) as error:
        reasons = [str(error) or f"歌声の前処理に失敗しました({type(error).__name__})"]
        if raw_cleanup_error is not None:
            reasons.append(f"原音の軽整音にも失敗しました: {raw_cleanup_error}")
        result["error_message"] = "\n".join(reasons)
    return result


# {
#   "責務": "_process_vocals: 歌声を分離・整音し、学習候補区間と品質情報を作る",
#   "処理": ["1: 分離して声が消えていないか確認する", "2: 整音する", "3: 区間分割と品質分析をする"],
#   "引数": ["input_path: 原音", "separated_path: 分離の保存先", "cleaned_path: 整音の保存先", "segments_dir: 区間の保存先", "result: 作業中の結果(履歴を追記し分離モデルを設定する)"],
#   "戻り値": ["outputs: 成功した場合だけ公開する音声パス・区間・品質"],
#   "エラー": ["分離・整音・区間分割・分析の失敗と、分離結果が完全な無音の場合に失敗する"]
# }
def _process_vocals(
    input_path: Path,
    separated_path: Path,
    cleaned_path: Path,
    segments_dir: Path,
    result: dict,
) -> dict:
    workspace = segments_dir.parent
    history = result["history"]
    # 原音の診断と候補計画は記録に残す。分離の要否は後段の候補選択に委ね、分離は従来どおり常に行う。
    diagnosis, window_segments = _analyze_source(input_path)
    plan = plan_candidates(diagnosis)
    # 混合音声を歌声として誤用しないよう、分離に失敗したら後段へ進まない。
    separation = _separate_vocals(input_path, separated_path)
    history.append(_history("separation", separation["stage_version"], separated_path, workspace))
    result["separation_model"] = separation["separation_model"]
    result["separation_fallback"] = separation["fallback_reason"]
    # 完全な無音は閾値を使わずに声の消失と判断できる。小さい音の判定は基準値が決まるまでしない。
    if _is_digital_silence(separated_path) and _is_digital_silence(input_path) is False:
        raise RuntimeError(
            "分離結果が完全な無音です。入力は無音ではないため、分離音声を学習に使いません。"
        )

    # 歌声トラックをノイズ低減・音量正規化して保存する。
    _clean_audio(separated_path, cleaned_path)
    history.append(
        _history("denoise_normalize", "ffmpeg-afftdn-loudnorm-v1", cleaned_path, workspace)
    )

    # 整音済み音声から学習候補区間を検出する。
    segments = VoiceActivitySegmenter.detect_and_export(
        cleaned_path,
        segments_dir,
        result["source_id"],
        workspace,
        _run,
    )
    history.append(_history("vad_segmentation", "energy-vad-v1", segments_dir, workspace))

    return {
        "separated_audio_path": _relative(separated_path, workspace),
        "cleaned_audio_path": _relative(cleaned_path, workspace),
        "segments": segments,
        "diagnosis": diagnosis,
        "candidate_plan": plan,
        "window_segments": window_segments,
        # 波形指標を専用分析器へ渡し品質レポートを作る。
        "quality": AudioQualityAnalyzer.analyze(input_path, separated_path, cleaned_path),
    }


# {
#   "責務": "_analyze_source: 原音を1回読み、素材の診断と窓単位の判定を作る。読めない形式は判定不能として残す",
#   "処理": [
#     "PCM16 WAVとして読む",
#     "読めなければ判定失敗の診断と窓単位の判定なしを返す",
#     "読めれば同じサンプルで診断と窓単位の判定を行う"
#   ],
#   "引数": ["input_path: 原音WAV"],
#   "戻り値": ["diagnosis: 診断結果(判定失敗時はunknown)", "window_segments: 窓単位の判定(サンプルが無い場合はNone)"],
#   "エラー": ["なし。読めない入力は例外にせず判定失敗として返す"]
# }
def _analyze_source(input_path: Path) -> tuple[dict, dict | None]:
    try:
        sample_rate, samples = _load_pcm16_mono(input_path)
    except (ValueError, wave.Error, OSError) as error:
        diagnosis = {
            "kind": "unknown",
            "duration_sec": 0.0,
            "silence_ratio": 0.0,
            "tonal_fraction": 0.0,
            "reasons": [f"診断できませんでした: {error}"],
        }
        return diagnosis, None
    return diagnose_audio(samples, sample_rate), _window_segment_record(samples, sample_rate)


# {
#   "責務": "_window_segment_record: 同じサンプルから1.0秒窓の歌唱・音声判定を作り、連続区間と合わせて記録の辞書にする",
#   "処理": [
#     "サンプルレートが判定の下限未満なら判定せず、理由付きのunavailableを返す",
#     "窓ごとに判定する",
#     "同じlabelの連続を区間にまとめる",
#     "窓の時刻と判定を記録する(判定理由は記録の大きさを抑えるため含めない)"
#   ],
#   "引数": [
#     "samples: PCM16モノラルのサンプル列",
#     "sample_rate: サンプルレート(Hz)"
#   ],
#   "戻り値": ["記録: schema_version, status, threshold_status, window_seconds, hop_seconds, window_count, ambiguous_fraction, segments, windows を持つ辞書"],
#   "エラー": ["なし。下限未満のサンプルレートは例外にせずunavailableとして返す"]
# }
def _window_segment_record(samples, sample_rate: int) -> dict:
    if sample_rate < MIN_SAMPLE_RATE:
        return {
            "schema_version": WINDOW_SEGMENT_SCHEMA_VERSION,
            "status": "unavailable",
            "threshold_status": "provisional_uncalibrated",
            "reason": f"サンプルレートが{MIN_SAMPLE_RATE}Hz未満のため窓単位の判定を行いません: {sample_rate}",
            "window_seconds": WINDOW_SECONDS,
            "hop_seconds": HOP_SECONDS,
            "window_count": 0,
            "ambiguous_fraction": 0.0,
            "segments": [],
            "windows": [],
        }

    windows = classify_windows(samples, sample_rate)
    merged = merge_windows(windows)
    return {
        "schema_version": WINDOW_SEGMENT_SCHEMA_VERSION,
        "status": "computed",
        "threshold_status": "provisional_uncalibrated",
        "reason": None,
        "window_seconds": WINDOW_SECONDS,
        "hop_seconds": HOP_SECONDS,
        "window_count": merged["window_count"],
        "ambiguous_fraction": merged["ambiguous_fraction"],
        "segments": merged["segments"],
        "windows": [
            {
                "start_sec": window["start_sec"],
                "end_sec": window["end_sec"],
                "label": window["label"],
                "confidence": window["confidence"],
            }
            for window in windows
        ],
    }


# {
#   "責務": "_clean_raw: 分離を通さない軽整音の候補を作る",
#   "処理": ["1: 原音へ整音を適用する", "2: 成功した場合だけ履歴へ記録する"],
#   "引数": ["input_path: 原音", "output_path: 保存先", "workspace: 作業領域", "history: 履歴の追記先"],
#   "戻り値": ["error: 失敗理由。成功した場合は None"]
# }
def _clean_raw(input_path: Path, output_path: Path, workspace: Path, history: list) -> str | None:
    try:
        _clean_audio(input_path, output_path)
    # 比較用の候補なので、どの失敗でも主の処理は止めずに理由を返す。
    except Exception as error:
        return str(error)
    history.append(
        _history("denoise_normalize_raw", "ffmpeg-afftdn-loudnorm-v1", output_path, workspace)
    )
    return None


# {
#   "責務": "_is_digital_silence: PCM16以下のWAVが完全な無音か調べる",
#   "処理": ["1: 少しずつ読み、無音値以外があれば打ち切る"],
#   "引数": ["path: 調べるWAV"],
#   "戻り値": ["silent: 完全な無音なら真、音があれば偽、読めない場合は None"]
# }
def _is_digital_silence(path: Path) -> bool | None:
    try:
        with wave.open(str(path), "rb") as audio:
            # 8bit PCMだけは符号なしで、無音が0x80になる。
            quiet = 0x80 if audio.getsampwidth() == 1 else 0
            while frames := audio.readframes(65536):
                if frames.count(quiet) != len(frames):
                    return False
        return True
    except (OSError, EOFError, wave.Error):
        return None


# {
#   責務: [SEPARATOR_ENV: 歌声の分離器を選ぶ環境変数名]
#   処理: [未設定なら既定のmdx-kim（Demucsとの BSS-eval で全4件高かった）、demucsならDemucs、mdx-vocならMDX-Netを使う]
# }
SEPARATOR_ENV = "YOURSINGER_VOCAL_SEPARATOR"
# 既定の歌声分離器。BSS-eval（museval）で、Demucs（htdemucs）より4件すべてでSDRが高かったMDX-Net Kim_Vocal_2を既定にする。
DEFAULT_SEPARATOR = "mdx-kim"


# {
#   責務: [
#     _separate_vocals: 環境変数で選んだ分離器へ歌声分離を委譲する
#   ]
#   処理: [
#     1: 分離器の名前を読む
#     2: demucsならDemucsで分離する
#     3: MDXの重みが無ければ理由を残してDemucsで分離する
#     4: 重みがあればMDX-Netで分離する
#   ]
#   引数: [input_path: 分離する音声, output_path: 歌声の保存先]
#   戻り値: [stage_version・separation_model・fallback_reason を含む辞書]
#   エラー: [未知の分離器名はValueError、分離の失敗は分離器から伝播する]
# }
def _separate_vocals(input_path: Path, output_path: Path) -> dict:
    choice = os.environ.get(SEPARATOR_ENV, DEFAULT_SEPARATOR)
    if choice == "demucs":
        DemucsVocalSeparator.separate_vocals(input_path, output_path)
        return {
            "stage_version": "demucs-v4",
            "separation_model": DemucsVocalSeparator.model_info(),
            "fallback_reason": None,
        }
    if choice not in MDX_MODEL_FILES:
        raise ValueError(f"未知の歌声分離器です: {choice}")
    if not weights_path_for(choice).exists():
        reason = f"分離の重みが無いためDemucsを使いました: {MDX_MODEL_FILES[choice]}"
        DemucsVocalSeparator.separate_vocals(input_path, output_path)
        return {
            "stage_version": "demucs-v4",
            "separation_model": DemucsVocalSeparator.model_info(),
            "fallback_reason": reason,
        }
    MdxVocalSeparator.separate_vocals(input_path, output_path, choice)
    return {
        "stage_version": f"mdx-net-v1:{choice}",
        "separation_model": MdxVocalSeparator.model_info(choice),
        "fallback_reason": None,
    }


# {
#   責務: [_clean_audio: 歌声WAVへ帯域制限・ノイズ低減・音量正規化を適用する]
#   処理: [1: ffmpegへPCM16 mono出力を要求する]
#   引数: [input_path: 整音する歌声, output_path: 整音結果]
#   戻り値: []
#   エラー: [ffmpegが失敗した場合にRuntimeErrorを送出する]
#   副作用: [output_pathへ整音済み音声を書き込む]
# }
def _clean_audio(input_path: Path, output_path: Path) -> None:
    _run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(input_path),
            "-af",
            "highpass=f=60,lowpass=f=18000,afftdn=nf=-25,loudnorm=I=-18:LRA=11:TP=-1.5",
            "-ac",
            "1",
            "-ar",
            "48000",
            "-c:a",
            "pcm_s16le",
            str(output_path),
        ]
    )


# {
#   責務: [_run: 外部コマンドを実行し失敗内容を呼び出し元へ伝える]
#   処理: [1: 標準出力と標準エラーを取得して終了コードを確認する]
#   引数: [command: 実行するコマンドと引数]
#   戻り値: []
#   エラー: [終了コードが0以外の場合にRuntimeErrorを送出する]
# }
def _run(command: list[str]) -> None:
    completed = subprocess.run(
        command,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        check=False,
    )

    if completed.returncode != 0:
        raise RuntimeError(
            f"外部音声処理に失敗しました: {' '.join(command[:3])}\n{completed.stderr}"
        )


# {
#   責務: [_relative: workspaceを基準に音声パスを表現する]
#   処理: [1: workspace内ならPOSIX相対パス、外なら絶対パスを返す]
#   引数: [path: 対象ファイル, workspace: 相対パスの基準]
#   戻り値: [audio_path: 相対パスまたは絶対パス]
# }
def _relative(path: Path, workspace: Path) -> str:
    try:
        return path.resolve().relative_to(workspace.resolve()).as_posix()
    except ValueError:
        return str(path.resolve())


# {
#   責務: [_history: 前処理段階の版・完了時刻・出力先を記録する]
#   処理: [1: outputをworkspace相対表記へ変換し履歴レコードを作る]
#   引数: [stage: 処理段階, version: 処理版, output: 出力パス, workspace: 相対パスの基準]
#   戻り値: [history: 保存可能な処理履歴]
# }
def _history(stage: str, version: str, output: Path, workspace: Path) -> dict:
    return {
        "stage": stage,
        "version": version,
        "completed_at": datetime.now(timezone.utc).isoformat(),
        "output_path": _relative(output, workspace),
    }

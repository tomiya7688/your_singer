from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from .diffsinger_duration_input import SOURCE_LOCK
from .process_tree import run_reclaiming
from .run_report import lock_revision
from .singing_render_check import measure_render

DEFAULT_TIMEOUT_SECONDS = 600
VERIFICATION_SEED = 0
MIN_MIDI_NOTE = 21
MAX_MIDI_NOTE = 108
DEFAULT_HOP_SEC = 512 / 44100.0


# {
#   責務: [midi_to_hz: MIDIノート番号を周波数(Hz)へ変換する]
#   引数: [midi: MIDIノート番号]
#   戻り値: [hz: 周波数(Hz)]
# }
def midi_to_hz(midi: int) -> float:
    return 440.0 * (2.0 ** ((midi - 69) / 12.0))


# {
#   責務: [parse_phrases: 検証する歌唱フレーズ一覧が安全な形式・範囲か確認する]
#   引数: [value: id・lyrics・notesを含む一覧]
#   戻り値: [phrases: 検証済みの一覧]
#   エラー: [空・重複id・不正なid・空の歌詞・不正なMIDIノートや拍長は ValueError]
# }
def parse_phrases(value) -> list[dict]:
    if not isinstance(value, list) or not value:
        raise ValueError("検証する歌唱フレーズがありません。")
    seen: set[str] = set()
    phrases: list[dict] = []
    for item in value:
        identifier = item.get("id") if isinstance(item, dict) else None
        lyrics = item.get("lyrics") if isinstance(item, dict) else None
        notes = item.get("notes") if isinstance(item, dict) else None
        if (
            not isinstance(identifier, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,40}", identifier)
            or identifier.lower() in seen
            or not isinstance(lyrics, str)
            or not lyrics.strip()
            or not isinstance(notes, list)
            or not notes
        ):
            raise ValueError("検証する歌唱フレーズの指定が不正です。")
        seen.add(identifier.lower())
        validated_notes = [_validate_note(note) for note in notes]
        phrases.append(dict(id=identifier, lyrics=lyrics, notes=validated_notes))
    return phrases


def _validate_note(note) -> dict:
    if not isinstance(note, dict):
        raise ValueError("音符の形式が不正です。")
    lyric = note.get("lyric")
    midi = note.get("midi")
    duration_sec = note.get("duration_sec")
    if (
        not isinstance(lyric, str)
        or not lyric.strip()
        or isinstance(midi, bool)
        or not isinstance(midi, int)
        or not (MIN_MIDI_NOTE <= midi <= MAX_MIDI_NOTE)
        or isinstance(duration_sec, bool)
        or not isinstance(duration_sec, (int, float))
        or duration_sec <= 0
    ):
        raise ValueError("音符の音高または長さが許容範囲外です。")
    return dict(lyric=lyric, midi=midi, duration_sec=float(duration_sec))


# {
#   責務: [build_target_f0: 音符列からmeasure_render用の目標F0フレーム列を作る]
#   引数: [notes: 検証済み音符列, hop_sec: フレーム間隔(秒)]
#   戻り値: [target_f0: 各フレームの目標周波数(Hz)]
# }
def build_target_f0(notes: list[dict], hop_sec: float = DEFAULT_HOP_SEC) -> list[float]:
    target: list[float] = []
    for note in notes:
        frames = max(1, round(note["duration_sec"] / hop_sec))
        target.extend([midi_to_hz(note["midi"])] * frames)
    return target


def _source_revision() -> str | None:
    return lock_revision(SOURCE_LOCK).get("sha256")


# {
#   責務: [runtime_problem: 歌唱推論検証に必要な専用runtimeと公式ソースが揃っているか確認する]
#   引数: [trainer: 同梱DiffSingerフォルダ]
#   戻り値: [problem: 使えない理由。使えるなら None]
# }
def runtime_problem(trainer: Path) -> str | None:
    python = trainer / "runtime" / "python.exe"
    if not python.is_file():
        return "DiffSinger推論用の専用runtime(runtime/python.exe)が同梱されていません。"
    if not (trainer / "source" / "scripts").is_dir():
        return "DiffSinger公式ソース(source/scripts)が同梱されていません。"
    return None


# {
#   責務: [verify_singing_model: 書き出し済みDiffSinger声庫で歌唱推論を行い、生成WAVを測定して返す]
#   処理: [1: 入力と出力先を確認する 2: runtimeの有無を調べる 3: 専用Pythonで推論を実行する 4: 生成WAVをmeasure_renderで測定する]
#   引数: [payload: trainer_root・export_dir・output_dir・phrases・timeout_seconds(省略可)]
#   戻り値: [result: status は completed / runtime_unavailable / inference_failed]
#   副作用: [output_dir(新規)へ要求・ログ・WAV・report.jsonを書く]
#   エラー: [入力の不備や既存の出力先は ValueError]
# }
def verify_singing_model(payload: dict) -> dict:
    trainer = Path(payload["trainer_root"]).resolve()
    export_dir = Path(payload["export_dir"]).resolve()
    output = Path(payload["output_dir"]).resolve()
    phrases = parse_phrases(payload.get("phrases"))
    if not (export_dir / "dsconfig.yaml").is_file() or not (export_dir / "acoustic.onnx").is_file():
        raise ValueError("検証するDiffSinger声庫の必須ファイルがありません。")
    if output == trainer or trainer in output.parents:
        raise ValueError("検証の出力先はTrainer資源の外へ配置してください。")
    problem = runtime_problem(trainer)
    if problem is not None:
        return dict(status="runtime_unavailable", reason=problem)
    output.mkdir(parents=True, exist_ok=False)
    request_path = output / "request.json"
    request_path.write_text(
        json.dumps(
            dict(
                export_dir=str(export_dir),
                output_dir=str(output),
                phrases=phrases,
                seed=VERIFICATION_SEED,
            ),
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return _execute_inference(
        trainer, request_path, output, phrases, payload.get("timeout_seconds")
    )


def _execute_inference(
    trainer: Path,
    request_path: Path,
    output: Path,
    phrases: list[dict],
    timeout_seconds,
) -> dict:
    timeout = int(timeout_seconds) if timeout_seconds is not None else DEFAULT_TIMEOUT_SECONDS
    python = trainer / "runtime" / "python.exe"
    script = trainer / "source" / "scripts" / "infer_onnx.py"
    if not script.is_file():
        return dict(
            status="runtime_unavailable",
            reason="DiffSinger ONNX推論スクリプト(scripts/infer_onnx.py)が見つかりません。",
            target_revision=_source_revision(),
        )
    log_path = output / "inference.log"
    try:
        completed = run_reclaiming(
            [str(python), str(script), "--request", str(request_path)],
            cwd=trainer,
            timeout=timeout,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        log_path.write_text(completed.stdout or "", encoding="utf-8")
    except subprocess.TimeoutExpired as exception:
        log_path.write_text(exception.stdout or "", encoding="utf-8")
        return dict(
            status="inference_failed",
            reason="歌唱推論がタイムアウトしました。",
            target_revision=_source_revision(),
        )
    if completed.returncode != 0:
        return dict(
            status="inference_failed",
            reason=f"歌唱推論プロセスが異常終了しました(code={completed.returncode})。",
            target_revision=_source_revision(),
        )
    return _evaluate_outputs(output, phrases)


def _evaluate_outputs(output: Path, phrases: list[dict]) -> dict:
    measured: list[dict] = []
    for phrase in phrases:
        wav_path = output / f"{phrase['id']}.wav"
        if not wav_path.is_file():
            measured.append(dict(id=phrase["id"], error="missing_audio"))
            continue
        target_f0 = build_target_f0(phrase["notes"])
        result = measure_render(wav_path, target_f0, DEFAULT_HOP_SEC)
        measured.append(
            dict(
                id=phrase["id"],
                valid=result.valid,
                nonsilent_passed=result.nonsilent_passed,
                f0_tracking_passed=result.f0_tracking_passed,
                voiced_match_ratio=result.voiced_match_ratio,
                median_cent_error=result.median_cent_error,
                reasons=result.reasons,
                error=None if (result.valid and not result.reasons) else ",".join(result.reasons),
            )
        )
    return dict(
        status="completed",
        target_revision=_source_revision(),
        device="cpu",
        phrases=measured,
    )

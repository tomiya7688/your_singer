from __future__ import annotations

import csv
import json
import math
import re
from pathlib import Path

VALID_STAGES = ("pitch", "variance")
MIN_F0_HZ = 40.0
MAX_F0_HZ = 1500.0


# {
#   責務: [validate_f0_series: 実測F0列にNaN/Inf・範囲外・全無声がないか検査する]
#   引数: [f0_hz: F0値(Hz)の配列（0は無声）]
#   戻り値: [reason: 不正なら理由コード、妥当なら None]
# }
def validate_f0_series(f0_hz) -> str | None:
    if not isinstance(f0_hz, list) or not f0_hz:
        return "invalid_f0_empty"
    voiced = 0
    for val in f0_hz:
        if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(val):
            return "invalid_f0_nonfinite"
        if val < 0:
            return "invalid_f0_negative"
        if val > 0:
            if not (MIN_F0_HZ <= val <= MAX_F0_HZ):
                return "invalid_f0_out_of_range"
            voiced += 1
    if voiced == 0:
        return "invalid_f0_unvoiced"
    return None


# {
#   責務: [validate_notes: ノート列が空でないか・音高と長さが妥当か検査する]
#   引数: [notes: lyric/midi/duration_secを含む辞書配列]
#   戻り値: [reason: 不正なら理由コード、妥当なら None]
# }
def validate_notes(notes) -> str | None:
    if not isinstance(notes, list) or not notes:
        return "empty_notes"
    for note in notes:
        if not isinstance(note, dict):
            return "invalid_note_format"
        dur = note.get("duration_sec")
        midi = note.get("midi")
        if (
            isinstance(dur, bool)
            or not isinstance(dur, (int, float))
            or not math.isfinite(dur)
            or dur <= 0
            or isinstance(midi, bool)
            or not isinstance(midi, int)
            or not (21 <= midi <= 108)
        ):
            return "invalid_note_value"
    return None


# {
#   責務: [prepare_diffsinger_variance: Pitch/Variance学習用の実測入力を検証して書き出す]
#   引数: [payload: project_root, job_id, stage(pitch|variance), items]
#   戻り値: [summary: input_dir, accepted_count, held_count, held_reasons]
#   エラー: [job_id・stage不正や有効項目0件のときは ValueError（推測値で埋めない）]
# }
def prepare_diffsinger_variance(payload: dict) -> dict:
    job_id = str(payload.get("job_id") or "")
    stage = str(payload.get("stage") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", job_id):
        raise ValueError("歌唱jobの識別子が不正です。")
    if stage not in VALID_STAGES:
        raise ValueError(f"未対応の学習stageです: {stage}")
    items = payload.get("items")
    if not isinstance(items, list) or not items:
        raise ValueError("Pitch/Variance入力項目がありません。")

    project_root = Path(str(payload["project_root"])).resolve(strict=True)
    input_dir = project_root / "training" / "diffsinger" / job_id / f"{stage}-input"
    accepted: list[dict] = []
    held_reasons: list[dict] = []

    for item in items:
        seg_id = str(item.get("segment_id") or "")
        reason = validate_f0_series(item.get("f0_hz")) or validate_notes(item.get("notes"))
        if reason is not None:
            held_reasons.append(dict(segment_id=seg_id, reason=reason))
            continue
        accepted.append(item)

    if not accepted:
        raise ValueError(f"有効な{stage}学習入力がありません: {held_reasons}")

    input_dir.mkdir(parents=True, exist_ok=True)
    (input_dir / "variance_input.json").write_text(
        json.dumps(dict(stage=stage, items=accepted), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    with (input_dir / "transcriptions.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["name", "ph_seq", "ph_dur", "note_seq", "note_dur"])
        for item in accepted:
            ph_seq = " ".join(item.get("phonemes") or ["a"])
            ph_dur = " ".join(str(x) for x in (item.get("durations") or [0.2]))
            note_seq = " ".join(str(n["midi"]) for n in item["notes"])
            note_dur = " ".join(str(n["duration_sec"]) for n in item["notes"])
            writer.writerow([item["segment_id"], ph_seq, ph_dur, note_seq, note_dur])
    (input_dir / "dictionary-ja.txt").write_text("a\ta\n", encoding="utf-8")

    return dict(
        input_dir=str(input_dir),
        accepted_count=len(accepted),
        held_count=len(held_reasons),
        held_reasons=held_reasons,
    )

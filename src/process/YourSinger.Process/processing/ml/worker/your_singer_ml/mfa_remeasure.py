from __future__ import annotations

import json
from pathlib import Path

from .mfa_alignment import MfaForcedAligner
from .mfa_alignment_result import MfaLyricError
from .mfa_boundary_quality import select_segments_for_remeasure
from .mfa_measurement import audio_fingerprint


# {
#   責務: [remeasure_changed_segments: 歌詞修正後に状態が変わった区間のうち、保存済み測定を再利用できない区間だけをMFAで再測定する]
#   処理: [1: 作業領域と区間入力を検証する 2: 旧測定記録を読み音声hashを求める 3: select_segments_for_remeasureで再測定対象を選ぶ 4: 再測定対象だけMfaForcedAligner.measureを呼ぶ 5: 再利用する区間は旧記録の参照を残す]
#   引数: [payload: workspace_path（Voice Projectのルート）、segments（区間ごとのdict。segment_id、audio_path、duration_sec、previous_lyric_status（不明はNone）、lyric_status、phonemes（今回の歌詞由来音素列）、measurement_path（作業領域内の旧測定記録の相対パス、無ければNone））]
#   戻り値: [result: remeasured（再測定した区間IDの一覧）、kept（旧記録を再利用した区間IDの一覧）、segments（区間ごとのsegment_id、action（remeasure / keep）、reason、lyric_status、timings、measurement_path、duration_teacher_usable）]
#   エラー: [segment_idの重複・作業領域外の旧記録は再測定の前にValueErrorで拒否する。歌詞由来でないMFA失敗はそのまま呼出元へ伝える]
#   補足: [歌詞不一致は例外にせず lyric_status で返し、その境界は歌唱duration教師へ使わない。旧記録の継承はしない（再利用判定は音声hashと音素hashで行う）]
# }
def remeasure_changed_segments(payload: dict) -> dict:
    workspace = Path(payload["workspace_path"]).resolve()
    raw_segments = list(payload["segments"])
    prepared = []
    for raw in raw_segments:
        measurement = _load_measurement(workspace, raw.get("measurement_path"))
        prepared.append(
            {
                "segment_id": raw["segment_id"],
                "previous_lyric_status": raw.get("previous_lyric_status"),
                "lyric_status": raw["lyric_status"],
                "measurement": measurement,
                "audio_sha256": audio_fingerprint(Path(raw["audio_path"])),
                "phonemes": list(raw["phonemes"]),
                "_raw": raw,
                "_old_path": raw.get("measurement_path"),
            }
        )
    selection = select_segments_for_remeasure(prepared)
    remeasure_ids = set(selection["remeasure"])
    items = []
    for segment in prepared:
        segment_id = str(segment["segment_id"])
        raw = segment["_raw"]
        reason = selection["reasons"][segment_id]
        if segment_id in remeasure_ids:
            items.append(_remeasure_one(workspace, raw, segment, reason))
        else:
            items.append(_keep_one(segment, reason))
    return {
        "remeasured": [item["segment_id"] for item in items if item["action"] == "remeasure"],
        "kept": [item["segment_id"] for item in items if item["action"] == "keep"],
        "segments": items,
    }


# {
#   責務: [_load_measurement: 作業領域内の旧測定記録をJSONとして読む]
#   処理: [1: 未指定なら None を返す 2: 作業領域外ならValueErrorにする 3: 存在しなければNone、存在すればJSONの辞書を返す]
#   引数: [workspace: Voice Projectのルート, relative_path: 作業領域からの相対パスまたはNone]
#   戻り値: [record: 保存済み測定JSONの辞書、無い場合はNone]
#   エラー: [作業領域外のパスはValueErrorで拒否する]
# }
def _load_measurement(workspace: Path, relative_path: str | None) -> dict | None:
    if relative_path is None:
        return None
    path = (workspace / relative_path).resolve()
    if not path.is_relative_to(workspace):
        raise ValueError("旧測定記録がVoice Projectの外を指しています。")
    if not path.is_file():
        return None
    record = json.loads(path.read_text(encoding="utf-8"))
    return record if isinstance(record, dict) else None


# {
#   責務: [_remeasure_one: 変わった区間1件をMFAで実測し、歌詞不一致は状態として記録する]
#   処理: [1: MfaForcedAligner.measureを呼ぶ 2: 歌詞不一致はlyric_statusへ入れ時刻と記録を空にする 3: 成功は時刻と記録参照を返す]
#   引数: [workspace: Voice Projectのルート, raw: 入力区間dict, segment: 検証済みの区間dict, reason: 再測定と判定した理由]
#   戻り値: [item: 区間の結果dict]
#   エラー: [歌詞由来でないMFA失敗は呼出元へ伝える]
# }
def _remeasure_one(workspace: Path, raw: dict, segment: dict, reason: str) -> dict:
    try:
        measurement = MfaForcedAligner().measure(
            Path(raw["audio_path"]),
            segment["phonemes"],
            float(raw["duration_sec"]),
            workspace,
        )
    except MfaLyricError as error:
        return {
            "segment_id": segment["segment_id"],
            "action": "remeasure",
            "reason": reason,
            "lyric_status": error.lyric_status,
            "timings": [],
            "measurement_path": None,
            "duration_teacher_usable": False,
        }
    reference = measurement.reference(workspace)
    return {
        "segment_id": segment["segment_id"],
        "action": "remeasure",
        "reason": reason,
        "lyric_status": "matched",
        "timings": measurement.timings,
        "measurement_path": reference["path"],
        "duration_teacher_usable": True,
    }


# {
#   責務: [_keep_one: 再利用できる区間の旧測定記録を、今回の結果として参照する]
#   処理: [1: 旧記録の音素時刻を読む 2: 旧記録の参照パスを残す 3: 歌詞状態が一致する時だけ教師利用可とする]
#   引数: [segment: 検証済みの区間dict, reason: 再利用と判定した理由（reusableまたはlyric_status_unchanged）]
#   戻り値: [item: 区間の結果dict]
#   エラー: [なし]
# }
def _keep_one(segment: dict, reason: str) -> dict:
    record = segment["measurement"] or {}
    timings = record.get("phonemes", []) if isinstance(record, dict) else []
    return {
        "segment_id": segment["segment_id"],
        "action": "keep",
        "reason": reason,
        "lyric_status": segment["lyric_status"],
        "timings": timings if isinstance(timings, list) else [],
        "measurement_path": segment["_old_path"],
        "duration_teacher_usable": segment["lyric_status"] == "matched",
    }

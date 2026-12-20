from __future__ import annotations

import hashlib
import json
import math

from .mfa_alignment_result import MfaPronunciation

MEASUREMENT_SCHEMA_VERSION = 1


# {
#   責務: [phoneme_sequence_sha256: 歌詞由来の音素列を順序つきで指紋化し、測定記録と結び付ける]
#   処理: [1: 音素列を順序を保ったJSONへ直列化する 2: SHA-256を返す]
#   引数: [phonemes: 内部音素列]
#   戻り値: [sha256: 音素列の64桁16進hash]
#   エラー: [JSONへ直列化できない値はTypeErrorで伝える]
#   補足: [同じ音素の集合でも並びが違えば別hashになる]
# }
def phoneme_sequence_sha256(phonemes: list[str]) -> str:
    encoded = json.dumps(list(phonemes), ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


# {
#   責務: [build_verification_checks: MFA結果を形式・順序・範囲・重なり・音声一致の別statusへ分けて評価する]
#   処理: [1: 音素並びを期待値と照合する 2: 時刻の順序・範囲・重なりをそれぞれ判定する 3: 音声との一致は未計測のまま残す]
#   引数: [document: MFA JSON, phonemes: 期待する内部音素列, duration_sec: 音声長]
#   戻り値: [checks: 各検査のstatusと、音声で正しさを確認したかを示すフラグ]
#   エラー: [形式が壊れた入力は例外にせず該当checkをinvalidとして返す]
#   補足: [形式的な一致は歌詞や境界の正しさの証明ではないため、verified_against_audioは常にFalseとする]
# }
def build_verification_checks(document: dict, phonemes: list[str], duration_sec: float) -> dict:
    entries = _phone_entries(document)
    if entries is None:
        return {
            "phoneme_sequence": "invalid",
            "monotonic": "invalid",
            "time_range": "invalid",
            "overlap": "invalid",
            "audio_agreement": "unmeasured",
            "verified_against_audio": False,
        }
    voiced = [label for _, _, label in entries if label not in ("", "sil")]
    # 無音とラベル無しを除いた音素並びを、MFA表記へ変換した期待発音列と比較する。
    try:
        expected = MfaPronunciation.encode(phonemes)
    except ValueError:
        expected = None
    phoneme_status = "matched" if expected is not None and voiced == expected else "mismatch"

    monotonic = "ok"
    overlap = "ok"
    time_range = "ok"
    previous_start = None
    previous_end = 0.0
    for start, end, _ in entries:
        if end <= start or (previous_start is not None and start < previous_start):
            monotonic = "violated"
        if start < previous_end - 1e-6:
            overlap = "violated"
        if not math.isfinite(duration_sec) or end > duration_sec + 1e-6 or start < -1e-6:
            time_range = "violated"
        previous_start = start
        previous_end = max(previous_end, end)

    return {
        "phoneme_sequence": phoneme_status,
        "monotonic": monotonic,
        "time_range": time_range,
        "overlap": overlap,
        # 音声との一致（境界の正確さ）は手動正解との比較でのみ測れるため、既定では未計測とする。
        "audio_agreement": "unmeasured",
        "verified_against_audio": False,
    }


# {
#   責務: [_phone_entries: MFA JSONから音素区間の形式を確認して取り出す]
#   引数: [document: MFA JSON]
#   戻り値: [entries: 各区間の(start, end, label)、形式が不正ならNone]
# }
def _phone_entries(document: dict) -> list[tuple[float, float, str]] | None:
    if not isinstance(document, dict):
        return None
    entries = document.get("tiers", {}).get("phones", {}).get("entries")
    if not isinstance(entries, list):
        return None
    result = []
    for entry in entries:
        if not isinstance(entry, list) or len(entry) != 3:
            return None
        start, end, label = entry
        if (
            type(start) not in (int, float)
            or type(end) not in (int, float)
            or not math.isfinite(start)
            or not math.isfinite(end)
            or not isinstance(label, str)
        ):
            return None
        result.append((float(start), float(end), label))
    return result


# {
#   責務: [evaluate_boundary_error: 手動正解の境界と比べ、境界誤差を測れる時だけ数値を返す]
#   処理: [1: 手動正解が無ければ未計測を返す 2: 音素列が一致しなければ不一致を返す 3: 開始・終了の絶対誤差の平均と最大を返す]
#   引数: [timings: 実測音素区間, reference: 手動正解の音素区間、無ければNone]
#   戻り値: [result: status(unmeasured/mismatch/measured)と、measuredの時だけ誤差・件数]
#   エラー: [なし(測れない状態は例外にせずstatusで表す)]
#   補足: [誤差が無い時に0を返すと正確さの証明になるため、未計測と測定済0を分ける]
# }
def evaluate_boundary_error(timings: list[dict], reference: list[dict] | None) -> dict:
    if not reference:
        return {"status": "unmeasured", "count": 0}
    if [timing.get("phoneme") for timing in timings] != [item.get("phoneme") for item in reference]:
        return {"status": "mismatch", "count": 0}
    errors = []
    for timing, item in zip(timings, reference, strict=True):
        errors.append(abs(timing["start_sec"] - item["start_sec"]))
        errors.append(abs(timing["end_sec"] - item["end_sec"]))
    return {
        "status": "measured",
        "count": len(reference),
        "mean_abs_error_sec": sum(errors) / len(errors),
        "max_abs_error_sec": max(errors),
    }


# {
#   責務: [measurement_reuse_status: 保存済み測定が今回の音声と歌詞に対して再利用できるか判定する]
#   処理: [1: 記録の版を確認する 2: 音素hashが無い旧記録を未検証として扱う 3: 音声hashと音素hashの一致を確認する]
#   引数: [record: 保存済み測定JSON, audio_sha256: 今回の音声hash, phonemes: 今回の歌詞由来音素列]
#   戻り値: [status: reusable / schema_mismatch / legacy_unverified / stale_audio / stale_phonemes]
#   エラー: [なし(再利用不可の理由をstatusで返す)]
#   補足: [歌詞修正後は旧hashを継承せず、必要範囲を再測定するための判定に使う]
# }
def measurement_reuse_status(record: dict, audio_sha256: str, phonemes: list[str]) -> str:
    if not isinstance(record, dict) or record.get("schema_version") != MEASUREMENT_SCHEMA_VERSION:
        return "schema_mismatch"
    if "phoneme_sha256" not in record:
        return "legacy_unverified"
    if record.get("audio_sha256") != audio_sha256:
        return "stale_audio"
    if record.get("phoneme_sha256") != phoneme_sequence_sha256(phonemes):
        return "stale_phonemes"
    return "reusable"


# {
#   責務: [evaluate_lyric_alignment: MFA結果の音素列が歌詞由来の期待音素列と一致するかを判定し、不一致を未校正として記録する]
#   処理: [1: 形式が壊れていればinvalid_format 2: 日本語MFAへ対応できない音素があればunsupported_phoneme 3: 有声音素列が一致しなければlyric_mismatch 4: 一致すればmatched 5: 信頼度は常に未校正のNoneとする]
#   引数: [document: MFA JSON, phonemes: 歌詞由来の内部音素列, duration_sec: 音声長]
#   戻り値: [record: lyric_status、confidence(None)、confidence_status(uncalibrated)、phoneme_sha256、duration_teacher_usable(matchedかつ時刻検査が全てokの時だけTrue)]
#   エラー: [なし(失敗はすべてlyric_statusで返し、例外にしない)]
#   補足: [歌詞不一致のMFA境界は歌唱duration教師へ投入しない。MFAの0は実測0ではないためNoneで返す]
# }
def evaluate_lyric_alignment(document: dict, phonemes: list[str], duration_sec: float) -> dict:
    checks = build_verification_checks(document, phonemes, duration_sec)
    try:
        MfaPronunciation.encode(phonemes)
        supported = True
    except ValueError:
        supported = False
    if checks["phoneme_sequence"] == "invalid":
        lyric_status = "invalid_format"
    elif not supported:
        lyric_status = "unsupported_phoneme"
    elif checks["phoneme_sequence"] == "mismatch":
        lyric_status = "lyric_mismatch"
    else:
        lyric_status = "matched"
    timing_ok = all(checks[name] == "ok" for name in ("monotonic", "time_range", "overlap"))
    return {
        "lyric_status": lyric_status,
        "confidence": None,
        "confidence_status": "uncalibrated",
        "phoneme_sha256": phoneme_sequence_sha256(list(phonemes)),
        "duration_teacher_usable": lyric_status == "matched" and timing_ok,
    }


# {
#   責務: [evaluate_boundary_candidates: 候補の音素境界を構造検査し、既存の手動正解測定があれば誤差を比べる]
#   処理: [1: 各候補の音素並び・開始終了・単調性・範囲・重なりを検査する 2: 検査に通った候補だけ手動正解との誤差を求める 3: 参照が無い候補は誤差を未計測とする]
#   引数: [candidates: 候補名から音素区間リスト(phoneme, start_sec, end_secを持つ)への対応, phonemes: 歌詞由来の内部音素列, duration_sec: 音声長, reference: 既存の手動正解区間リスト、無ければNone]
#   戻り値: [results: 候補名ごとのstatus(valid/invalid)、reasons(違反の一覧)、error(誤差の結果、無効候補はNone)]
#   エラー: [なし(不正な候補は例外にせずinvalidとして返す)]
#   補足: [音声との一致はこの関数では測らないためverified_against_audioは常にFalseとする。構造検査に通ることは正しさの証明にしない]
# }
def evaluate_boundary_candidates(
    candidates: dict[str, list[dict]],
    phonemes: list[str],
    duration_sec: float,
    reference: list[dict] | None,
) -> dict:
    results = {}
    for name, timings in candidates.items():
        reasons = _candidate_violations(timings, phonemes, duration_sec)
        valid = not reasons
        error = None
        if valid:
            error = evaluate_boundary_error(timings, reference)
        results[name] = {
            "status": "valid" if valid else "invalid",
            "reasons": reasons,
            "error": error,
            "verified_against_audio": False,
        }
    return results


# {
#   責務: [_candidate_violations: 候補音素境界の違反を種類ごとに一覧する]
#   引数: [timings: 候補の音素区間リスト, phonemes: 歌詞由来の内部音素列, duration_sec: 音声長]
#   戻り値: [reasons: 違反名の一覧、違反が無ければ空リスト]
# }
def _candidate_violations(
    timings: list[dict], phonemes: list[str], duration_sec: float
) -> list[str]:
    try:
        spans = [
            (str(item["phoneme"]), float(item["start_sec"]), float(item["end_sec"]))
            for item in timings
        ]
    except (KeyError, TypeError, ValueError):
        return ["invalid_format"]
    if not math.isfinite(duration_sec) or duration_sec <= 0:
        return ["invalid_duration"]
    if any(not math.isfinite(start) or not math.isfinite(end) for _, start, end in spans):
        return ["invalid_format"]
    reasons = []
    if [phone for phone, _, _ in spans] != list(phonemes):
        reasons.append("phoneme_sequence")
    if any(end <= start for _, start, end in spans) or any(
        spans[index][1] < spans[index - 1][1] for index in range(1, len(spans))
    ):
        reasons.append("monotonic")
    if any(start < -1e-6 or end > duration_sec + 1e-6 for _, start, end in spans):
        reasons.append("time_range")
    if any(spans[index][1] < spans[index - 1][2] - 1e-6 for index in range(1, len(spans))):
        reasons.append("overlap")
    return reasons


# {
#   責務: [select_segments_for_remeasure: 歌詞状態が変わった区間のうち、保存済み測定を再利用できない区間だけを再測定対象に選ぶ]
#   処理: [1: segment_idの重複を拒否する 2: 前回と今回のlyric_statusが同じ区間は再利用する 3: 変わった区間はmeasurement_reuse_statusで再利用可否を判定する 4: 再利用できない区間だけを再測定対象にする]
#   引数: [segments: 区間ごとのdict（segment_id、previous_lyric_status（不明な旧記録はNone）、lyric_status、measurement（保存済み測定recordまたはNone）、audio_sha256、phonemes（今回の歌詞由来音素列））]
#   戻り値: [selection: remeasure（再測定する区間IDの一覧）、keep（再利用する区間IDの一覧）、reasons（区間IDごとの理由。再利用可能はreusable、それ以外はmeasurement_reuse_statusの値、歌詞状態が同じならlyric_status_unchanged）]
#   エラー: [segment_idが重複する場合はValueErrorで伝える]
#   補足: [前回の状態が不明な区間は変わったものとして扱う。歌詞状態が変わらない区間は測定が古くても再測定しない（D-36）]
# }
def select_segments_for_remeasure(segments: list[dict]) -> dict:
    remeasure: list[str] = []
    keep: list[str] = []
    reasons: dict[str, str] = {}
    seen: set[str] = set()
    for segment in segments:
        segment_id = str(segment["segment_id"])
        if segment_id in seen:
            raise ValueError(f"segment_idが重複しています: {segment_id}")
        seen.add(segment_id)
        previous = segment.get("previous_lyric_status")
        if previous is not None and previous == segment["lyric_status"]:
            keep.append(segment_id)
            reasons[segment_id] = "lyric_status_unchanged"
            continue
        record = segment.get("measurement")
        status = measurement_reuse_status(
            record if isinstance(record, dict) else {},
            segment["audio_sha256"],
            list(segment["phonemes"]),
        )
        if status == "reusable":
            keep.append(segment_id)
        else:
            remeasure.append(segment_id)
        reasons[segment_id] = status
    return {"remeasure": remeasure, "keep": keep, "reasons": reasons}

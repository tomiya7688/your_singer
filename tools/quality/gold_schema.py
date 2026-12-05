"""正解付き評価データの manifest の形式を検査する。"""

from __future__ import annotations

import math

SCHEMA_VERSION = "1"
SPLITS = ("gold", "validation", "holdout")
CONTENTS = ("speech", "singing", "mixed", "unknown")
VISIBILITIES = ("public_synthetic", "private")
DERIVATIONS = ("raw", "separated", "denoised", "reencoded")
STRATA = ("clear_speech", "bgm_live", "mc_singing", "overlap", "compressed", "low_data")
# 推定結果は正解にしないため、正解の出所は人手と合成の既知値だけを認める。
TRUTH_SOURCES = ("human", "synthetic_truth")
ANNOTATIONS = ("transcript", "reading", "f0", "boundaries")
ITEM_KEYS = {
    "item_id",
    "source_id",
    "session_id",
    "phrase_group",
    "speaker_id",
    "content",
    "strata",
    "split",
    "visibility",
    "audio",
    "annotations",
}
MANIFEST_KEYS = {"schema_version", "set_id", "set_version", "policy", "items"}
AUDIO_KEYS = {"path", "sha256", "duration_seconds", "codec", "derivation", "derived_from"}


# {
#   "責務": "check_manifest: manifest 全体の形式を検査し、問題を列挙する",
#   "処理": ["版と集合の識別子を確認する", "各 item を検査する", "item_id の重複と派生元を確認する"],
#   "引数": ["manifest: 読み込んだ JSON の値"],
#   "戻り値": ["problems: 問題の説明の一覧(item_id だけを示し、書き起こしやパスは含めない)"]
# }
def check_manifest(manifest: object) -> list[str]:
    if not isinstance(manifest, dict):
        return ["manifest がオブジェクトではありません。"]
    problems = []
    if manifest.get("schema_version") != SCHEMA_VERSION:
        problems.append("schema_version が対応していない版です。")
    for key in ("set_id", "set_version"):
        if not _text(manifest.get(key)):
            problems.append(f"{key} がありません。")
    problems += [f"未知の項目 {key} があります。" for key in sorted(set(manifest) - MANIFEST_KEYS)]
    problems += _check_policy(manifest.get("policy"))
    items = manifest.get("items")
    if not isinstance(items, list) or not items:
        return problems + ["items がありません。"]
    ids: set[str] = set()
    for index, item in enumerate(items):
        if not isinstance(item, dict) or not _text(item.get("item_id")):
            problems.append(f"items[{index}] に item_id がありません。")
            continue
        if item["item_id"] in ids:
            problems.append(f"{item['item_id']}: item_id が重複しています。")
        ids.add(item["item_id"])
        problems += [f"{item['item_id']}: {text}" for text in _check_item(item)]
    for item in items:
        audio = item.get("audio") if isinstance(item, dict) else None
        parent = audio.get("derived_from") if isinstance(audio, dict) else None
        if parent is not None and (not isinstance(parent, str) or parent not in ids):
            problems.append(f"{item.get('item_id')}: derived_from の item がありません。")
    return problems


# {
#   "責務": "_check_policy: 任意の policy(層ごとの最低件数)を検査する",
#   "処理": ["省略は許可する", "最低件数は1以上の整数にする"],
#   "引数": ["policy: policy の値か None"],
#   "戻り値": ["problems: 問題の説明の一覧"]
# }
def _check_policy(policy: object) -> list[str]:
    if policy is None:
        return []
    if isinstance(policy, dict) and set(policy) == {"minimum_per_stratum"}:
        minimum = policy["minimum_per_stratum"]
        if type(minimum) is int and minimum >= 1:
            return []
    return ["policy は 1 以上の整数の minimum_per_stratum だけを持ちます。"]


# {
#   "責務": "_check_item: 1件の item の項目と値を検査する",
#   "処理": ["未知の項目を拒否する", "識別子と区分を確認する", "音声と注釈を検査する"],
#   "引数": ["item: item の辞書"],
#   "戻り値": ["problems: 問題の説明の一覧"]
# }
def _check_item(item: dict) -> list[str]:
    problems = [f"未知の項目 {key} があります。" for key in sorted(set(item) - ITEM_KEYS)]
    for key in ("source_id", "session_id"):
        if not _text(item.get(key)):
            problems.append(f"{key} がありません。")
    for key in ("speaker_id", "phrase_group"):
        if key not in item or not (item[key] is None or _text(item[key])):
            problems.append(f"{key} は文字列か null(不明)で必ず書きます。")
    for key, allowed in (("content", CONTENTS), ("split", SPLITS), ("visibility", VISIBILITIES)):
        if item.get(key) not in allowed:
            problems.append(f"{key} が不正です。")
    strata = item.get("strata")
    if not isinstance(strata, list) or any(x not in STRATA for x in strata):
        problems.append("strata が不正です。")
    audio = item.get("audio")
    if not isinstance(audio, dict):
        return problems + ["audio がありません。"]
    problems += _check_audio(audio)
    duration = audio.get("duration_seconds")
    annotations = item.get("annotations")
    if not isinstance(annotations, dict) or set(annotations) != set(ANNOTATIONS):
        return problems + [f"annotations は {', '.join(ANNOTATIONS)} をすべて持ちます。"]
    for name in ANNOTATIONS:
        problems += [f"{name}: {x}" for x in _check_annotation(name, annotations[name], duration)]
    return problems


# {
#   "責務": "_check_audio: 音声の参照と来歴の項目を検査する",
#   "処理": ["相対パスと hash を確認する", "長さと派生の区分を確認する"],
#   "引数": ["audio: audio の辞書"],
#   "戻り値": ["problems: 問題の説明の一覧"]
# }
def _check_audio(audio: dict) -> list[str]:
    problems = [f"audio に未知の項目 {key} があります。" for key in sorted(set(audio) - AUDIO_KEYS)]
    path = audio.get("path")
    if not _text(path) or path.startswith(("/", "\\")) or ":" in path or ".." in path:
        problems.append("audio.path は manifest からの相対パスにします。")
    digest = audio.get("sha256")
    if not _text(digest) or len(digest) != 64 or set(digest) - set("0123456789abcdef"):
        problems.append("audio.sha256 が不正です。")
    if not _number(audio.get("duration_seconds")) or audio["duration_seconds"] <= 0:
        problems.append("audio.duration_seconds は正の数にします。")
    if not _text(audio.get("codec")):
        problems.append("audio.codec(元の符号化)がありません。")
    derivation = audio.get("derivation")
    if derivation not in DERIVATIONS:
        problems.append("audio.derivation が不正です。")
    elif (derivation == "raw") != (audio.get("derived_from") is None):
        problems.append("raw は派生元なし、派生音声は derived_from が必須です。")
    return problems


# {
#   "責務": "_check_annotation: 1種類の注釈の状態と値の整合を検査する",
#   "処理": ["未注釈と注釈不可は値が null であることを確認する", "正解は出所を確認する", "時刻と F0 の値を確認する"],
#   "引数": ["name: 注釈の種類", "annotation: 注釈の辞書", "duration: 音声の長さ(秒)"],
#   "戻り値": ["problems: 問題の説明の一覧"]
# }
def _check_annotation(name: str, annotation: object, duration: object) -> list[str]:
    if not isinstance(annotation, dict) or set(annotation) != {"status", "source", "value"}:
        return ["status・source・value を持ちます。"]
    status, source, value = annotation["status"], annotation["source"], annotation["value"]
    if status in ("unknown", "not_annotatable"):
        return (
            []
            if value is None and source is None
            else ["正解が無い注釈は value と source を null にします。"]
        )
    if status != "annotated":
        return ["status が不正です。"]
    if source not in TRUTH_SOURCES:
        return ["推定結果は正解にできません(source は human か synthetic_truth)。"]
    if name in ("transcript", "reading"):
        return [] if _text(value) else ["value が空です。"]
    if not isinstance(value, list) or not value:
        return ["value は空でない配列にします。"]
    check = _check_f0_point if name == "f0" else _check_boundary
    limit = duration if _number(duration) else math.inf
    return [text for point in value for text in check(point, limit)][:5]


# {
#   "責務": "_check_f0_point: F0 の1点を検査し、無声や未測定を 0 Hz にしないことを確認する",
#   "処理": ["時刻の範囲を確認する", "有声は正の Hz、無声と不明は null であることを確認する"],
#   "引数": ["point: time・voiced・hz の辞書", "duration: 音声の長さ(秒)"],
#   "戻り値": ["problems: 問題の説明の一覧"]
# }
def _check_f0_point(point: object, duration: float) -> list[str]:
    if not isinstance(point, dict) or set(point) != {"time", "voiced", "hz"}:
        return ["F0 の点は time・voiced・hz を持ちます。"]
    if not _number(point["time"]) or not 0 <= point["time"] <= duration:
        return ["F0 の時刻が音声の範囲外です。"]
    if point["voiced"] is True:
        return (
            [] if _number(point["hz"]) and point["hz"] > 0 else ["有声の点は正の hz が必要です。"]
        )
    if point["voiced"] in (False, None) and point["hz"] is None:
        return []
    return ["無声・不明の点の hz は null にします(0 を書きません)。"]


# {
#   "責務": "_check_boundary: 区間境界の1件を検査する",
#   "処理": ["開始と終了が順序どおりで音声の範囲内かを確認する", "ラベルがあることを確認する"],
#   "引数": ["span: start・end・label の辞書", "duration: 音声の長さ(秒)"],
#   "戻り値": ["problems: 問題の説明の一覧"]
# }
def _check_boundary(span: object, duration: float) -> list[str]:
    if not isinstance(span, dict) or set(span) != {"start", "end", "label"}:
        return ["境界は start・end・label を持ちます。"]
    start, end = span["start"], span["end"]
    if not _number(start) or not _number(end) or not 0 <= start < end <= duration:
        return ["境界の時刻が不正か音声の範囲外です。"]
    return [] if _text(span["label"]) else ["境界の label が空です。"]


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _number(value: object) -> bool:
    return type(value) in (int, float) and math.isfinite(value)

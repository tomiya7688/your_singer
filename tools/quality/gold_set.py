"""正解付き評価データ(gold set)の形式・音声・分割を検証するコマンド。"""

from __future__ import annotations

import argparse
import json
import sys
from itertools import combinations
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import gold_audio
from gold_schema import SPLITS, STRATA, check_manifest

# 層ごとの最低件数の根拠は設計の正本に無いため、manifest の policy で指定し、無ければこの値で不足を表示する。
DEFAULT_MINIMUM_PER_STRATUM = 1


# {
#   "責務": "validate: manifest と音声を検証し、分割の漏れと層ごとの件数を報告する",
#   "処理": ["形式を検査する", "音声の hash と長さを照合する", "系統と指紋で group を作る", "group が複数の分割にまたがらないか確認する"],
#   "引数": ["manifest_path: manifest.json", "public_only: 非公開素材を含む集合を拒否する"],
#   "戻り値": ["report: status・problems・groups・strata・unchecked_pairs を持つ辞書"],
#   "エラー": ["manifest が読めない場合 OSError または ValueError"]
# }
def validate(manifest_path: Path, public_only: bool = False) -> dict:
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    problems = check_manifest(manifest)
    if problems:
        return {
            "status": "fail",
            "problems": problems,
            "groups": [],
            "strata": {},
            "unchecked_pairs": [],
        }
    items = manifest["items"]
    if public_only:
        problems += [
            f"{x['item_id']}: 非公開素材は公開の集合に入れません。"
            for x in items
            if x["visibility"] != "public_synthetic"
        ]
    prints = {}
    for item in items:
        error, frames = _check_file(manifest_path.parent, item)
        if error:
            problems.append(f"{item['item_id']}: {error}")
        else:
            prints[item["item_id"]] = frames
    duplicates, unchecked = _near_duplicates(prints)
    groups = _group(items, duplicates)
    for members in groups:
        splits = sorted({x["split"] for x in members})
        if len(splits) > 1:
            names = ", ".join(sorted(x["item_id"] for x in members))
            problems.append(f"同じ由来の素材が複数の分割({', '.join(splits)})にあります: {names}")
    split_of = {x["item_id"]: x["split"] for x in items}
    # 分割をまたぐ組が指紋で判定できないときは、漏れが無いとは言えないので合格にしない。
    unverified = any(split_of[a] != split_of[b] for a, b in unchecked)
    return {
        "status": "fail" if problems else "insufficient_evidence" if unverified else "pass",
        "problems": problems,
        "groups": [sorted(x["item_id"] for x in members) for members in groups],
        "strata": _strata(manifest, items),
        "unchecked_pairs": unchecked,
        "fingerprint_version": gold_audio.FINGERPRINT_VERSION,
    }


# {
#   "責務": "_check_file: 1件の音声を hash と長さで照合し、指紋を作る",
#   "処理": ["manifest のフォルダ内に限る", "hash を照合する", "WAV の長さと記載の長さを照合する"],
#   "引数": ["root: manifest のフォルダ", "item: 形式検査済みの item"],
#   "戻り値": ["error: 問題の説明か None", "frames: 指紋か None"]
# }
def _check_file(root: Path, item: dict) -> tuple[str | None, list | None]:
    audio = item["audio"]
    path = (root / audio["path"]).resolve()
    if not path.is_relative_to(root.resolve()) or not path.is_file():
        return "音声ファイルがありません。", None
    if gold_audio.sha256_of(path) != audio["sha256"]:
        return "音声の hash が manifest と一致しません。", None
    try:
        frames, seconds = gold_audio.fingerprint_wav(path)
    except ValueError as error:
        return str(error), None
    if abs(seconds - audio["duration_seconds"]) > 0.01:
        return "音声の長さが manifest と一致しません。", None
    return None, frames


# {
#   "責務": "_near_duplicates: 全組の指紋を比べ、近似重複と判定できない組を分ける",
#   "処理": ["しきい値以上を重複にする", "判定できない組は合格扱いにせず列挙する"],
#   "引数": ["prints: item_id から指紋への辞書"],
#   "戻り値": ["duplicates: 重複の組", "unchecked: 判定できなかった組"]
# }
def _near_duplicates(prints: dict) -> tuple[list, list]:
    duplicates, unchecked = [], []
    for first, second in combinations(sorted(prints), 2):
        score = gold_audio.similarity(prints[first], prints[second])
        if score is None:
            unchecked.append([first, second])
        elif score >= gold_audio.SIMILARITY_THRESHOLD:
            duplicates.append((first, second))
    return duplicates, unchecked


# {
#   "責務": "_group: 素材源・収録・曲のフレーズ・派生元・近似重複でつながる item をまとめる",
#   "処理": ["union-find で共通の鍵を持つ item を結ぶ"],
#   "引数": ["items: item の一覧", "duplicates: 指紋が一致した item_id の組"],
#   "戻り値": ["groups: item の一覧の一覧"]
# }
def _group(items: list[dict], duplicates: list) -> list[list[dict]]:
    parent = {x["item_id"]: x["item_id"] for x in items}

    # {
    #   "責務": "find: item が属する group の代表を返す",
    #   "処理": ["親をたどり、途中の経路を短くする"],
    #   "引数": ["key: item_id"],
    #   "戻り値": ["root: 代表の item_id"]
    # }
    def find(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    owners: dict[tuple, str] = {}
    for item in items:
        keys = [("source", item["source_id"]), ("session", item["session_id"])]
        keys.append(("sha", item["audio"]["sha256"]))
        if item["phrase_group"] is not None:
            keys.append(("phrase", item["phrase_group"]))
        for key in keys:
            parent[find(item["item_id"])] = find(owners.setdefault(key, item["item_id"]))
        if item["audio"]["derived_from"] is not None:
            parent[find(item["item_id"])] = find(item["audio"]["derived_from"])
    for first, second in duplicates:
        parent[find(first)] = find(second)
    groups: dict[str, list[dict]] = {}
    for item in items:
        groups.setdefault(find(item["item_id"]), []).append(item)
    return list(groups.values())


# {
#   "責務": "_strata: 層と分割ごとの件数を数え、不足を insufficient_evidence と示す",
#   "処理": ["policy の最低件数を読む", "層ごとに件数と状態を作る"],
#   "引数": ["manifest: manifest", "items: item の一覧"],
#   "戻り値": ["strata: 層名から件数と状態への辞書"]
# }
def _strata(manifest: dict, items: list[dict]) -> dict:
    policy = manifest.get("policy") or {}
    minimum = policy.get("minimum_per_stratum", DEFAULT_MINIMUM_PER_STRATUM)
    result = {}
    for name in STRATA:
        counts = {s: sum(name in x["strata"] and x["split"] == s for x in items) for s in SPLITS}
        enough = sum(counts.values()) >= minimum
        result[name] = {**counts, "status": "counted" if enough else "insufficient_evidence"}
    return result


# {
#   "責務": "main: 引数の manifest を検証し、報告を JSON で出力する",
#   "処理": ["検証する", "状態に応じた終了コードを返す"],
#   "引数": ["argv: コマンドライン引数"],
#   "戻り値": ["code: 0 は合格、1 は問題あり、2 は読込失敗、3 は重複判定の根拠不足"]
# }
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("manifest", type=Path)
    parser.add_argument("--public-only", action="store_true")
    arguments = parser.parse_args(argv)
    try:
        report = validate(arguments.manifest, arguments.public_only)
    except (OSError, ValueError):
        # 非公開素材の内容を出さないため、例外の詳細は表示しない。
        print("manifest を読めません。", file=sys.stderr)
        return 2
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return {"pass": 0, "fail": 1, "insufficient_evidence": 3}[report["status"]]


if __name__ == "__main__":
    sys.exit(main())

from __future__ import annotations

import math

# 採用条件の版。閾値や重みを変えたら値を上げ、保存済みの判定と区別できるようにする。
# 閾値・重みは Baseline 測定と Q00 gold set による校正前の暫定値である。
SELECTION_RULE_VERSION = "q04-provisional-1"

# 声が残っていないとみなす下限。これ未満の候補は invalid:speech_loss として採用しない。
SPEECH_LOSS_FLOOR = 0.5
# 上位2候補の総合点がこの差より小さいと、確定せず比較待ちにする。
SCORE_MARGIN = 0.05
# 主指標で別候補がこの差以上勝つ場合は、総合点の勝者を確定させず比較待ちにする。
PRIMARY_GAP = 0.15

# 閾値の既定値。呼び出し側が thresholds で一部だけ上書きできる。キー名は設定ファイルの名前として固定する。
DEFAULT_THRESHOLDS = {
    "speech_loss_floor": SPEECH_LOSS_FLOOR,
    "score_margin": SCORE_MARGIN,
    "primary_gap": PRIMARY_GAP,
}

# 用途ごとに必要な指標と重み。伴奏残存と声の歪みは別の指標として扱い、
# RMS比(music_leak)は伴奏残存の代わりに使わない。
TASK_RULES = {
    "asr": {
        "primary": "speech_preservation",
        "weights": {"speech_preservation": 0.5, "music_residual": 0.3, "artifact": 0.2},
    },
    "speaker": {
        "primary": "speaker_preservation",
        "weights": {"speaker_preservation": 0.6, "speech_preservation": 0.2, "music_residual": 0.2},
    },
    "f0": {
        "primary": "speech_preservation",
        "weights": {"speech_preservation": 0.5, "artifact": 0.5},
    },
    "acoustic_training": {
        "primary": "speech_preservation",
        "weights": {
            "speech_preservation": 0.2,
            "speaker_preservation": 0.2,
            "music_residual": 0.3,
            "artifact": 0.3,
        },
    },
}

# 値が小さいほど良い指標。内部では 1 - 値 に変換してから加重する。
LOWER_IS_BETTER = frozenset({"music_residual", "artifact"})
# 校正前は採用根拠にしない指標。校正済みの集合に含まれるまで unknown として扱う。
CALIBRATION_REQUIRED = frozenset({"music_residual", "artifact", "speaker_preservation"})


# {
#   責務: [
#     select_for_task: 1つの用途について候補を比べ、採用・比較待ち・不明のいずれかと理由を決める
#   ]
#   処理: [
#     1: 用途の規則を取得し、未定義の用途は例外にする
#     2: 指標の score_kind またはモデル版が候補間で混在すれば全候補を invalid:score_kind_mismatch / invalid:model_revision_mismatch とし比較しない。それ以外は候補ごとに無効・未実行・測定欠損・未校正・声の消失を確認し、除外理由を残す
#     3: 残った候補を総合点で並べ、候補の保存順に依存しないよう同点はIDで決める
#     4: 比較不能なら unknown、僅差や主指標の不一致なら needs_comparison、それ以外は supported とする
#     5: 代替候補ID・点数・除外理由と、元音に戻す候補ID(fallback_candidate_id)を結果へ残す
#     6: 候補ごとに採用・要確認・代替・除外のいずれかと理由コードを付ける
#   ]
#   引数: [
#     task: 用途名(asr, speaker, f0, acoustic_training),
#     candidates: 候補の一覧。各要素は candidate_id, status(valid/invalid/not_run), invalid_reason(任意), metrics(指標名から0から1の値またはNone), score_kinds・model_revisions(任意), is_original(任意: 元音ならTrue)を持つ,
#     calibrated: 校正済みとして扱う指標名の集合,
#     thresholds: 閾値の上書き(任意)。キーは DEFAULT_THRESHOLDS と同じ
#   ]
#   戻り値: [
#     result: task, decision, candidate_id, second_best_candidate_id, alternative_candidate_ids, fallback_candidate_id, reasons, scores, excluded, candidate_verdicts, thresholds, rule_version
#   ]
#   エラー: [未定義の用途を指定した場合はValueErrorを送出する。未知の閾値キーや範囲外の閾値はValueErrorを送出する]
#   補足: [
#     測定欠損を0として扱わない。未実行の候補がある場合は確定させず理由を残す。candidate_verdicts の verdict は adopt・review・alternative・exclude のいずれか。
#     元に戻す規則: 元音が比較可能(有効かつ採点できた)なら fallback_candidate_id に元音IDを入れる。decision が supported でない時は呼出元がこの候補を使う。元音が比較できなければ None
#   ]
# }
def select_for_task(
    task: str,
    candidates: list[dict],
    calibrated: frozenset[str] = frozenset(),
    thresholds: dict | None = None,
) -> dict:
    rule = TASK_RULES.get(task)
    if rule is None:
        raise ValueError(f"未定義の用途です: {task}")
    limits = _resolve_thresholds(thresholds)

    scores: dict[str, float] = {}
    primary_values: dict[str, float] = {}
    excluded: dict[str, str] = {}
    # 同じ指標の score_kind・モデル版が候補間で違えば、値を比べず全候補を比較不能にする。
    mismatch_label, mismatch = _find_mismatch(candidates, rule)
    for item in candidates:
        candidate_id = item["candidate_id"]
        if mismatch is not None and item.get("status", "valid") == "valid":
            excluded[candidate_id] = f"invalid:{mismatch_label}:{mismatch}"
            continue
        outcome = _score_candidate(item, rule, calibrated, limits)
        if outcome["excluded"] is not None:
            excluded[candidate_id] = outcome["excluded"]
            continue
        scores[candidate_id] = outcome["score"]
        primary_values[candidate_id] = outcome["primary"]

    # 総合点の降順、同点はIDの昇順。入力の並び順に結果が依存しないようにする。
    ranked = sorted(scores, key=lambda cid: (-scores[cid], cid))
    reasons: list[str] = []
    soft_reasons = sorted(
        {reason for reason in excluded.values() if not reason.startswith("invalid:")}
    )

    # 測定できなかった候補や未実行の候補が残る場合は、それを比べ終えるまで確定させない。
    if soft_reasons:
        reasons.append("unmeasured_candidates_remain")
    if "budget_limited" in soft_reasons:
        reasons.append("budget_limited")
    if mismatch is not None:
        reasons.append(mismatch_label)

    if not ranked:
        decision = "unknown"
        candidate_id = None
        second_best = None
        alternatives: list[str] = []
        reasons.insert(0, "no_comparable_candidate")
    else:
        candidate_id = ranked[0]
        alternatives = ranked[1:]
        second_best = alternatives[0] if alternatives else None
        # 上位2候補の差が小さい場合は、どちらを採るかを確定しない。
        if (
            second_best is not None
            and scores[candidate_id] - scores[second_best] < limits["score_margin"]
        ):
            reasons.append("score_margin_small")
        # 総合点の勝者より主指標で大きく勝る候補がある場合は、用途の目的と食い違うため比較待ちにする。
        best_primary = max(ranked, key=lambda cid: (primary_values[cid], -scores[cid], cid))
        if (
            best_primary != candidate_id
            and primary_values[best_primary] - primary_values[candidate_id] >= limits["primary_gap"]
        ):
            reasons.append("primary_metric_disagreement")
        decision = "needs_comparison" if reasons else "supported"

    # 元音は常に残す。比較できた元音だけを戻し先にし、比較できない元音は戻し先にしない。
    original_id = next(
        (item["candidate_id"] for item in candidates if item.get("is_original")), None
    )
    fallback = original_id if original_id in scores else None

    verdicts = _build_verdicts(decision, candidate_id, ranked, excluded, reasons, candidates)
    return {
        "task": task,
        "decision": decision,
        "candidate_id": candidate_id,
        "second_best_candidate_id": second_best,
        "alternative_candidate_ids": alternatives,
        "fallback_candidate_id": fallback,
        "reasons": reasons,
        "scores": {cid: round(scores[cid], 4) for cid in sorted(scores)},
        "excluded": dict(sorted(excluded.items())),
        "candidate_verdicts": verdicts,
        "thresholds": dict(limits),
        "rule_version": SELECTION_RULE_VERSION,
    }


# {
#   責務: [
#     _resolve_thresholds: 既定値に呼び出し側の上書きを合わせ、値の範囲を検証する
#   ]
#   処理: [
#     1: 既定値の写しを作る 2: 未知のキーを拒否する 3: 有限な非負の実数だけを受け入れる
#   ]
#   引数: [thresholds: 上書きする閾値(None可)]
#   戻り値: [limits: 用途判定に使う閾値の完全な辞書]
#   エラー: [未知のキー、非数、負の値、無限大・NaNの場合はValueErrorを送出する]
# }
def _resolve_thresholds(thresholds: dict | None) -> dict:
    limits = dict(DEFAULT_THRESHOLDS)
    for name, value in (thresholds or {}).items():
        if name not in DEFAULT_THRESHOLDS:
            raise ValueError(f"未知の閾値です: {name}")
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"閾値は数値で指定してください: {name}")
        if not math.isfinite(value) or value < 0:
            raise ValueError(f"閾値は0以上の有限な値で指定してください: {name}")
        limits[name] = float(value)
    return limits


# {
#   責務: [
#     _build_verdicts: 用途判定の結果から、候補ごとの採用・要確認・代替・除外と理由コードを作る
#   ]
#   処理: [
#     1: 除外された候補は exclude と除外理由を付ける
#     2: 判定が supported なら勝者を adopt、残りの有効候補を alternative にする
#     3: 判定が needs_comparison なら有効候補を review にし、判定理由を付ける
#     4: 判定が unknown なら有効候補が無いため除外理由だけを残す
#   ]
#   引数: [
#     decision: 用途の判定, candidate_id: 勝者ID(無ければNone), ranked: 有効候補のID(総合点順),
#     excluded: 除外理由の辞書, reasons: 判定理由の一覧, candidates: 入力候補の一覧
#   ]
#   戻り値: [verdicts: 候補IDから verdict・reason_codes(理由コードの一覧)を持つ辞書(ID順)]
#   補足: [測定欠損や未実行の候補は採用・要確認にせず、除外理由をそのまま reason_codes に残す]
# }
def _build_verdicts(
    decision: str,
    candidate_id: str | None,
    ranked: list[str],
    excluded: dict[str, str],
    reasons: list[str],
    candidates: list[dict],
) -> dict[str, dict]:
    verdicts: dict[str, dict] = {}
    for item in candidates:
        cid = item["candidate_id"]
        if cid in excluded:
            verdicts[cid] = {"verdict": "exclude", "reason_codes": [excluded[cid]]}
        elif cid not in ranked:
            verdicts[cid] = {"verdict": "exclude", "reason_codes": ["no_comparable_candidate"]}
        elif decision == "supported" and cid == candidate_id:
            verdicts[cid] = {"verdict": "adopt", "reason_codes": ["highest_score"]}
        elif decision == "supported":
            verdicts[cid] = {"verdict": "alternative", "reason_codes": ["lower_score"]}
        else:
            # 比較待ちでは勝者も確定しないため、有効候補はすべて要確認にする。
            verdicts[cid] = {
                "verdict": "review",
                "reason_codes": list(reasons) or ["needs_comparison"],
            }
    return dict(sorted(verdicts.items()))


# {
#   責務: [
#     select_for_source: 1つの元素材について、指定した用途ごとに候補を選ぶ。用途ごとに採用候補が異なってよい
#   ]
#   処理: [
#     1: 用途ごとに select_for_task を呼ぶ 2: 元素材ID・規則版・用途別の判定をまとめる
#   ]
#   引数: [
#     source_id: 元素材ID,
#     candidates: 候補の一覧,
#     calibrated: 校正済みの指標名の集合,
#     tasks: 判定する用途名の列,
#     thresholds: 閾値の上書き(任意)
#   ]
#   戻り値: [
#     result: source_id, rule_version, task_decisions(用途名から判定結果)
#   ]
#   エラー: [未定義の用途を含む場合はValueErrorを送出する]
# }
def select_for_source(
    source_id: str,
    candidates: list[dict],
    calibrated: frozenset[str] = frozenset(),
    tasks: tuple[str, ...] = tuple(TASK_RULES),
    thresholds: dict | None = None,
) -> dict:
    return {
        "source_id": source_id,
        "rule_version": SELECTION_RULE_VERSION,
        "task_decisions": {
            task: select_for_task(task, candidates, calibrated, thresholds) for task in tasks
        },
    }


# {
#   責務: [
#     _score_candidate: 1候補の用途別の総合点を求める。採用できない場合は除外理由を返す
#   ]
#   処理: [
#     1: 無効・未実行の候補を先に除外する
#     2: 必要な指標を順に読み、欠損・範囲外・未校正を除外理由にする
#     3: 声の消失を下限で判定する
#     4: 方向を揃えた指標を重みで加重し、主指標の値と合わせて返す
#   ]
#   引数: [
#     item: 候補,
#     rule: 用途の規則,
#     calibrated: 校正済みの指標名の集合,
#     limits: 解決済みの閾値(省略時は既定値)
#   ]
#   戻り値: [
#     outcome: excluded(除外理由。採用可能ならNone), score(総合点), primary(主指標の値)
#   ]
#   補足: [指標の値は0から1の実数だけを受け入れる。真偽値は数値として扱わない]
# }
def _score_candidate(
    item: dict, rule: dict, calibrated: frozenset[str], limits: dict | None = None
) -> dict:
    status = item.get("status", "valid")
    if status == "invalid":
        return _excluded("invalid:" + (item.get("invalid_reason") or "unspecified"))
    if status == "not_run":
        return _excluded("budget_limited")
    if status != "valid":
        return _excluded("invalid:unknown_status")

    metrics = item.get("metrics") or {}
    goodness: dict[str, float] = {}
    for name in rule["weights"]:
        value = metrics.get(name)
        if value is None:
            return _excluded("unmeasured:" + name)
        if not _is_unit_number(value):
            return _excluded("out_of_range:" + name)
        if name in CALIBRATION_REQUIRED and name not in calibrated:
            return _excluded("uncalibrated:" + name)
        goodness[name] = 1.0 - float(value) if name in LOWER_IS_BETTER else float(value)

    # 声が残っていない候補は、他の指標が良くても採用しない。
    floor = (limits or DEFAULT_THRESHOLDS)["speech_loss_floor"]
    speech = goodness.get("speech_preservation")
    if speech is not None and speech < floor:
        return _excluded("invalid:speech_loss")

    total_weight = sum(rule["weights"].values())
    score = sum(rule["weights"][name] * goodness[name] for name in rule["weights"]) / total_weight
    return {"excluded": None, "score": score, "primary": goodness[rule["primary"]]}


# {
#   責務: [
#     _find_mismatch: 用途で使う指標について、有効な候補の間で score_kind またはモデル版が異なるものを探す
#   ]
#   処理: [
#     1: score_kind の混在を先に、無ければモデル版の混在を探す
#     2: 各検査では有効な候補の値から、用途の指標ごとの種類の集合を作る
#     3: 種類が2つ以上ある指標を名前の昇順で探し、最初の1つを理由コードと合わせて返す
#   ]
#   引数: [candidates: 候補の一覧, rule: 用途の規則]
#   戻り値: [(label, metric): 理由コードと種類の混在する指標名。混在が無ければ (None, None)]
#   補足: [score_kinds・model_revisions を持たない候補は判定しない(既存の入力との互換)。異種・異版の値は比較しない]
# }
def _find_mismatch(candidates: list[dict], rule: dict) -> tuple[str | None, str | None]:
    for field, label in (
        ("score_kinds", "score_kind_mismatch"),
        ("model_revisions", "model_revision_mismatch"),
    ):
        found = _find_field_mismatch(candidates, rule, field)
        if found is not None:
            return label, found
    return None, None


# {
#   責務: [
#     _find_field_mismatch: 指定した項目(score_kinds など)について、有効な候補の間で値が異なる指標を探す
#   ]
#   処理: [
#     1: 有効な候補の項目から、用途の指標ごとの値の集合を作る
#     2: 値が2つ以上ある指標を名前の昇順で探し、最初の1つを返す
#   ]
#   引数: [candidates: 候補の一覧, rule: 用途の規則, field: 候補dictの項目名]
#   戻り値: [metric: 値の混在する指標名。混在が無ければNone]
# }
def _find_field_mismatch(candidates: list[dict], rule: dict, field: str) -> str | None:
    values: dict[str, set[str]] = {}
    for item in candidates:
        if item.get("status", "valid") != "valid":
            continue
        for name, value in (item.get(field) or {}).items():
            if name in rule["weights"] and value is not None:
                values.setdefault(name, set()).add(value)
    for name in sorted(values):
        if len(values[name]) > 1:
            return name
    return None


# {
#   責務: [
#     _excluded: 除外理由だけを持つ結果を作る
#   ]
#   引数: [reason: 除外理由]
#   戻り値: [outcome: excluded に理由を入れた結果]
# }
def _excluded(reason: str) -> dict:
    return {"excluded": reason, "score": None, "primary": None}


# {
#   責務: [
#     _is_unit_number: 値が0以上1以下の有限な実数かを判定する
#   ]
#   引数: [value: 判定する値]
#   戻り値: [ok: 条件を満たすならTrue]
#   補足: [bool は整数の一種だが指標として扱わないため除外する]
# }
def _is_unit_number(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(value) and 0.0 <= float(value) <= 1.0

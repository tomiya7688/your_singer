from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, replace

# 学習側の語彙に合わせた測定・校正の状態（D-20）。
CALIBRATION_STATUSES = ("measured", "uncalibrated", "unavailable", "legacy_unknown", "invalid")

# 旧形式の状態名から新しい語彙への対応（D-20）。
_LEGACY_STATUS_MAP = {
    "calibrated": "measured",
    "measured": "measured",
    "uncalibrated": "uncalibrated",
    "unavailable": "unavailable",
}


# {
#   責務: [map_legacy_status: 旧形式の信頼度状態を学習側の語彙へ変換する]
#   処理: [1: 対応表にあればその語彙を返す 2: 欠落は判別不能として legacy_unknown にする 3: 未知の値は invalid にする]
#   引数: [legacy: 旧記録の状態文字列、無い場合はNone]
#   戻り値: [status: CALIBRATION_STATUSES の一つ]
#   エラー: [なし(未知の値は invalid として返す)]
# }
def map_legacy_status(legacy: str | None) -> str:
    if legacy is None:
        return "legacy_unknown"
    if not isinstance(legacy, str):
        return "invalid"
    return _LEGACY_STATUS_MAP.get(legacy, "invalid")


# {
#   責務: [ConfidenceValue: 一つの信頼度を raw値・score_kind・校正状態・版と結んで保持する]
#   フィールド: [
#     raw_score: モデルの生スコア（未計測時はNone）,
#     score_kind: スコアの種類（異種比較の禁止に使う）,
#     calibration_status: CALIBRATION_STATUSES の一つ,
#     model_revision: 生成モデルまたは資源の版,
#     calibration_dataset_id: 校正に使ったデータID（校正済みの時だけ必須）,
#     calibration_domain: 校正が対象とした領域（歌唱・発話など）
#   ]
#   処理: [1: 値の有無と状態の組合せを検証する 2: 比較・表示・重み用途へ変換する]
# }
@dataclass(frozen=True)
class ConfidenceValue:
    raw_score: float | None
    score_kind: str
    calibration_status: str
    model_revision: str | None = None
    calibration_dataset_id: str | None = None
    calibration_domain: str | None = None

    # {
    #   責務: [__post_init__: 値・状態・校正データIDの組合せが矛盾しないことを確認する]
    #   処理: [1: 語彙を確認する 2: 値の無い状態と値の有る状態を照合する 3: 測定済には校正データIDを要求する]
    #   エラー: [矛盾する組合せを ValueError で拒否する]
    # }
    def __post_init__(self) -> None:
        if self.calibration_status not in CALIBRATION_STATUSES:
            raise ValueError("校正状態の語彙に無い値です。")
        if not isinstance(self.score_kind, str) or not self.score_kind:
            raise ValueError("score_kindが必要です。")
        if self.raw_score is not None:
            if not isinstance(self.raw_score, (int, float)) or not math.isfinite(self.raw_score):
                raise ValueError("raw_scoreは有限の数値である必要があります。")
            if self.calibration_status in ("unavailable", "invalid"):
                raise ValueError("算出不可・無効の状態に数値を持たせることはできません。")
        elif self.calibration_status not in ("unavailable", "legacy_unknown"):
            raise ValueError("未計測の値は unavailable または legacy_unknown として扱います。")
        if self.calibration_status == "measured" and not self.calibration_dataset_id:
            raise ValueError("測定済（校正済）の値には校正データIDが必要です。")

    # {
    #   責務: [from_record: 旧記録を判別不能な状態として読み、欠けた項目で落とさない]
    #   処理: [1: 旧い状態名を語彙へ変換する 2: score_kindが無ければ unknown とする]
    #   引数: [record: 保存済みの辞書]
    #   戻り値: [value: 旧記録を表す ConfidenceValue]
    #   エラー: [組合せが矛盾する場合は ValueError]
    # }
    @classmethod
    def from_record(cls, record: dict) -> ConfidenceValue:
        status = map_legacy_status(record.get("calibration_status", record.get("status")))
        raw = record.get("raw_score")
        if raw is None and status == "invalid":
            status = "legacy_unknown"
        if raw is not None and status == "unavailable":
            status = "legacy_unknown"
        return cls(
            raw_score=raw,
            score_kind=record.get("score_kind") or "unknown",
            calibration_status=status,
            model_revision=record.get("model_revision"),
            calibration_dataset_id=record.get("calibration_dataset_id"),
            calibration_domain=record.get("calibration_domain"),
        )


# {
#   責務: [compare_scores: 同じscore_kindの値だけを大小比較する]
#   処理: [1: score_kindが異なれば拒否する 2: 同じ種類なら比較結果を返す]
#   引数: [left: 比較元, right: 比較先]
#   戻り値: [order: 左が大きければ1、等しければ0、小さければ-1]
#   エラー: [score_kindが異なる、または未計測の値がある場合は ValueError]
# }
def compare_scores(left: ConfidenceValue, right: ConfidenceValue) -> int:
    if left.score_kind != right.score_kind:
        raise ValueError("score_kindが異なるスコアは比較できません。")
    if left.raw_score is None or right.raw_score is None:
        raise ValueError("未計測の値は比較できません。")
    return (left.raw_score > right.raw_score) - (left.raw_score < right.raw_score)


# {
#   責務: [ui_label: 画面に出す信頼度の表示を状態に応じて決め、未校正を正解率に見せない]
#   処理: [1: 未計測は未計測と表示する 2: 未校正はスコアとだけ表示し確率を名乗らない 3: 校正済のみ校正済と表示する]
#   引数: [value: 表示する信頼度]
#   戻り値: [label: 日本語の表示文]
# }
def ui_label(value: ConfidenceValue) -> str:
    if value.raw_score is None or value.calibration_status == "unavailable":
        return "未計測"
    if value.calibration_status == "measured":
        return "校正済スコア"
    if value.calibration_status == "legacy_unknown":
        return "校正状態不明のスコア"
    return "未校正スコア"


# {
#   責務: [quality_input_for_weight: 学習重みのQへ渡せる値だけを返し、未校正0を低品質として扱わない]
#   処理: [1: 測定済の値だけを返す 2: 未校正・未計測・旧形式はNoneとして呼出元の別経路に任せる]
#   引数: [value: 信頼度]
#   戻り値: [quality: 測定済の生スコア。使えない場合はNone]
#   補足: [Noneは0ではない。未計測を低品質と誤判定しないため、重みは別の根拠で決める]
# }
def quality_input_for_weight(value: ConfidenceValue) -> float | None:
    if value.calibration_status != "measured" or value.raw_score is None:
        return None
    return float(value.raw_score)


# {
#   責務: [measured_metric_names: 測定済み(校正済み)の指標名だけを集める。候補判定の calibrated 引数へ渡す]
#   処理: [1: 測定済みで生スコアを持つ指標の名前を集める 2: 未校正・未計測の指標は含めない]
#   引数: [values: 指標名から ConfidenceValue への辞書]
#   戻り値: [names: 測定済みの指標名の集合]
#   補足: [校正の有無は呼出元が領域を合わせた後の値で判定する]
# }
def measured_metric_names(values: dict[str, ConfidenceValue]) -> frozenset[str]:
    return frozenset(
        name for name, value in values.items() if quality_input_for_weight(value) is not None
    )


# {
#   責務: [to_selection_candidate: 指標ごとの信頼度を候補判定の入力(候補dict)へ変換する。score_kindとモデル版の混在を判定に渡す]
#   処理: [
#     1: 測定済みの指標だけ生スコアを入れ、それ以外は None にする(未校正0を低品質と誤判定しない)
#     2: 指標ごとの score_kind を score_kinds に、版を持つ指標だけ model_revisions に入れる
#     3: 元音候補の印 is_original を付け、candidate_id・status・metrics・score_kinds・model_revisions を持つ候補dictを返す
#   ]
#   引数: [
#     candidate_id: 候補ID,
#     values: 指標名から ConfidenceValue への辞書,
#     status: 候補の状態(valid・invalid・not_run),
#     is_original: 元音(分離や整音をしていない候補)なら True
#   ]
#   戻り値: [candidate: candidate_selection.select_for_task の候補要素]
#   補足: [未校正の値は用途判定の入力にしない。校正の有無は measured_metric_names で別に渡す。版が無い指標は版の混在を判定しない]
# }
def to_selection_candidate(
    candidate_id: str,
    values: dict[str, ConfidenceValue],
    status: str = "valid",
    is_original: bool = False,
) -> dict:
    metrics: dict[str, float | None] = {}
    score_kinds: dict[str, str] = {}
    model_revisions: dict[str, str] = {}
    for name, value in values.items():
        metrics[name] = quality_input_for_weight(value)
        score_kinds[name] = value.score_kind
        if value.model_revision is not None:
            model_revisions[name] = value.model_revision
    return {
        "candidate_id": candidate_id,
        "status": status,
        "metrics": metrics,
        "score_kinds": score_kinds,
        "model_revisions": model_revisions,
        "is_original": is_original,
    }


# {
#   責務: [apply_domain: 校正時と違う領域へ値を使う時、校正済みの名乗りを外す]
#   処理: [1: 校正領域と対象領域が同じなら変更しない 2: 違えば未校正にし校正データIDを外す]
#   引数: [value: 信頼度, domain: 今回の対象領域]
#   戻り値: [value: 領域に応じた新しい信頼度]
# }
def apply_domain(value: ConfidenceValue, domain: str) -> ConfidenceValue:
    if value.calibration_status != "measured" or value.calibration_domain == domain:
        return value
    return replace(
        value,
        calibration_status="uncalibrated",
        calibration_dataset_id=None,
    )


# {
#   責務: [job_fingerprint: 学習ジョブが使う信頼度の校正・版の組合せを指紋化する]
#   処理: [1: 生スコアを除く設定項目を並び順を固定して直列化する 2: SHA-256を返す]
#   引数: [values: ジョブが使う信頼度の一覧]
#   戻り値: [sha256: 指紋]
#   補足: [校正や版が変わると別指紋になり、古い学習結果を再利用しない]
# }
def job_fingerprint(values: list[ConfidenceValue]) -> str:
    items = sorted(
        [
            value.score_kind,
            value.model_revision or "",
            value.calibration_status,
            value.calibration_dataset_id or "",
            value.calibration_domain or "",
        ]
        for value in values
    )
    encoded = json.dumps(items, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


# {
#   責務: [brier_score: 予測確率と正解ラベルの二乗誤差平均を求める]
#   引数: [probabilities: 0〜1の予測確率, labels: 0か1の正解]
#   戻り値: [score: Brier score]
#   エラー: [件数が違う・空・範囲外の値は ValueError]
# }
def brier_score(probabilities: list[float], labels: list[int]) -> float:
    _check_pairs(probabilities, labels)
    return sum((p - y) ** 2 for p, y in zip(probabilities, labels, strict=True)) / len(labels)


# {
#   責務: [expected_calibration_error: 確率帯ごとの正解率と予測確率の差を件数で重みづけして平均する]
#   処理: [1: 入力を検証する 2: 件数が最低数に満たなければ値を返さない 3: 等間隔の帯ごとに差を集計する]
#   引数: [probabilities: 予測確率, labels: 正解, bins: 帯の数, min_samples: 値を返すのに必要な最低件数]
#   戻り値: [result: status(measured/insufficient_labels)、measuredの時だけvalueと件数]
#   エラー: [入力の件数・範囲・bins・min_samplesが不正なら ValueError]
#   補足: [少数サンプルのECEで安全と判断しないため、最低数は呼出元が決める（根拠なし・D-00）]
# }
def expected_calibration_error(
    probabilities: list[float], labels: list[int], bins: int, min_samples: int
) -> dict:
    _check_pairs(probabilities, labels)
    if bins < 1 or min_samples < 1:
        raise ValueError("binsとmin_samplesは1以上にしてください。")
    count = len(labels)
    if count < min_samples:
        return {"status": "insufficient_labels", "count": count}
    buckets: list[list[tuple[float, int]]] = [[] for _ in range(bins)]
    for probability, label in zip(probabilities, labels, strict=True):
        index = min(int(probability * bins), bins - 1)
        buckets[index].append((probability, label))
    error = 0.0
    for bucket in buckets:
        if not bucket:
            continue
        confidence = sum(p for p, _ in bucket) / len(bucket)
        accuracy = sum(y for _, y in bucket) / len(bucket)
        error += len(bucket) / count * abs(accuracy - confidence)
    return {"status": "measured", "count": count, "value": error}


# {
#   責務: [layered_calibration_gap: 歌唱・発話などの層ごとに校正誤差を分けて求める]
#   処理: [1: 層の値ごとに記録を分ける 2: 層ごとに expected_calibration_error を求める]
#   引数: [records: probability・label・層キーを持つ記録, key: 層を表す項目名, bins: 帯の数, min_samples: 最低件数]
#   戻り値: [gaps: 層の値をキーにしたECE結果]
#   エラー: [記録の項目が欠けた場合は KeyError、値が不正なら ValueError]
# }
def layered_calibration_gap(
    records: list[dict], key: str, bins: int, min_samples: int
) -> dict[str, dict]:
    layers: dict[str, tuple[list[float], list[int]]] = {}
    for record in records:
        probabilities, labels = layers.setdefault(str(record[key]), ([], []))
        probabilities.append(record["probability"])
        labels.append(record["label"])
    return {
        layer: expected_calibration_error(probabilities, labels, bins, min_samples)
        for layer, (probabilities, labels) in layers.items()
    }


# {
#   責務: [build_calibration_record: 正解ラベルがある時だけ校正指標を、校正データIDと版つきの記録にする]
#   処理: [
#     1: 正解ラベルが無ければ unmeasured と理由 no_labels を返し、指標を作らない
#     2: 測定するのに校正データIDが無ければ拒否する（出所の無い校正済を残さない）
#     3: Brier と expected_calibration_error を求め、provenance（データID・領域・版・件数）を添える
#   ]
#   引数: [
#     probabilities: 予測確率, labels: 正解（無い場合はNone）,
#     dataset_id: 校正データID, domain: 校正の領域, model_revision: 生成モデルの版,
#     bins: ECEの帯の数, min_samples: ECEを値として返す最低件数
#   ]
#   戻り値: [record: status(unmeasured/measured)と、measuredの時は brier・ece・provenance を持つ辞書]
#   エラー: [ラベルありで dataset_id が空なら ValueError。入力の不正は brier_score・ECE の ValueError]
#   補足: [未計測は0ではない。ECEが件数不足なら ece.status が insufficient_labels になり値は出さない]
# }
def build_calibration_record(
    probabilities: list[float],
    labels: list[int] | None,
    *,
    dataset_id: str | None,
    domain: str,
    model_revision: str | None,
    bins: int,
    min_samples: int,
) -> dict:
    if labels is None or not probabilities:
        return {
            "status": "unmeasured",
            "reason": "no_labels",
            "calibration_domain": domain,
            "model_revision": model_revision,
        }
    if not dataset_id:
        raise ValueError("校正指標を記録するには校正データIDが必要です。")
    return {
        "status": "measured",
        "calibration_dataset_id": dataset_id,
        "calibration_domain": domain,
        "model_revision": model_revision,
        "count": len(labels),
        "brier": brier_score(probabilities, labels),
        "ece": expected_calibration_error(probabilities, labels, bins, min_samples),
    }


# {
#   責務: [_check_pairs: 確率と正解の対応を検証する]
#   引数: [probabilities: 予測確率, labels: 正解]
#   エラー: [空、件数不一致、0〜1外の確率、0・1以外の正解で ValueError]
# }
def _check_pairs(probabilities: list[float], labels: list[int]) -> None:
    if not probabilities or len(probabilities) != len(labels):
        raise ValueError("確率と正解の件数が一致しないか空です。")
    for probability, label in zip(probabilities, labels, strict=True):
        if not isinstance(probability, (int, float)) or not 0.0 <= probability <= 1.0:
            raise ValueError("予測確率は0〜1の数値にしてください。")
        if label not in (0, 1):
            raise ValueError("正解は0か1にしてください。")

from __future__ import annotations

import hashlib
import json
import math
import statistics
from collections import Counter
from dataclasses import dataclass, field

from .confidence_contract import ConfidenceValue

# 補完・補正エンジンの版。判定規則や閾値を変えたら上げ、旧データの再作成を要求する。
ENGINE_VERSION = "completion-engine-v2"
# 区間の状態。配列の後ろほど優先される（rejected > corrected > weak_observed > estimated > observed）。
STATES = ("observed", "weak_observed", "estimated", "corrected", "rejected")
STATE_PRECEDENCE = {state: rank for rank, state in enumerate(STATES)}
# 補正・推定の適用状況。旧記録の unknown と、観測のみの not_required を区別する。
APPLICATION_STATUSES = ("unknown", "not_required", "applied", "deferred")
DOMAINS = ("talk", "singing")
GENERATED_PREFIX = "generated:"
# 使用適格性の除外。品質の低さはここに含めない（重み低減で扱う）。
HARD_EXCLUSION_REASONS = ("user_excluded", "wrong_speaker", "unreadable_audio", "no_usable_voice")
# 外れ値判定の対象。どちらも正の値で、対数尺度（log2）で比較する。
FEATURE_NAMES = ("f0_median_hz", "duration_s")

# 測定済みの信頼度だけを閾値で判定する。未校正・未計測・無効は低値として扱わない。
LOW_CONFIDENCE = 0.65
VERY_LOW_CONFIDENCE = 0.35
# 学習候補に残す際の重み係数。後段の Q/U 重みに掛ける低減係数であり、除外の代わりに使う。
WEIGHT_LOW_CONFIDENCE = 0.5
WEIGHT_VERY_LOW_CONFIDENCE = 0.25
WEIGHT_CORRECTED = 0.75
WEIGHT_GENERATED = 0.5
# 文字起こし・音素ラベルの再確認候補を採用する条件（v1-08.5 と同じ値）。
LABEL_CORRECTION_MIN_CONFIDENCE = 0.72
LABEL_CORRECTION_MIN_IMPROVEMENT = 0.12
# 音素の観測数がこれ未満なら少量の観測として補助推定する。
MIN_SUPPORT_COUNT = 3
# 話者特徴推定の参照区間の最小数と、参照の信頼度の下限。
MIN_REFERENCE_SEGMENTS = 2
REFERENCE_CONFIDENCE_MIN = 0.65
# 話者内の頑健統計（中央値・MAD）を使うための最小件数。未満なら外れ値判定しない。
MIN_ROBUST_SAMPLES = 5
# 同じ条件の音域を補間に使うための最小件数。
MIN_CONTEXT_GROUP = 2
OUTLIER_CORRECT_Z = 3.5
OUTLIER_REJECT_Z = 8.0
MAD_SCALE = 1.4826
# 1半音（log2で1/12）未満のばらつきでは外れ値と判定しない。
MIN_LOG2_SCALE = 1.0 / 12.0
MIN_NORM = 1e-6
# UI説明の文言（UI統合は別Issue）。効果を断定せず、推定・補正の有無と影響があり得ることを書く。
DESCRIPTION_ON = (
    "自動補完・補正をONにすると、欠損や不自然な観測値を補正・推定した学習データを使います。"
    "補正や推定は録音そのものではないため、結果が録音の値と異なる場合があります。"
)
DESCRIPTION_OFF = (
    "自動補完・補正をOFFにすると、観測データを優先して使い、補正や推定を含めません。"
    "データ量や音域によっては、学習結果が観測の偏りを受けやすくなる場合があります。"
)


# {
#   "責務": {"policy_snapshot": "判定に使う閾値と版を、指紋へ含めるための辞書にする"},
#   "処理": ["判定定数を名前付きで集める", "変更時に指紋が変わるよう全ての閾値を含める"],
#   "戻り値": {"policy": "閾値名と値の辞書"}
# }
def policy_snapshot() -> dict:
    return {
        "engine_version": ENGINE_VERSION,
        "low_confidence": LOW_CONFIDENCE,
        "very_low_confidence": VERY_LOW_CONFIDENCE,
        "weight_low_confidence": WEIGHT_LOW_CONFIDENCE,
        "weight_very_low_confidence": WEIGHT_VERY_LOW_CONFIDENCE,
        "weight_corrected": WEIGHT_CORRECTED,
        "weight_generated": WEIGHT_GENERATED,
        "label_correction_min_confidence": LABEL_CORRECTION_MIN_CONFIDENCE,
        "label_correction_min_improvement": LABEL_CORRECTION_MIN_IMPROVEMENT,
        "min_support_count": MIN_SUPPORT_COUNT,
        "min_reference_segments": MIN_REFERENCE_SEGMENTS,
        "reference_confidence_min": REFERENCE_CONFIDENCE_MIN,
        "min_robust_samples": MIN_ROBUST_SAMPLES,
        "min_context_group": MIN_CONTEXT_GROUP,
        "outlier_correct_z": OUTLIER_CORRECT_Z,
        "outlier_reject_z": OUTLIER_REJECT_Z,
        # 極端な外れ値は、他に使える情報が残るときだけ境界へ写して低重みで保持する。
        "extreme_outlier_policy": "downweight-when-other-information",
        "mad_scale": MAD_SCALE,
        "min_log2_scale": MIN_LOG2_SCALE,
    }


# {
#   "責務": {"Measurement": "1つの信頼度の判定に使える測定状態と値を保持する"},
#   "フィールド": {
#     "value": "測定済みの0〜1の値。測定済み以外は None",
#     "status": "measured / uncalibrated / unmeasured / invalid のいずれか"
#   },
#   "処理": ["ConfidenceValue の状態から判定用の状態へ変換する"]
# }
@dataclass(frozen=True)
class Measurement:
    value: float | None
    status: str


# {
#   "責務": {"PhonemeObservation": "区間内の1音素の観測ラベルと、そのラベルの信頼度を保持する"},
#   "フィールド": {"phoneme": "音素ラベル", "label": "ラベル信頼度の Measurement"}
# }
@dataclass(frozen=True)
class PhonemeObservation:
    phoneme: str
    label: Measurement


# {
#   "責務": {"SegmentObservation": "入力1区間を判定に使う型へ正規化した観測を保持する"},
#   "フィールド": {
#     "segment_id": "区間ID",
#     "speaker_id": "話者ID",
#     "domain": "talk または singing",
#     "source_generated": "採用済みの生成会話由来かどうか",
#     "exclusion_reason": "使用適格性の除外理由（無ければ None）",
#     "asr": "文字起こし信頼度の Measurement",
#     "alignment": "音素アラインメント信頼度の Measurement",
#     "phonemes": "区間内の音素観測の配列",
#     "features": "外れ値判定の対象値（有効な値、無声・欠損は None）",
#     "f0_state": "voiced / unvoiced / missing のいずれか",
#     "feature_errors": "不正値の記述の配列（あれば観測を捨てる）",
#     "condition": "発声条件などの文脈キー",
#     "speaker_embedding": "話者特徴ベクトル（無い・不正なら None）"
#   }
# }
@dataclass(frozen=True)
class SegmentObservation:
    segment_id: str
    speaker_id: str
    domain: str
    source_generated: bool
    exclusion_reason: str | None
    asr: Measurement
    alignment: Measurement
    phonemes: tuple[PhonemeObservation, ...]
    features: dict
    f0_state: str
    feature_errors: tuple[str, ...]
    condition: str
    speaker_embedding: tuple[float, ...] | None


# {
#   "責務": {"LabelFix": "文字起こし再確認が出した音素ラベルの補正候補を保持する"},
#   "フィールド": {
#     "segment_id": "対象区間ID",
#     "source_label": "現在の音素ラベル",
#     "target_label": "補正後の音素ラベル",
#     "verified": "2方式の再認識が完全一致したかどうか",
#     "confidence": "再認識信頼度（0〜1）",
#     "improvement": "観測信頼度からの改善量"
#   }
# }
@dataclass(frozen=True)
class LabelFix:
    segment_id: str
    source_label: str
    target_label: str
    verified: bool
    confidence: float
    improvement: float


# {
#   "責務": {"RobustStats": "話者内の特定の特徴の頑健な中心とばらつきを保持する"},
#   "フィールド": {
#     "center": "log2尺度の中央値",
#     "scale": "log2尺度のばらつき（MAD由来。下限あり）",
#     "sample_count": "統計に使った件数"
#   }
# }
@dataclass(frozen=True)
class RobustStats:
    center: float
    scale: float
    sample_count: int


# {
#   "責務": {"_Judgement": "1区間の判定中の記録・投影値・数える音素を集める作業用の構造"},
#   "フィールド": {
#     "obs": "判定元の正規化済み観測",
#     "records": "補正・推定・除外の記録の配列（状態と重み係数を持つ）",
#     "projected": "学習用投影の特徴値（補正済みならその値）",
#     "counted": "話者の音素被覆に数えてよいラベルの配列"
#   }
# }
@dataclass
class _Judgement:
    obs: SegmentObservation
    records: list = field(default_factory=list)
    projected: dict = field(default_factory=dict)
    counted: list = field(default_factory=list)


# {
#   "責務": {"_is_number": "真偽値を除く有限の数値かを判定する"},
#   "引数": {"value": "判定する値"},
#   "戻り値": {"is_number": "有限の int/float なら True"}
# }
def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


# {
#   "責務": {"_required_text": "必須の非空文字列項目を取り出す"},
#   "処理": ["キーの存在と文字列型を確認する", "空文字を拒否する"],
#   "引数": {"raw": "入力dict", "key": "項目名"},
#   "戻り値": {"text": "取り出した文字列"},
#   "エラー": {"ValueError": "欠落・非文字列・空文字"}
# }
def _required_text(raw: dict, key: str) -> str:
    value = raw.get(key)
    if not isinstance(value, str) or not value:
        raise ValueError(f"{key} が必要です。")
    return value


# {
#   "責務": {"_read_measurement": "信頼度の記録を判定用の Measurement に変換し、矛盾する記録を無効として扱う"},
#   "処理": [
#     "記録が無ければ未計測とする",
#     "ConfidenceValue で組合せを検証する。矛盾は無効とする",
#     "測定済みで0〜1の値だけを測定値として返す",
#     "未校正・無効・未計測を区別して返す"
#   ],
#   "引数": {"record": "保存済みの信頼度記録（無ければ None）"},
#   "戻り値": {"measurement": "判定用の Measurement"}
# }
def _read_measurement(record) -> Measurement:
    if record is None:
        return Measurement(None, "unmeasured")
    try:
        value = ConfidenceValue.from_record(record)
    except (TypeError, ValueError, AttributeError):
        # 組合せが矛盾する記録は値を信用せず、無効として扱う（低値にはしない）。
        return Measurement(None, "invalid")
    if value.calibration_status == "measured" and value.raw_score is not None:
        if 0.0 <= value.raw_score <= 1.0:
            return Measurement(float(value.raw_score), "measured")
        return Measurement(None, "invalid")
    if value.calibration_status == "uncalibrated":
        return Measurement(None, "uncalibrated")
    if value.calibration_status == "invalid":
        return Measurement(None, "invalid")
    return Measurement(None, "unmeasured")


# {
#   "責務": {"_normalize_phoneme": "音素観測1件を検証して PhonemeObservation にする"},
#   "引数": {"item": "phoneme と confidence を持つ入力dict"},
#   "戻り値": {"observation": "正規化した PhonemeObservation"},
#   "エラー": {"ValueError": "音素名が無い、または入力がobjectでない"}
# }
def _normalize_phoneme(item) -> PhonemeObservation:
    if not isinstance(item, dict):
        raise ValueError("音素の観測はobjectである必要があります。")
    phoneme = item.get("phoneme")
    if not isinstance(phoneme, str) or not phoneme:
        raise ValueError("音素名が必要です。")
    return PhonemeObservation(phoneme, _read_measurement(item.get("confidence")))


# {
#   "責務": {"_normalize_feature": "正の特徴値を検証し、無声と欠損と不正値を区別する"},
#   "処理": [
#     "キーが無い・null は欠損とする",
#     "数値でない・負・非有限は不正とする",
#     "f0 の 0 は無声として欠損扱いにし、不正にはしない",
#     "duration の 0 は不正とする"
#   ],
#   "引数": {"raw": "区間の入力dict", "name": "特徴名"},
#   "戻り値": {"value": "有効な値（無ければ None）", "state": "voiced/unvoiced/missing/invalid", "error": "不正の記述（無ければ None）"}
# }
def _normalize_feature(raw: dict, name: str) -> tuple[float | None, str, str | None]:
    value = raw.get(name)
    if value is None:
        return None, "missing", None
    if not _is_number(value) or value < 0:
        return None, "invalid", f"{name}:invalid"
    if value == 0:
        if name == "f0_median_hz":
            return None, "unvoiced", None
        return None, "invalid", f"{name}:invalid"
    return float(value), "voiced", None


# {
#   "責務": {"_normalize_embedding": "話者特徴ベクトルを検証し、不正な値は参照に使わない"},
#   "処理": ["無い場合は None", "リストでない・空・数値でない要素を含む場合は None にして不正を記録する"],
#   "引数": {"value": "入力の話者特徴（無い場合は None）"},
#   "戻り値": {"embedding": "有効なベクトルのタプル、または None"}
# }
def _normalize_embedding(value) -> tuple[float, ...] | None:
    if value is None:
        return None
    if not isinstance(value, (list, tuple)) or not value:
        return None
    if not all(_is_number(item) for item in value):
        return None
    return tuple(float(item) for item in value)


# {
#   "責務": {"normalize_observation": "入力1区間を検証し、判定に使う SegmentObservation にする"},
#   "処理": [
#     "必須項目と domain の語彙を確認する",
#     "除外理由が既知の語彙か確認する",
#     "生成会話はトークだけに許す",
#     "信頼度・音素・特徴・話者特徴を正規化する"
#   ],
#   "引数": {"raw": "区間の入力dict（segment_id, speaker_id, domain, source_id, exclusion_reason, asr_confidence, alignment_confidence, phonemes, f0_median_hz, duration_s, condition, speaker_embedding）"},
#   "戻り値": {"observation": "正規化した SegmentObservation"},
#   "エラー": {"ValueError": "必須項目の欠落、未知の語彙、生成会話の不正な domain"}
# }
def normalize_observation(raw: dict) -> SegmentObservation:
    if not isinstance(raw, dict):
        raise ValueError("区間の入力はobjectである必要があります。")
    segment_id = _required_text(raw, "segment_id")
    speaker_id = _required_text(raw, "speaker_id")
    domain = raw.get("domain")
    if domain not in DOMAINS:
        raise ValueError(f"domain は {DOMAINS} のいずれかです。")
    exclusion_reason = raw.get("exclusion_reason")
    if exclusion_reason is not None and exclusion_reason not in HARD_EXCLUSION_REASONS:
        raise ValueError(f"未知の除外理由です: {exclusion_reason}")
    source_id = raw.get("source_id") or ""
    generated = str(source_id).startswith(GENERATED_PREFIX)
    if generated and domain != "talk":
        raise ValueError("生成会話はトークの区間だけに使えます。")
    phonemes = raw.get("phonemes") or []
    if not isinstance(phonemes, list):
        raise ValueError("phonemes は配列である必要があります。")
    features = {}
    errors = []
    f0_state = "missing"
    for name in FEATURE_NAMES:
        value, state, error = _normalize_feature(raw, name)
        features[name] = value
        if error is not None:
            errors.append(error)
        if name == "f0_median_hz":
            f0_state = state
    condition = raw.get("condition")
    return SegmentObservation(
        segment_id=segment_id,
        speaker_id=speaker_id,
        domain=domain,
        source_generated=generated,
        exclusion_reason=exclusion_reason,
        asr=_read_measurement(raw.get("asr_confidence")),
        alignment=_read_measurement(raw.get("alignment_confidence")),
        phonemes=tuple(_normalize_phoneme(item) for item in phonemes),
        features=features,
        f0_state=f0_state,
        feature_errors=tuple(errors),
        condition=condition if isinstance(condition, str) and condition else "unknown",
        speaker_embedding=_normalize_embedding(raw.get("speaker_embedding")),
    )


# {
#   "責務": {"_sorted_observations": "全区間を正規化し、区間ID昇順に並べる（入力順に依存しないため）"},
#   "処理": ["各区間を正規化する", "区間IDの重複を拒否する", "区間IDの昇順に並べる"],
#   "引数": {"raw_segments": "区間の入力dictの列"},
#   "戻り値": {"observations": "区間ID昇順の SegmentObservation の配列"},
#   "エラー": {"ValueError": "区間IDの重複、または不正な区間"}
# }
def _sorted_observations(raw_segments) -> list[SegmentObservation]:
    observations = [normalize_observation(raw) for raw in raw_segments]
    ids = [obs.segment_id for obs in observations]
    if len(set(ids)) != len(ids):
        raise ValueError("区間IDが重複しています。")
    return sorted(observations, key=lambda obs: obs.segment_id)


# {
#   "責務": {"_normalize_core": "50音など被覆を確認する音素の集合を検証する"},
#   "引数": {"core_phonemes": "被覆を確認する音素名の列"},
#   "戻り値": {"core": "重複を除いた昇順の音素名の配列"},
#   "エラー": {"ValueError": "空、または非文字列・空文字の音素名がある"}
# }
def _normalize_core(core_phonemes) -> list[str]:
    if not isinstance(core_phonemes, (list, tuple)) or not core_phonemes:
        raise ValueError("被覆を確認する音素の一覧が必要です。")
    if not all(isinstance(item, str) and item for item in core_phonemes):
        raise ValueError("被覆の音素名は空でない文字列である必要があります。")
    return sorted(set(core_phonemes))


# {
#   "責務": {"_normalize_fix": "音素ラベルの補正候補1件を検証する"},
#   "引数": {"raw": "segment_id, from, to, verified, confidence, improvement を持つdict"},
#   "戻り値": {"fix": "正規化した LabelFix"},
#   "エラー": {"ValueError": "欠落、型違い、範囲外の値"}
# }
def _normalize_fix(raw) -> LabelFix:
    if not isinstance(raw, dict):
        raise ValueError("補正候補はobjectである必要があります。")
    segment_id = _required_text(raw, "segment_id")
    source = _required_text(raw, "from")
    target = _required_text(raw, "to")
    verified = raw.get("verified")
    confidence = raw.get("confidence")
    improvement = raw.get("improvement")
    if not isinstance(verified, bool):
        raise ValueError("verified は真偽値である必要があります。")
    if not _is_number(confidence) or not 0.0 <= confidence <= 1.0:
        raise ValueError("補正候補の confidence は0〜1の有限値である必要があります。")
    if not _is_number(improvement) or not -1.0 <= improvement <= 1.0:
        raise ValueError("補正候補の improvement は-1〜1の有限値である必要があります。")
    return LabelFix(segment_id, source, target, verified, float(confidence), float(improvement))


# {
#   "責務": {"_index_label_fixes": "補正候補を 区間ID→元ラベル の索引にし、学習入力との不整合を拒否する"},
#   "処理": [
#     "各候補を正規化する",
#     "区間が学習入力に無い候補を拒否する",
#     "元ラベルが区間内に無い候補を拒否する",
#     "同じ区間・同じ元ラベルの重複を拒否する"
#   ],
#   "引数": {"label_corrections": "補正候補の列", "observations": "正規化済みの区間"},
#   "戻り値": {"index": "区間ID→(元ラベル→LabelFix)の辞書"},
#   "エラー": {"ValueError": "学習入力と整合しない候補、重複候補"}
# }
def _index_label_fixes(label_corrections, observations) -> dict[str, dict[str, LabelFix]]:
    by_id = {obs.segment_id: obs for obs in observations}
    index: dict[str, dict[str, LabelFix]] = {}
    for raw in label_corrections:
        fix = _normalize_fix(raw)
        obs = by_id.get(fix.segment_id)
        if obs is None:
            raise ValueError("補正候補の区間が学習入力にありません（古い候補の可能性）。")
        if fix.source_label not in {item.phoneme for item in obs.phonemes}:
            raise ValueError("補正候補の元ラベルが区間内にありません。")
        per_segment = index.setdefault(fix.segment_id, {})
        if fix.source_label in per_segment:
            raise ValueError("同じ区間・同じ音素への補正候補が重複しています。")
        per_segment[fix.source_label] = fix
    return index


# {
#   "責務": {"_record": "補正・推定・除外の1件の記録を、保存形式の辞書として作る"},
#   "処理": ["全キーを揃えて辞書にする", "タプルは配列にして保存可能にする"],
#   "引数": {"state": "区間の状態", "method": "処理の方法", "application": "適用状況", "reason": "理由コード"},
#   "戻り値": {"record": "保存可能な記録の辞書"}
# }
def _record(
    *,
    segment_id=None,
    speaker_id=None,
    phoneme=None,
    state,
    method,
    application,
    reason,
    weight_factor=None,
    original=None,
    corrected=None,
    estimated_value=None,
    result_values=None,
    confidence=None,
    support_count=None,
) -> dict:
    return {
        "segment_id": segment_id,
        "speaker_id": speaker_id,
        "phoneme": phoneme,
        "state": state,
        "method": method,
        "application_status": application,
        "reason": reason,
        "weight_factor": weight_factor,
        "original_value": original,
        "corrected_value": corrected,
        "estimated_value": estimated_value,
        "result_values": list(result_values) if result_values is not None else None,
        "confidence": confidence,
        "support_count": support_count,
    }


# {
#   "責務": {"_score": "校正されていないスコアを、確率と名乗らない形の記録にする"},
#   "引数": {"value": "スコア値", "score_kind": "スコアの種類"},
#   "戻り値": {"score": "value・score_kind・calibration_status(uncalibrated)を持つdict"}
# }
def _score(value: float, score_kind: str) -> dict:
    return {"value": float(value), "score_kind": score_kind, "calibration_status": "uncalibrated"}


# {
#   "責務": {"_band": "測定済みの信頼度を重み係数と帯に変換する"},
#   "処理": ["閾値未満の帯を判定する", "帯ごとの重み係数を返す"],
#   "引数": {"value": "0〜1の測定済み値"},
#   "戻り値": {"factor": "重み係数", "band": "very_low/low/high"}
# }
def _band(value: float) -> tuple[float, str]:
    if value < VERY_LOW_CONFIDENCE:
        return WEIGHT_VERY_LOW_CONFIDENCE, "very_low"
    if value < LOW_CONFIDENCE:
        return WEIGHT_LOW_CONFIDENCE, "low"
    return 1.0, "high"


# {
#   "責務": {"_rejected": "不適格・誤話者・破損などの理由で区間を学習から除外する判定を作る"},
#   "引数": {"obs": "区間", "reason": "除外理由コード", "method": "除外の方法"},
#   "戻り値": {"judgement": "除外記録だけを持つ _Judgement"}
# }
def _rejected(obs: SegmentObservation, reason: str, method: str) -> _Judgement:
    return _Judgement(
        obs=obs,
        records=[
            _record(
                segment_id=obs.segment_id,
                speaker_id=obs.speaker_id,
                state="rejected",
                method=method,
                application="applied",
                reason=reason,
                weight_factor=0.0,
            )
        ],
    )


# {
#   "責務": {"_hard_rejection": "使用適格性と値の正しさで学習から除外する理由を返す（品質の低さは含めない）"},
#   "処理": ["除外理由が指定されていればそれを返す", "不正な特徴値は観測を捨てる理由として返す"],
#   "引数": {"obs": "区間"},
#   "戻り値": {"rejection": "(理由コード, 方法) の組。除外しない場合は None"}
# }
def _hard_rejection(obs: SegmentObservation) -> tuple[str, str] | None:
    if obs.exclusion_reason is not None:
        return obs.exclusion_reason, "hard-exclusion"
    if obs.feature_errors:
        return f"invalid_value:{obs.feature_errors[0]}", "invalid-value"
    return None


# {
#   "責務": {"_has_information": "区間に学習へ使える観測（音素・有効な音高・話者特徴）があるかを判定する"},
#   "処理": ["音素があるか確認する", "有効な音高があるか確認する（長さだけでは学習に使えないため数えない）", "話者特徴があるか確認する"],
#   "引数": {"obs": "区間"},
#   "戻り値": {"has": "1つでも有用な観測があれば True"}
# }
def _has_information(obs: SegmentObservation) -> bool:
    if obs.phonemes:
        return True
    if obs.features.get("f0_median_hz") is not None:
        return True
    return obs.speaker_embedding is not None


# {
#   "責務": {"_has_other_information": "外れ値で破棄する特徴を除いて、学習に使える情報が残るかを判定する"},
#   "処理": [
#     "音素があるか確認する",
#     "話者特徴があるか確認する",
#     "破棄しない音高が観測されているか確認する（長さだけでは学習に使えないため数えない）",
#     "測定済みの信頼度は学習の材料ではないため数えない"
#   ],
#   "引数": {"obs": "区間", "rejected": "極端な外れ値として破棄する特徴名の集合"},
#   "戻り値": {"has": "他に使える情報が1つでもあれば True"}
# }
def _has_other_information(obs: SegmentObservation, rejected: set[str]) -> bool:
    if obs.phonemes:
        return True
    if obs.speaker_embedding is not None:
        return True
    return obs.features.get("f0_median_hz") is not None and "f0_median_hz" not in rejected


# {
#   "責務": {"_confidence_records": "文字起こし・アラインメント信頼度の記録を作る。未計測と未校正は除外も低重みもしない"},
#   "処理": [
#     "測定済みでなければ、使わなかった理由だけを観測の記録として残す",
#     "測定済みで閾値以上なら記録しない",
#     "測定済みで閾値未満なら重み係数を下げた学習候補として残す"
#   ],
#   "引数": {"obs": "区間", "name": "asr または alignment", "measurement": "その信頼度"},
#   "戻り値": {"records": "記録の配列"}
# }
def _confidence_records(obs: SegmentObservation, name: str, measurement: Measurement) -> list[dict]:
    if measurement.status != "measured":
        return [
            _record(
                segment_id=obs.segment_id,
                speaker_id=obs.speaker_id,
                state="observed",
                method="observed",
                application="not_required",
                reason=f"confidence_{measurement.status}:{name}",
            )
        ]
    factor, band = _band(measurement.value)
    if band == "high":
        return []
    return [
        _record(
            segment_id=obs.segment_id,
            speaker_id=obs.speaker_id,
            state="weak_observed",
            method="confidence-band-weighting",
            application="applied",
            reason=f"{band}_confidence:{name}",
            weight_factor=factor,
            confidence=_score(measurement.value, f"{name}_confidence"),
        )
    ]


# {
#   "責務": {"_adoptable": "音素ラベルの補正候補を、再確認の基準を満たすかで採用可否にする"},
#   "処理": ["2方式が完全一致している", "信頼度と改善量が閾値以上", "元と異なるラベルである"],
#   "引数": {"fix": "補正候補"},
#   "戻り値": {"adoptable": "採用してよければ True"}
# }
def _adoptable(fix: LabelFix) -> bool:
    return (
        fix.verified
        and fix.confidence >= LABEL_CORRECTION_MIN_CONFIDENCE
        and fix.improvement >= LABEL_CORRECTION_MIN_IMPROVEMENT
        and fix.target_label != fix.source_label
    )


# {
#   "責務": {"_judge_phonemes": "音素ラベルごとに補正・保留・低信頼の記録を作り、話者の被覆に数えるラベルを返す"},
#   "処理": [
#     "補正候補があり採用基準を満たせば、補正後のラベルを数える",
#     "補正候補があり採用できなければ、保留の記録を残し数えない",
#     "測定済みで低信頼のラベルは保留の記録を残し、数えない",
#     "それ以外は元のラベルを数える"
#   ],
#   "引数": {"obs": "区間", "fixes": "この区間の元ラベル→LabelFix", "records": "記録の配列（追記する）"},
#   "戻り値": {"counted": "話者の被覆に数えてよいラベルの配列"}
# }
def _judge_phonemes(obs: SegmentObservation, fixes: dict, records: list) -> list[str]:
    counted = []
    for item in obs.phonemes:
        fix = fixes.get(item.phoneme)
        if fix is not None:
            if _adoptable(fix):
                records.append(
                    _record(
                        segment_id=obs.segment_id,
                        speaker_id=obs.speaker_id,
                        phoneme=item.phoneme,
                        state="corrected",
                        method="transcript-consensus-1",
                        application="applied",
                        reason="label_corrected",
                        weight_factor=WEIGHT_CORRECTED,
                        original=fix.source_label,
                        corrected=fix.target_label,
                        confidence=_score(fix.confidence, "recognition_consensus"),
                    )
                )
                counted.append(fix.target_label)
            else:
                records.append(
                    _record(
                        segment_id=obs.segment_id,
                        speaker_id=obs.speaker_id,
                        phoneme=item.phoneme,
                        state="weak_observed",
                        method="phoneme-label-review",
                        application="deferred",
                        reason=f"label_fix_not_adopted:{item.phoneme}",
                        weight_factor=WEIGHT_LOW_CONFIDENCE,
                        original=item.phoneme,
                        confidence=_score(fix.confidence, "recognition_consensus"),
                    )
                )
            continue
        if item.label.status == "measured" and item.label.value < LOW_CONFIDENCE:
            factor, band = _band(item.label.value)
            records.append(
                _record(
                    segment_id=obs.segment_id,
                    speaker_id=obs.speaker_id,
                    phoneme=item.phoneme,
                    state="weak_observed",
                    method="phoneme-label-review",
                    application="deferred",
                    reason=f"{band}_label_confidence:{item.phoneme}",
                    weight_factor=factor,
                    confidence=_score(item.label.value, "phoneme_label_confidence"),
                )
            )
            continue
        counted.append(item.phoneme)
    return counted


# {
#   "責務": {"_judge_outlier": "1つの対数値が話者内の分布から外れているかを判定する"},
#   "処理": [
#     "中央値からの距離をばらつきで割ったzを求める",
#     "極端に大きければ破棄の判定にする",
#     "中程度に大きければ境界へ戻す補正の判定にする"
#   ],
#   "引数": {"log_value": "log2尺度の値", "stats": "話者内の RobustStats"},
#   "戻り値": {"decision": "keep/correct/reject", "corrected_log": "補正後のlog2値（補正時のみ）", "z": "頑健なz値"}
# }
def _judge_outlier(log_value: float, stats: RobustStats) -> tuple[str, float | None, float]:
    z = abs(log_value - stats.center) / stats.scale
    if z > OUTLIER_REJECT_Z:
        return "reject", None, z
    if z > OUTLIER_CORRECT_Z:
        return "correct", _boundary_log2(log_value, stats), z
    return "keep", None, z


# {
#   "責務": {"_boundary_log2": "外れ値を、中心から補正境界（OUTLIER_CORRECT_Z）の位置へ写したlog2値を返す"},
#   "処理": ["中心より大きければ上側、小さければ下側の境界を求める"],
#   "引数": {"log_value": "log2尺度の外れ値", "stats": "話者内の RobustStats"},
#   "戻り値": {"corrected_log": "補正先のlog2値"}
# }
def _boundary_log2(log_value: float, stats: RobustStats) -> float:
    sign = 1.0 if log_value > stats.center else -1.0
    return stats.center + sign * OUTLIER_CORRECT_Z * stats.scale


# {
#   "責務": {"_robust_stats": "話者内の対数値から頑健な中心とばらつきを求める"},
#   "処理": ["件数が足りなければ None にする", "中央値とMADを求める", "ばらつきに下限を設けて返す"],
#   "引数": {"logs": "log2尺度の値の列"},
#   "戻り値": {"stats": "RobustStats。件数不足なら None"}
# }
def _robust_stats(logs: list[float]) -> RobustStats | None:
    if len(logs) < MIN_ROBUST_SAMPLES:
        return None
    center = statistics.median(logs)
    mad = statistics.median([abs(value - center) for value in logs])
    return RobustStats(center, max(MAD_SCALE * mad, MIN_LOG2_SCALE), len(logs))


# {
#   "責務": {"_speaker_stats": "採用してよい実観測だけから、話者ごとの特徴の頑健統計を作る"},
#   "処理": ["生成会話を除く観測の有効な特徴値を集める", "話者・特徴ごとに頑健統計を作る"],
#   "引数": {"pool": "除外されていない実観測の区間"},
#   "戻り値": {"stats": "話者ID→(特徴名→RobustStats)の辞書"}
# }
def _speaker_stats(pool: list[SegmentObservation]) -> dict[str, dict[str, RobustStats]]:
    grouped: dict[str, dict[str, list[float]]] = {}
    for obs in pool:
        for name in FEATURE_NAMES:
            value = obs.features.get(name)
            if value is not None:
                grouped.setdefault(obs.speaker_id, {}).setdefault(name, []).append(math.log2(value))
    result: dict[str, dict[str, RobustStats]] = {}
    for speaker, by_name in grouped.items():
        for name, logs in by_name.items():
            stats = _robust_stats(logs)
            if stats is not None:
                result.setdefault(speaker, {})[name] = stats
    return result


# {
#   "責務": {"_outlier_decisions": "区間の各特徴について、外れ値判定の結果をまとめる"},
#   "処理": ["統計がある特徴だけを判定する", "特徴名ごとに観測値と判定結果を組にする"],
#   "引数": {"obs": "区間", "speaker_stats": "この話者の特徴統計"},
#   "戻り値": {"decisions": "特徴名→(観測値, _judge_outlier の戻り値)"}
# }
def _outlier_decisions(
    obs: SegmentObservation, speaker_stats: dict[str, RobustStats]
) -> dict[str, tuple[float, tuple[str, float | None, float]]]:
    decisions: dict[str, tuple[float, tuple[str, float | None, float]]] = {}
    for name in FEATURE_NAMES:
        value = obs.features.get(name)
        stats = speaker_stats.get(name)
        if value is None or stats is None:
            continue
        decisions[name] = (value, _judge_outlier(math.log2(value), stats))
    return decisions


# {
#   "責務": {"_judge_observed_on": "ON時に、実観測1区間を信頼度・音素・外れ値の観点で判定する"},
#   "処理": [
#     "有用な観測が無ければ破棄する",
#     "信頼度の記録を作る（未計測は低値にしない）",
#     "音素ラベルの補正・保留を判定する",
#     "全特徴の外れ値を先に判定し、破棄する特徴を集める",
#     "破棄する特徴は、他に使える情報が無ければ区間ごと破棄し、あれば境界へ写して低重みで残す",
#     "判定結果を _Judgement にまとめる"
#   ],
#   "引数": {"obs": "区間", "speaker_stats": "この話者の特徴統計", "fixes": "この区間の補正候補"},
#   "戻り値": {"judgement": "判定結果"}
# }
def _judge_observed_on(
    obs: SegmentObservation, speaker_stats: dict[str, RobustStats], fixes: dict
) -> _Judgement:
    if not _has_information(obs):
        return _rejected(obs, "no_usable_information", "no-usable-information")
    # 測定済みの信頼度が0は有用な情報が無い失敗として除外する（0より大きく低い値は重み低減で残す）。
    if obs.asr.status == "measured" and obs.asr.value == 0:
        return _rejected(obs, "no_usable_information", "measured-zero-confidence")
    if obs.alignment.status == "measured" and obs.alignment.value == 0:
        return _rejected(obs, "no_usable_information", "measured-zero-confidence")
    judgement = _Judgement(obs=obs, projected=dict(obs.features))
    judgement.records.extend(_confidence_records(obs, "asr", obs.asr))
    judgement.records.extend(_confidence_records(obs, "alignment", obs.alignment))
    judgement.counted = _judge_phonemes(obs, fixes, judgement.records)
    decisions = _outlier_decisions(obs, speaker_stats)
    # 破棄する特徴同士で互いを「残せる情報」と数えないよう、先に集合として求める。
    rejected = {name for name, (_, (decision, _, _)) in decisions.items() if decision == "reject"}
    for name, (value, (decision, corrected_log, z)) in decisions.items():
        if decision == "keep":
            continue
        if decision == "reject":
            if not _has_other_information(obs, rejected):
                return _rejected(obs, f"extreme_outlier:{name}", "robust-extreme-outlier")
            method, reason, factor = (
                "robust-extreme-outlier-downweight",
                f"extreme_outlier_downweighted:{name}",
                WEIGHT_VERY_LOW_CONFIDENCE,
            )
            corrected_log = _boundary_log2(math.log2(value), speaker_stats[name])
        else:
            method, reason, factor = (
                "robust-outlier-correction",
                f"outlier_corrected:{name}",
                WEIGHT_CORRECTED,
            )
        corrected = 2.0**corrected_log
        judgement.projected[name] = corrected
        judgement.records.append(
            _record(
                segment_id=obs.segment_id,
                speaker_id=obs.speaker_id,
                state="corrected",
                method=method,
                application="applied",
                reason=reason,
                weight_factor=factor,
                original=value,
                corrected=corrected,
                confidence=_score(1.0 / (1.0 + z - OUTLIER_CORRECT_Z), "robust_z_excess"),
            )
        )
    return judgement


# {
#   "責務": {"_judge_generated": "採用済みの生成会話を、ON/OFFに応じて学習候補にするか除外するか判定する"},
#   "処理": ["ONなら推定区間として低重みの学習候補にする", "OFFなら追加せず除外の記録を残す"],
#   "引数": {"obs": "生成会話の区間", "enabled": "自動補完・補正の有効指定"},
#   "戻り値": {"judgement": "判定結果"}
# }
def _judge_generated(obs: SegmentObservation, enabled: bool) -> _Judgement:
    if not enabled:
        return _rejected(obs, "generated_disabled", "generated-off-exclusion")
    judgement = _Judgement(obs=obs, projected=dict(obs.features))
    judgement.records.append(
        _record(
            segment_id=obs.segment_id,
            speaker_id=obs.speaker_id,
            state="estimated",
            method="accepted-generated-conversation",
            application="applied",
            reason="accepted_generated_conversation",
            weight_factor=WEIGHT_GENERATED,
        )
    )
    return judgement


# {
#   "責務": {"_judge_off": "OFF時に、観測データを優先して区間を判定する（補完・補正・推定はしない）"},
#   "処理": ["値の正しさと使用適格性だけで除外を判定する", "生成会話は追加しない", "それ以外は観測のまま重み1で残す"],
#   "引数": {"obs": "区間"},
#   "戻り値": {"judgement": "判定結果"}
# }
def _judge_off(obs: SegmentObservation) -> _Judgement:
    hard = _hard_rejection(obs)
    if hard is not None:
        return _rejected(obs, hard[0], hard[1])
    if obs.source_generated:
        return _rejected(obs, "generated_disabled", "generated-off-exclusion")
    return _Judgement(obs=obs, projected=dict(obs.features))


# {
#   "責務": {"_is_reference": "話者特徴推定の参照に使ってよい区間かを判定する"},
#   "処理": ["ASR・アラインメントが測定済みで閾値以上か確認する", "話者特徴があるか確認する", "対象音素以外の音素を含むか確認する"],
#   "引数": {"judgement": "参照候補の判定", "phoneme": "推定対象の音素"},
#   "戻り値": {"is_reference": "参照に使えれば True"}
# }
def _is_reference(judgement: _Judgement, phoneme: str) -> bool:
    obs = judgement.obs
    for measurement in (obs.asr, obs.alignment):
        if measurement.status != "measured" or measurement.value < LOW_CONFIDENCE:
            return False
    if obs.speaker_embedding is None:
        return False
    return any(label != phoneme for label in judgement.counted)


# {
#   "責務": {"estimate_speaker_feature": "他音素の参照区間の話者特徴から、対象音素の話者特徴を推定する"},
#   "処理": [
#     "参照の件数と次元の一致を確認する",
#     "参照ベクトルを区間単位で平均し、L2正規化する",
#     "各参照と中心の余弦類似度の平均を一貫性として返す"
#   ],
#   "引数": {"embeddings": "参照区間の話者特徴ベクトルの列"},
#   "戻り値": {"centroid": "推定した話者特徴（失敗時は None）", "consistency": "参照の一貫性（0〜1）", "reason": "結果の理由"},
#   "補足": ["一貫性は推定が正しい確率ではない。未校正のスコアとして記録する"]
# }
def estimate_speaker_feature(
    embeddings: list,
) -> tuple[tuple[float, ...] | None, float | None, str]:
    if len(embeddings) < MIN_REFERENCE_SEGMENTS:
        return None, None, f"insufficient_references:{len(embeddings)}<{MIN_REFERENCE_SEGMENTS}"
    dims = {len(vector) for vector in embeddings}
    if len(dims) != 1:
        return None, None, "dimension_mismatch"
    dim = dims.pop()
    count = len(embeddings)
    mean = [sum(vector[i] for vector in embeddings) / count for i in range(dim)]
    norm = math.sqrt(sum(x * x for x in mean))
    if norm < MIN_NORM:
        return None, None, "zero_norm_centroid"
    centroid = tuple(x / norm for x in mean)
    similarities = []
    for vector in embeddings:
        vector_norm = math.sqrt(sum(x * x for x in vector))
        if vector_norm < MIN_NORM:
            return None, None, "zero_norm_reference"
        dot = sum(a * b for a, b in zip(vector, centroid))
        similarities.append(max(0.0, min(1.0, dot / vector_norm)))
    return centroid, sum(similarities) / count, "ok"


# {
#   "責務": {"_estimate_missing": "話者の被覆に無い音素について、推定の記録を作る"},
#   "処理": [
#     "他音素の参照で話者特徴を推定できれば、その結果を推定として記録する",
#     "推定できなければ、欠損の記録を保留として残す（音声は捏造しない）"
#   ],
#   "引数": {"speaker_id": "話者ID", "phoneme": "欠損音素", "members": "話者の判定済み区間"},
#   "戻り値": {"record": "推定の記録"}
# }
def _estimate_missing(speaker_id: str, phoneme: str, members: list[_Judgement]) -> dict:
    references = [judgement for judgement in members if _is_reference(judgement, phoneme)]
    centroid, consistency, reason = estimate_speaker_feature(
        [judgement.obs.speaker_embedding for judgement in references]
    )
    if centroid is None:
        return _record(
            speaker_id=speaker_id,
            phoneme=phoneme,
            state="estimated",
            method="missing-phoneme-generation",
            application="deferred",
            reason=f"no_qualified_observation; {reason}",
            support_count=0,
        )
    return _record(
        speaker_id=speaker_id,
        phoneme=phoneme,
        state="estimated",
        method="cross-phoneme-speaker-feature-estimation",
        application="applied",
        reason="other_phoneme_references",
        result_values=centroid,
        confidence=_score(consistency, "reference_centroid_cosine"),
        support_count=0,
    )


# {
#   "責務": {"_estimate_sparse": "観測数が少ない音素について、話者の音高の事前分布による補助推定の記録を作る"},
#   "処理": ["話者の音高統計があれば中央値を推定値として記録する", "無ければ保留として記録する"],
#   "引数": {"speaker_id": "話者ID", "phoneme": "少数の音素", "count": "観測数", "stats": "話者の特徴統計"},
#   "戻り値": {"record": "推定の記録"}
# }
def _estimate_sparse(speaker_id: str, phoneme: str, count: int, stats: dict) -> dict:
    pitch = stats.get("f0_median_hz")
    if pitch is None:
        return _record(
            speaker_id=speaker_id,
            phoneme=phoneme,
            state="estimated",
            method="sparse-support-prior",
            application="deferred",
            reason="no_pitch_reference",
            support_count=count,
        )
    return _record(
        speaker_id=speaker_id,
        phoneme=phoneme,
        state="estimated",
        method="sparse-support-prior",
        application="applied",
        reason="speaker_pitch_prior",
        estimated_value=2.0**pitch.center,
        support_count=count,
    )


# {
#   "責務": {"_interpolate_pitch": "音高が欠損した歌唱区間について、同じ発声条件か話者全体から音高を補間する"},
#   "処理": [
#     "同じ話者・同じ発声条件の有効な音高が2件以上あれば、その中央値を使う",
#     "無ければ話者全体の音高の中央値を使う",
#     "どちらも無ければ保留にする"
#   ],
#   "引数": {"judgement": "欠損の歌唱区間", "condition_logs": "話者・条件→log2音高の列", "stats": "話者の特徴統計"},
#   "戻り値": {"record": "補間の記録"}
# }
def _interpolate_pitch(judgement: _Judgement, condition_logs: dict, stats: dict) -> dict:
    obs = judgement.obs
    group = condition_logs.get((obs.speaker_id, obs.condition), [])
    pitch = stats.get("f0_median_hz")
    if len(group) >= MIN_CONTEXT_GROUP:
        value, reason, application = (
            2.0 ** statistics.median(group),
            "same_condition_group",
            "applied",
        )
    elif pitch is not None:
        value, reason, application = 2.0**pitch.center, "speaker_fallback", "applied"
    else:
        value, reason, application = None, "no_pitch_reference", "deferred"
    return _record(
        segment_id=obs.segment_id,
        speaker_id=obs.speaker_id,
        state="estimated",
        method="context-range-interpolation",
        application=application,
        reason=reason,
        estimated_value=value,
        support_count=len(group),
    )


# {
#   "責務": {"_run_on": "ON時に全区間を判定し、話者ごとの被覆の推定・補間の記録を作る"},
#   "処理": [
#     "除外されていない実観測から話者の特徴統計を作る",
#     "各区間を判定する（補正は被覆の充足に関係なく行う）",
#     "話者ごとに音素の被覆を数え、欠損・少数の音素を推定として記録する",
#     "欠損音高の歌唱区間を文脈から補間して記録する"
#   ],
#   "引数": {"observations": "区間ID昇順の観測", "fixes": "補正候補の索引", "core": "被覆を確認する音素"},
#   "戻り値": {"judgements": "区間ID→_Judgement", "estimates": "推定の記録の配列"}
# }
def _run_on(observations, fixes, core):
    pool = [
        obs for obs in observations if _hard_rejection(obs) is None and not obs.source_generated
    ]
    stats_by_speaker = _speaker_stats(pool)
    judgements: dict[str, _Judgement] = {}
    for obs in observations:
        hard = _hard_rejection(obs)
        if hard is not None:
            judgements[obs.segment_id] = _rejected(obs, hard[0], hard[1])
        elif obs.source_generated:
            judgements[obs.segment_id] = _judge_generated(obs, enabled=True)
        else:
            judgements[obs.segment_id] = _judge_observed_on(
                obs, stats_by_speaker.get(obs.speaker_id, {}), fixes.get(obs.segment_id, {})
            )
    by_speaker: dict[str, list[_Judgement]] = {}
    for obs in observations:
        judgement = judgements[obs.segment_id]
        if obs.source_generated or _state_of(judgement.records) == "rejected":
            continue
        by_speaker.setdefault(obs.speaker_id, []).append(judgement)
    estimates = []
    for speaker in sorted(by_speaker):
        members = by_speaker[speaker]
        support: Counter = Counter()
        for judgement in members:
            support.update(set(judgement.counted))
        speaker_stats = stats_by_speaker.get(speaker, {})
        for phoneme in core:
            count = support.get(phoneme, 0)
            if count >= MIN_SUPPORT_COUNT:
                continue
            if count == 0:
                estimates.append(_estimate_missing(speaker, phoneme, members))
            else:
                estimates.append(_estimate_sparse(speaker, phoneme, count, speaker_stats))
        condition_logs: dict = {}
        for judgement in members:
            # 補正した音高は補正後の値で集める（極端な外れ値が補間へ漏れないようにする）。
            pitch = judgement.projected.get("f0_median_hz")
            if pitch is not None:
                key = (speaker, judgement.obs.condition)
                condition_logs.setdefault(key, []).append(math.log2(pitch))
        for judgement in members:
            obs = judgement.obs
            if obs.domain == "singing" and obs.f0_state == "missing":
                estimates.append(_interpolate_pitch(judgement, condition_logs, speaker_stats))
    return judgements, estimates


# {
#   "責務": {"_state_of": "記録の配列から区間の状態を決める（最も優先される状態）"},
#   "処理": ["記録が無ければ observed とする", "状態の優先順位が最も高い記録の状態を返す"],
#   "引数": {"records": "区間の記録の配列"},
#   "戻り値": {"state": "STATES の一つ"}
# }
def _state_of(records: list) -> str:
    if not records:
        return "observed"
    return max((record["state"] for record in records), key=lambda state: STATE_PRECEDENCE[state])


# {
#   "責務": {"_weight_of": "区間の学習候補としての重み係数を決める。除外は0、低品質は低減する"},
#   "処理": ["棄却された区間は0にする", "記録の重み係数の最小値を使う", "重み係数が無ければ1にする"],
#   "引数": {"records": "区間の記録の配列", "state": "区間の状態"},
#   "戻り値": {"weight": "0以上1以下の重み係数"}
# }
def _weight_of(records: list, state: str) -> float:
    if state == "rejected":
        return 0.0
    factors = [record["weight_factor"] for record in records if record["weight_factor"] is not None]
    return min(factors) if factors else 1.0


# {
#   "責務": {"_segment_record": "1区間の判定結果を、保存・比較できる辞書にする"},
#   "処理": ["記録から状態・方法・適用状況を決める", "除外なら理由を残す", "使える区間だけ学習投影の値を入れる"],
#   "引数": {"judgement": "判定結果"},
#   "戻り値": {"segment": "区間の辞書"}
# }
def _segment_record(judgement: _Judgement) -> dict:
    obs = judgement.obs
    records = judgement.records
    state = _state_of(records)
    top = max(records, key=lambda r: STATE_PRECEDENCE[r["state"]]) if records else None
    usable = state != "rejected"
    usable_embedding = obs.speaker_embedding is not None and not obs.source_generated and usable
    return {
        "segment_id": obs.segment_id,
        "speaker_id": obs.speaker_id,
        "domain": obs.domain,
        "generated": obs.source_generated,
        "state": state,
        "method": top["method"] if top else "observed",
        "application_status": top["application_status"] if top else "not_required",
        "weight_factor": _weight_of(records, state),
        "usable": usable,
        "exclusion_reason": top["reason"] if state == "rejected" else None,
        "reason_codes": [record["reason"] for record in records],
        "records": records,
        "projected": dict(judgement.projected) if usable else {},
        "speaker_embedding": list(obs.speaker_embedding) if usable_embedding else None,
    }


# {
#   "責務": {"_training_item": "使える区間を、重み付き学習の候補の1件にする"},
#   "引数": {"segment": "区間の辞書"},
#   "戻り値": {"item": "学習候補の辞書"}
# }
def _training_item(segment: dict) -> dict:
    return {
        "segment_id": segment["segment_id"],
        "speaker_id": segment["speaker_id"],
        "domain": segment["domain"],
        "state": segment["state"],
        "weight_factor": segment["weight_factor"],
        "projected": segment["projected"],
        "speaker_embedding": segment["speaker_embedding"],
    }


# {
#   "責務": {"_summary": "状態・除外理由・話者ごとの件数を集計し、少量データかどうかを示す"},
#   "処理": ["状態ごとの件数を数える", "除外理由ごとの件数を数える", "生成会話を除く使える区間数で話者の充足を判定する"],
#   "引数": {"segments": "区間の辞書の列", "estimates": "推定の記録の列"},
#   "戻り値": {"summary": "集計の辞書"}
# }
def _summary(segments: list[dict], estimates: list[dict]) -> dict:
    states = {state: 0 for state in STATES}
    exclusions: Counter = Counter()
    speaker_counts: Counter = Counter()
    for segment in segments:
        states[segment["state"]] += 1
        if segment["state"] == "rejected":
            exclusions[segment["exclusion_reason"]] += 1
        elif not segment["generated"]:
            speaker_counts[segment["speaker_id"]] += 1
    speakers = {
        speaker: {
            "usable_segments": count,
            "sample_status": "small" if count < MIN_ROBUST_SAMPLES else "sufficient",
        }
        for speaker, count in sorted(speaker_counts.items())
    }
    return {
        "states": states,
        "exclusions": dict(sorted(exclusions.items())),
        "speakers": speakers,
        "estimate_count": len(estimates),
    }


# {
#   "責務": {"_canonical_sha256": "辞書を順序に依らない形でJSON化し、SHA-256にする"},
#   "引数": {"payload": "JSONに変換できる値"},
#   "戻り値": {"digest": "64桁の16進SHA-256"}
# }
def _canonical_sha256(payload) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


# {
#   "責務": {"_estimate_sort_key": "推定記録を、話者・区間・音素・方法の順で並べるための鍵にする"},
#   "引数": {"estimate": "推定の記録"},
#   "戻り値": {"key": "ソート用のタプル"}
# }
def _estimate_sort_key(estimate: dict) -> tuple:
    return (
        estimate["speaker_id"] or "",
        estimate["segment_id"] or "",
        estimate["phoneme"] or "",
        estimate["method"],
    )


# {
#   "責務": {"build_completion_dataset": "ON/OFFに応じて、補完・補正・除外を適用した学習データの組立結果を決定的に作る"},
#   "処理": [
#     "入力を正規化し、区間ID昇順に並べる",
#     "ONなら補正・推定・補間を行い、OFFなら観測を優先して除外のみ行う",
#     "区間ごとに状態・重み・記録を作る",
#     "使える区間から学習候補と指紋を作る"
#   ],
#   "引数": {
#     "raw_segments": "区間の入力dictの列（入力順には依存しない）",
#     "enabled": "自動補完・補正のON(true)/OFF(false)",
#     "core_phonemes": "被覆を確認する音素名の列",
#     "label_corrections": "文字起こし再確認が出した音素ラベル補正候補の列（ONのときだけ採用）"
#   },
#   "戻り値": {
#     "result": "enabled, input_fingerprint, dataset_fingerprint, segments, training_items, estimates, summary を持つdict"
#   },
#   "副作用": ["なし（純粋関数。入力を書き換えない）"],
#   "エラー": {"ValueError": "入力の欠落・語彙違い・区間IDの重複・補正候補と学習入力の不整合"},
#   "補足": [
#     "観測値は書き換えず、補正後の値は projected に別で持つ",
#     "推定は estimates に分けて記録し、観測の音素数を増やさない",
#     "未計測・未校正の信頼度では除外も重み低減もしない"
#   ]
# }
def build_completion_dataset(
    raw_segments, *, enabled: bool, core_phonemes, label_corrections=()
) -> dict:
    if not isinstance(enabled, bool):
        raise ValueError("enabled は真偽値で指定してください。")
    raw_list = list(raw_segments)
    fix_list = list(label_corrections)
    observations = _sorted_observations(raw_list)
    core = _normalize_core(core_phonemes)
    fixes = _index_label_fixes(fix_list, observations) if enabled else {}
    if enabled:
        judgements, estimates = _run_on(observations, fixes, core)
    else:
        judgements = {obs.segment_id: _judge_off(obs) for obs in observations}
        estimates = []
    segments = [_segment_record(judgements[obs.segment_id]) for obs in observations]
    training_items = [_training_item(segment) for segment in segments if segment["usable"]]
    estimates = sorted(estimates, key=_estimate_sort_key)
    input_payload = {
        "engine_version": ENGINE_VERSION,
        "enabled": enabled,
        "policy": policy_snapshot(),
        "core_phonemes": core,
        "segments": sorted(raw_list, key=lambda raw: str(raw.get("segment_id"))),
        "label_corrections": sorted(fix_list, key=lambda raw: str(raw.get("segment_id")))
        if enabled
        else [],
    }
    dataset_payload = {
        "engine_version": ENGINE_VERSION,
        "enabled": enabled,
        "training_items": training_items,
        "estimates": estimates,
    }
    return {
        "enabled": enabled,
        "engine_version": ENGINE_VERSION,
        "input_fingerprint": _canonical_sha256(input_payload),
        "dataset_fingerprint": _canonical_sha256(dataset_payload),
        "segments": segments,
        "training_items": training_items,
        "estimates": estimates,
        "summary": _summary(segments, estimates),
    }


# {
#   "責務": {"dataset_difference": "ON結果とOFF結果を比べ、学習候補の差分を区間ごとに一覧にする"},
#   "処理": [
#     "ONとOFFの指定を確認する",
#     "区間集合が一致するか確認する",
#     "比較項目ごとに差を記録する",
#     "推定記録の差と指紋の差を付ける"
#   ],
#   "引数": {"on": "ON結果", "off": "OFF結果"},
#   "戻り値": {"diff": "differences（区間・項目・OFF値・ON値）, on/off_dataset_fingerprint, dataset_changed"},
#   "エラー": {"ValueError": "ON/OFFの指定が逆、または区間集合が一致しない"}
# }
def dataset_difference(on: dict, off: dict) -> dict:
    if on.get("enabled") is not True or off.get("enabled") is not False:
        raise ValueError("ON結果とOFF結果の指定が逆、または不足しています。")
    off_index = {segment["segment_id"]: segment for segment in off["segments"]}
    on_ids = {segment["segment_id"] for segment in on["segments"]}
    if on_ids != set(off_index):
        raise ValueError("ON/OFFの区間集合が一致しません。")
    compared = (
        "state",
        "method",
        "application_status",
        "weight_factor",
        "usable",
        "exclusion_reason",
        "projected",
    )
    differences = []
    for segment in on["segments"]:
        base = off_index[segment["segment_id"]]
        for key in compared:
            if base[key] != segment[key]:
                differences.append(
                    {
                        "segment_id": segment["segment_id"],
                        "field": key,
                        "off": base[key],
                        "on": segment[key],
                    }
                )
    if on["estimates"] != off["estimates"]:
        differences.append(
            {
                "segment_id": None,
                "field": "estimates",
                "off": len(off["estimates"]),
                "on": len(on["estimates"]),
            }
        )
    return {
        "differences": differences,
        "on_dataset_fingerprint": on["dataset_fingerprint"],
        "off_dataset_fingerprint": off["dataset_fingerprint"],
        "dataset_changed": on["dataset_fingerprint"] != off["dataset_fingerprint"],
    }

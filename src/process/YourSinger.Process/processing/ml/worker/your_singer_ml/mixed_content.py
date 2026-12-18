from __future__ import annotations

import math
from collections.abc import Sequence

# 暫定値。校正前で、根拠は正本に無い(D-23に従いBaseline後に校正する)。
HOLD_TOLERANCE_SEMITONES = 0.5
HOLD_MIN_SECONDS = 0.20
SINGING_HOLD_MIN = 0.45
SPEECH_TRANSITION_MIN = 2.5
SHORT_SINGING_SECONDS = 2.0
BREATHY_VOICED_MAX = 0.35
MIN_MIX_WINDOWS = 1
SCORE_KIND_RULE = "rule_window_v1"
SCORE_KIND_MULTI = "multi_feature_v1"


# {
#   "責務": "multi_feature_candidates: F0と有声列から独立系統の多特徴スコアで分類候補を作る",
#   "処理": [
#     "有声比、保持音の割合、有声・無声の切替頻度、F0の半音差の広がりを求める",
#     "singing/speech/breathy/rap の候補ごとにscoreとscore_kindを付ける",
#     "特徴を出せない場合は空の候補とreasonを返す"
#   ],
#   "引数": [
#     "f0_hz: フレームごとのF0(無声はNoneまたは0以下)",
#     "hop_sec: フレーム間隔(秒)"
#   ],
#   "戻り値": ["features辞書と candidates(label, score, score_kind)の一覧(score降順)"],
#   "エラー": ["hop_secが0以下ならValueError"]
# }
def multi_feature_candidates(f0_hz: Sequence[float | None], hop_sec: float) -> dict:
    if hop_sec <= 0:
        raise ValueError(f"hop_secは正の値で指定してください: {hop_sec}")
    total = len(f0_hz)
    if total == 0:
        return {"features": {}, "candidates": [], "reason": "フレームが無いため特徴を出せない"}

    voiced = [f if (f is not None and f > 0) else None for f in f0_hz]
    voiced_ratio = sum(1 for f in voiced if f is not None) / total
    duration = total * hop_sec
    transitions = sum(1 for a, b in zip(voiced, voiced[1:]) if (a is None) != (b is None))
    transition_rate = transitions / duration

    hold_frames = _held_frames(voiced, hop_sec)
    voiced_count = sum(1 for f in voiced if f is not None)
    hold_ratio = hold_frames / voiced_count if voiced_count else 0.0
    spread = _semitone_spread([f for f in voiced if f is not None])

    features = {
        "voiced_ratio": round(voiced_ratio, 3),
        "hold_ratio": round(hold_ratio, 3),
        "transition_rate": round(transition_rate, 3),
        "semitone_spread": round(spread, 3),
        "duration_sec": round(duration, 3),
    }

    singing = _clamp(0.6 * hold_ratio + 0.4 * voiced_ratio)
    # 有声が少なすぎる列は会話ではなく息声側へ寄せるため、有声比を掛ける。
    speech = _clamp(
        (0.5 * _clamp(transition_rate / (SPEECH_TRANSITION_MIN * 2)) + 0.5 * (1.0 - hold_ratio))
        * _clamp(voiced_ratio / BREATHY_VOICED_MAX)
    )
    breathy = _clamp(1.0 - voiced_ratio / BREATHY_VOICED_MAX) if voiced_ratio < 0.6 else 0.0
    # ラップは有声が多く保持音は少ないが、音高は動く。
    rap = (
        _clamp(voiced_ratio * (1.0 - hold_ratio) * _clamp(spread / 6.0))
        if hold_ratio < SINGING_HOLD_MIN
        else 0.0
    )

    candidates = [
        {"label": "singing", "score": round(singing, 3), "score_kind": SCORE_KIND_MULTI},
        {"label": "speech", "score": round(speech, 3), "score_kind": SCORE_KIND_MULTI},
        {"label": "breathy", "score": round(breathy, 3), "score_kind": SCORE_KIND_MULTI},
        {"label": "rap", "score": round(rap, 3), "score_kind": SCORE_KIND_MULTI},
    ]
    candidates.sort(key=lambda item: -item["score"])
    return {"features": features, "candidates": candidates, "reason": None}


# {
#   "責務": "detect_mixed_regions: 窓ラベル列から区間内の歌唱・会話の混在と途中変化を検出する",
#   "処理": [
#     "silenceを除いた窓のラベル列でspeechとsingingの切替位置を求める",
#     "両方を含む連続区間をmixed、切替の向きをtransitionとして返す",
#     "歌唱が短い区間はshort_singingとして印を付ける"
#   ],
#   "引数": ["windows: classify_windowsの戻り値(start_sec, end_sec, label)"],
#   "戻り値": ["regions: start_sec, end_sec, kind(mixed/short_singing), transitions の一覧"],
#   "エラー": ["なし。空入力は空リスト"]
# }
def detect_mixed_regions(windows: Sequence[dict]) -> list[dict]:
    active = [w for w in windows if w["label"] in ("speech", "singing", "ambiguous")]
    regions: list[dict] = []
    if not active:
        return regions

    # 区間 = silenceで途切れない連続窓。
    groups: list[list[dict]] = []
    previous = None
    for window in windows:
        if window["label"] == "silence":
            previous = None
            continue
        if previous is None:
            groups.append([])
        groups[-1].append(window)
        previous = window

    for group in groups:
        labels = [w["label"] for w in group if w["label"] != "ambiguous"]
        collapsed: list[str] = []
        for label in labels:
            if not collapsed or collapsed[-1] != label:
                collapsed.append(label)
        if "speech" in collapsed and "singing" in collapsed:
            transitions = [f"{a}->{b}" for a, b in zip(collapsed, collapsed[1:])]
            regions.append(
                {
                    "start_sec": group[0]["start_sec"],
                    "end_sec": group[-1]["end_sec"],
                    "kind": "mixed",
                    "transitions": transitions,
                }
            )
        elif collapsed == ["singing"]:
            span = group[-1]["end_sec"] - group[0]["start_sec"]
            if span < SHORT_SINGING_SECONDS:
                regions.append(
                    {
                        "start_sec": group[0]["start_sec"],
                        "end_sec": group[-1]["end_sec"],
                        "kind": "short_singing",
                        "transitions": [],
                    }
                )
    return regions


# {
#   "責務": "reconcile_candidates: 規則ベースのbaselineと多特徴候補・混在区間を照合し最終のcontent_typeを決める",
#   "処理": [
#     "ユーザーoverrideがあればそれを最優先し、user_overridden=Trueにする",
#     "混在区間があればmixed、多特徴の上位候補がbaselineと食い違えばambiguousにする",
#     "多特徴が使えない(model未対応など)場合はbaselineを維持しunsupportedの理由を残す",
#     "baselineのスコアは書き換えず、score_kindを併記する"
#   ],
#   "引数": [
#     "baseline: content_classification.pyの1件の結果(content_type, confidence等)",
#     "multi: multi_feature_candidatesの戻り値、未対応ならNone",
#     "regions: detect_mixed_regionsの戻り値",
#     "override: 利用者指定のcontent_type、無ければNone"
#   ],
#   "戻り値": ["content_type, confidence, user_overridden, score_kind, reasons を持つ辞書"],
#   "エラー": ["なし"]
# }
def reconcile_candidates(
    baseline: dict,
    multi: dict | None,
    regions: Sequence[dict],
    override: str | None = None,
) -> dict:
    base_type = baseline["content_type"]
    base_conf = float(baseline.get("confidence", 0.0))
    reasons: list[str] = []

    if override:
        return {
            "content_type": override,
            "confidence": 1.0,
            "user_overridden": True,
            "score_kind": "user_override",
            "reasons": ["利用者の指定を採用(分類結果は強制正解にせず後段のみ再処理)"],
        }

    if not multi or not multi.get("candidates"):
        reason = (multi or {}).get("reason") or "多特徴の分類器が未対応のためbaselineを維持"
        return {
            "content_type": base_type,
            "confidence": base_conf,
            "user_overridden": False,
            "score_kind": SCORE_KIND_RULE,
            "reasons": [reason],
        }

    if any(r["kind"] == "mixed" for r in regions):
        return {
            "content_type": "mixed",
            "confidence": round(base_conf, 3),
            "user_overridden": False,
            "score_kind": SCORE_KIND_MULTI,
            "reasons": ["区間内で会話と歌唱が切り替わる"],
        }

    top = multi["candidates"][0]
    second = multi["candidates"][1] if len(multi["candidates"]) > 1 else None
    margin = top["score"] - (second["score"] if second else 0.0)
    if top["label"] in ("breathy", "rap"):
        reasons.append(f"{top['label']}候補が最上位のためambiguousとして残す")
        return _ambiguous(base_conf, reasons)
    if base_type in ("speech", "singing") and top["label"] != base_type:
        reasons.append(f"baseline={base_type}と多特徴={top['label']}が食い違う")
        return _ambiguous(base_conf, reasons)
    if margin < 0.1:
        reasons.append("多特徴の上位候補の差が小さい")
        return _ambiguous(base_conf, reasons)

    short = any(r["kind"] == "short_singing" for r in regions)
    if short and base_type == "singing":
        reasons.append("短い歌唱のためambiguousとして残す")
        return _ambiguous(base_conf, reasons)

    return {
        "content_type": base_type,
        "confidence": base_conf,
        "user_overridden": False,
        "score_kind": SCORE_KIND_MULTI,
        "reasons": ["baselineと多特徴が一致"],
    }


# {
#   "責務": "_ambiguous: ambiguous結果の辞書を作る(確認必須にはしない)",
#   "引数": ["confidence: baselineの信頼度", "reasons: 理由の一覧"],
#   "戻り値": ["reconcile_candidatesと同じ形の辞書"]
# }
def _ambiguous(confidence: float, reasons: list[str]) -> dict:
    return {
        "content_type": "ambiguous",
        "confidence": round(min(confidence, 0.5), 3),
        "user_overridden": False,
        "score_kind": SCORE_KIND_MULTI,
        "reasons": reasons,
    }


# {
#   "責務": "_held_frames: 半音差が小さいまま一定時間続く有声フレームの数を数える",
#   "引数": ["voiced: F0またはNoneの列", "hop_sec: フレーム間隔"],
#   "戻り値": ["保持音に含まれるフレーム数"]
# }
def _held_frames(voiced: Sequence[float | None], hop_sec: float) -> int:
    min_frames = max(2, math.ceil(HOLD_MIN_SECONDS / hop_sec))
    total = 0
    run: list[float] = []

    def flush() -> int:
        return len(run) if len(run) >= min_frames else 0

    for f in voiced:
        if f is None:
            total += flush()
            run = []
            continue
        if run and abs(12 * math.log2(f / run[0])) > HOLD_TOLERANCE_SEMITONES:
            total += flush()
            run = []
        run.append(f)
    total += flush()
    return total


# {
#   "責務": "_semitone_spread: F0の中央値に対する半音差の標準偏差を求める",
#   "引数": ["values: 有声F0の列"],
#   "戻り値": ["半音単位の標準偏差。空なら0.0"]
# }
def _semitone_spread(values: Sequence[float]) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    median = ordered[len(ordered) // 2]
    semis = [12 * math.log2(v / median) for v in values]
    mean = sum(semis) / len(semis)
    return math.sqrt(sum((s - mean) ** 2 for s in semis) / len(semis))


# {
#   "責務": "_clamp: 値を0.0〜1.0へ丸める",
#   "引数": ["value: 値"],
#   "戻り値": ["丸めた値"]
# }
def _clamp(value: float) -> float:
    return max(0.0, min(1.0, float(value)))

"""区間の話者を複数窓の埋め込みから推定し、確定・レビュー候補・スコアの意味を分けて返す。

1区間を重複窓に分けて窓ごとに埋め込みを取り、区間の代表ベクトルで平均連結クラスタを作る。
二人の重なりが疑われる区間と低情報区間は話者へ確定せず review_candidates に回す。
スコアはcos類似度を0〜1へclampした値であり正解確率ではない(score_kind / calibration_status で明示する)。
閾値はすべて暫定値であり、Q00の話者正解での校正は行っていない。
音声読込とモデルは遅延importし、合成ベクトルだけでも純粋な計算部を検証できるようにしている。
"""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

# 話者embeddingの入力サンプルレート。
SAMPLE_RATE = 16000
# 埋め込みを取る窓の長さと移動幅（秒）。
WINDOW_SEC = 1.5
HOP_SEC = 0.75
# これ未満の区間は埋め込みが不安定なので低情報としてレビュー候補にする（秒）。
MIN_RELIABLE_SEC = 1.0
# 平均連結の打ち切り距離（cos距離）。暫定値。
CLUSTER_DISTANCE_THRESHOLD = 0.30
# 最も近い他の話者中心との差がこれ未満なら僅差として確定しない。暫定値。
MIN_CLUSTER_MARGIN = 0.02
# 区間内の窓同士のcos距離の最大値がこれ以上なら二人の重なりが疑われる。暫定値。
OVERLAP_WINDOW_DISTANCE = 0.50
# 同点とみなす距離差の許容値。
TIE_EPSILON = 1e-6
# 代表区間として残す数。
REPRESENTATIVE_LIMIT = 3
# 話者encoderへ渡す最短サンプル数（1秒）。これより短い窓は0で埋める。
MIN_EMBED_SAMPLES = SAMPLE_RATE

SCORE_KIND = "cosine_similarity_clamped"
CALIBRATION_STATUS = "uncalibrated"


@dataclass(frozen=True)
class DomainThresholds:
    """話し声・歌唱などドメイン別の話者判定閾値(暫定値)。"""

    name: str
    cluster_distance_threshold: float
    min_cluster_margin: float
    overlap_window_distance: float
    change_point_distance: float


DOMAIN_PROFILES: dict[str, DomainThresholds] = {
    "default": DomainThresholds(
        name="default",
        cluster_distance_threshold=CLUSTER_DISTANCE_THRESHOLD,
        min_cluster_margin=MIN_CLUSTER_MARGIN,
        overlap_window_distance=OVERLAP_WINDOW_DISTANCE,
        change_point_distance=0.45,
    ),
    "speech": DomainThresholds(
        name="speech",
        cluster_distance_threshold=0.28,
        min_cluster_margin=0.03,
        overlap_window_distance=0.48,
        change_point_distance=0.42,
    ),
    "singing": DomainThresholds(
        name="singing",
        cluster_distance_threshold=0.38,
        min_cluster_margin=0.02,
        overlap_window_distance=0.60,
        change_point_distance=0.55,
    ),
}


def resolve_domain_thresholds(
    domain: str | None = None,
    thresholds: DomainThresholds | None = None,
) -> DomainThresholds:
    """ドメイン名または明示設定から閾値プロファイルを解決する。"""
    if thresholds is not None:
        return thresholds
    if domain is None:
        return DOMAIN_PROFILES["default"]
    if domain not in DOMAIN_PROFILES:
        raise ValueError(f"未対応の話者ドメインです: {domain}")
    return DOMAIN_PROFILES[domain]


def detect_speaker_change_points(
    windows: Sequence[WindowEmbedding],
    threshold: float = 0.45,
) -> list[dict[str, object]]:
    """連続窓のcos距離が閾値以上の箇所を話者交代候補時刻として返す。"""
    points: list[dict[str, object]] = []
    for index in range(1, len(windows)):
        prev_vec = _normalize(windows[index - 1].vector)
        curr_vec = _normalize(windows[index].vector)
        distance = _cosine_distance(prev_vec, curr_vec)
        if distance >= threshold:
            midpoint = (windows[index - 1].end_sec + windows[index].start_sec) / 2.0
            points.append(
                {
                    "window_index": index,
                    "time_sec": round(midpoint, 6),
                    "distance": round(distance, 6),
                }
            )
    return points


@dataclass(frozen=True)
class WindowEmbedding:
    # {
    #   "責務": "WindowEmbedding: 1つの重複窓の時刻と正規化済みの話者埋め込みを保持する",
    #   "フィールド": ["start_sec/end_sec: 区間内の窓の開始・終了(秒)", "vector: 正規化済みの埋め込み"],
    #   "副作用": "なし(不変)"
    # }

    start_sec: float
    end_sec: float
    vector: np.ndarray


@dataclass(frozen=True)
class SegmentWindows:
    # {
    #   "責務": "SegmentWindows: 1区間の長さと、その区間の全窓の埋め込みをまとめて保持する",
    #   "フィールド": ["segment_id: 区間ID", "duration_sec: 区間長(秒)", "windows: WindowEmbeddingの列"],
    #   "副作用": "なし(不変)"
    # }

    segment_id: str
    duration_sec: float
    windows: tuple[WindowEmbedding, ...]


@dataclass(frozen=True)
class MembershipDecision:
    # {
    #   "責務": "MembershipDecision: 区間を話者へ確定するか、レビュー候補へ回すかの判定結果を保持する",
    #   "フィールド": [
    #     "kind: assigned または review",
    #     "reasons: review時の理由コードの列",
    #     "cluster_margin: 最も近い他話者中心との距離差。他話者がいなければNone",
    #     "own_distance: 自分の話者中心へのcos距離"
    #   ],
    #   "副作用": "なし(不変)"
    # }

    kind: str
    reasons: tuple[str, ...]
    cluster_margin: float | None
    own_distance: float


# {
#   "責務": "_normalize: ベクトルを単位長にする。零ベクトルはそのまま返す",
#   "処理": ["L2ノルムを求め、0より大きければ割る"],
#   "引数": ["vector: 任意次元のベクトル"],
#   "戻り値": ["単位長のfloat32ベクトル(零ベクトルは変更なし)"],
#   "副作用": "なし"
# }
def _normalize(vector: np.ndarray) -> np.ndarray:
    array = np.asarray(vector, dtype=np.float32)
    norm = float(np.linalg.norm(array))
    if norm > 0:
        return array / norm
    return array


# {
#   "責務": "cosine_distance_matrix: 行ベクトルどうしのcos距離行列を作る",
#   "処理": ["行を正規化し、1 - 内積を0〜2に収める"],
#   "引数": ["matrix: (n, d)の行列"],
#   "戻り値": ["(n, n)のcos距離行列(対角は0)"],
#   "副作用": "なし"
# }
def cosine_distance_matrix(matrix: np.ndarray) -> np.ndarray:
    rows = np.stack([_normalize(row) for row in matrix])
    distance = 1.0 - rows @ rows.T
    return np.clip(distance, 0.0, 2.0)


# {
#   "責務": "_cosine_distance: 2つのベクトルのcos距離を求める",
#   "処理": ["両方を正規化し、1 - 内積を0〜2に収める"],
#   "引数": ["a: ベクトル", "b: ベクトル"],
#   "戻り値": ["cos距離(0〜2)"],
#   "副作用": "なし"
# }
def _cosine_distance(a: np.ndarray, b: np.ndarray) -> float:
    value = 1.0 - float(np.dot(_normalize(a), _normalize(b)))
    return min(2.0, max(0.0, value))


# {
#   "責務": "plan_windows: 区間長から重複窓の(開始, 終了)秒の列を決める",
#   "処理": [
#     "無効な長さなら空を返す",
#     "WINDOW_SECより短ければ区間全体を1窓にする",
#     "HOP_SECずつずらし、WINDOW_SEC全体が収まる窓を並べる",
#     "末尾が区間の終わりに届かなければ、末尾に収まる窓を1つ足す"
#   ],
#   "引数": ["duration_sec: 区間長(秒)"],
#   "戻り値": ["(開始秒, 終了秒)のlist"],
#   "副作用": "なし"
# }
def plan_windows(duration_sec: float) -> list[tuple[float, float]]:
    if not math.isfinite(duration_sec) or duration_sec <= 0:
        return []
    if duration_sec <= WINDOW_SEC:
        return [(0.0, float(duration_sec))]
    windows: list[tuple[float, float]] = []
    start = 0.0
    while start + WINDOW_SEC <= duration_sec + 1e-9:
        windows.append((round(start, 6), round(start + WINDOW_SEC, 6)))
        start += HOP_SEC
    if windows[-1][1] < duration_sec - 1e-9:
        windows.append((round(duration_sec - WINDOW_SEC, 6), round(duration_sec, 6)))
    return windows


# {
#   "責務": "cluster_average_linkage: 行ベクトルをcos距離の平均連結で話者候補にまとめる",
#   "処理": [
#     "各行を1クラスタにし、距離行列を作る",
#     "最も近い2クラスタの平均距離が閾値以下の間だけ併合する",
#     "併合後の距離は重み付き平均で更新する",
#     "ラベルは各クラスタの最小インデックスの順に0から振る"
#   ],
#   "引数": ["matrix: (n, d)の区間代表ベクトル", "threshold: 併合を止めるcos距離"],
#   "戻り値": ["各行のラベル(int32)。決定的な順序"],
#   "副作用": "なし"
# }
def cluster_average_linkage(matrix: np.ndarray, threshold: float) -> np.ndarray:
    count = int(matrix.shape[0])
    if count <= 1:
        return np.zeros(count, dtype=np.int32)
    distance = cosine_distance_matrix(matrix)
    np.fill_diagonal(distance, np.inf)
    members: dict[int, list[int]] = {index: [index] for index in range(count)}
    active = list(range(count))
    while len(active) > 1:
        sub = distance[np.ix_(active, active)]
        flat = int(np.argmin(sub))
        row, col = divmod(flat, len(active))
        if sub[row, col] > threshold:
            break
        i, j = sorted((active[row], active[col]))
        size_i, size_j = len(members[i]), len(members[j])
        merged = (size_i * distance[i] + size_j * distance[j]) / (size_i + size_j)
        distance[i, :] = merged
        distance[:, i] = merged
        distance[i, i] = np.inf
        distance[j, :] = np.inf
        distance[:, j] = np.inf
        members[i].extend(members.pop(j))
        active.remove(j)
    labels = np.zeros(count, dtype=np.int32)
    ordered = sorted(active, key=lambda root: min(members[root]))
    for label, root in enumerate(ordered):
        for index in members[root]:
            labels[index] = label
    return labels


# {
#   "責務": "decide_membership: 1区間を話者中心へ確定するか、レビュー候補へ回すかを判定する",
#   "処理": [
#     "自分の話者中心までのcos距離を求める",
#     "他の話者中心が無ければ確定する(marginなし)",
#     "最も近い他の中心との距離差を求める",
#     "差が0に近ければ同点としてレビュー、負なら最近傍でない理由でレビュー",
#     "差が暫定の許容値未満なら僅差としてレビュー、それ以外は確定する"
#   ],
#   "引数": [
#     "vector: 区間の代表ベクトル",
#     "own_label: 所属しているクラスタのラベル",
#     "centroids: ラベルから話者中心ベクトルへの辞書",
#     "own_centroid: 区間自身を除いた所属話者中心。省略時はcentroids[own_label]を使う"
#   ],
#   "戻り値": ["MembershipDecision"],
#   "副作用": "なし"
# }
def decide_membership(
    vector: np.ndarray,
    own_label: int,
    centroids: dict[int, np.ndarray],
    own_centroid: np.ndarray | None = None,
    min_cluster_margin: float = MIN_CLUSTER_MARGIN,
) -> MembershipDecision:
    base = centroids[own_label] if own_centroid is None else own_centroid
    own_distance = _cosine_distance(vector, base)
    others = [
        _cosine_distance(vector, centroid)
        for label, centroid in centroids.items()
        if label != own_label
    ]
    if not others:
        return MembershipDecision("assigned", (), None, own_distance)
    margin = min(others) - own_distance
    if abs(margin) <= TIE_EPSILON:
        return MembershipDecision("review", ("tied_score",), margin, own_distance)
    if margin < 0:
        return MembershipDecision("review", ("not_nearest_centroid",), margin, own_distance)
    if margin < min_cluster_margin:
        return MembershipDecision("review", ("small_margin",), margin, own_distance)
    return MembershipDecision("assigned", (), margin, own_distance)


# {
#   "責務": "analyze_segment_embeddings: 窓埋め込みの列から話者の確定結果とレビュー候補を作る",
#   "処理": [
#     "短すぎる・窓が無い区間を低情報としてレビュー候補にする",
#     "窓同士の最大cos距離が閾値以上の区間を二人の重なり疑いとしてレビュー候補にする",
#     "残りの区間の窓平均を代表ベクトルにし、平均連結でクラスタを作る",
#     "各区間を自分を除いた所属中心で所属判定し、確定したものだけ話者と割り当てにする",
#     "話者ごとに確定区間の長さ・代表区間・中心ベクトルを求める"
#   ],
#   "引数": ["segments: SegmentWindowsの列", "domain: 閾値プロファイル名(省略時は既定値)", "thresholds: 明示的な閾値プロファイル"],
#   "戻り値": [
#     "speakers / assignments / merge_history / excluded_segment_ids / review_candidates を持つdict",
#     "domainまたはthresholds指定時は domain と change_points も含む",
#     "assignmentsはscore_kind・calibration_status・cluster_margin・duration_secを持つ"
#   ],
#   "副作用": "なし"
# }
def analyze_segment_embeddings(
    segments: Sequence[SegmentWindows],
    *,
    domain: str | None = None,
    thresholds: DomainThresholds | None = None,
) -> dict:
    use_domain = domain is not None or thresholds is not None
    profile = resolve_domain_thresholds(domain=domain, thresholds=thresholds)
    review: dict[str, list[str]] = {}
    candidates: list[tuple[SegmentWindows, np.ndarray]] = []
    change_points: dict[str, list[dict[str, object]]] = {}

    for segment in segments:
        if not segment.windows or segment.duration_sec < MIN_RELIABLE_SEC:
            review[segment.segment_id] = ["low_information"]
            continue
        vectors = np.stack([_normalize(window.vector) for window in segment.windows])
        if use_domain:
            detected = detect_speaker_change_points(
                segment.windows, threshold=profile.change_point_distance
            )
            if detected:
                change_points[segment.segment_id] = detected
        if (
            len(vectors) >= 2
            and float(cosine_distance_matrix(vectors).max()) >= profile.overlap_window_distance
        ):
            reasons = ["overlap_suspected"]
            if use_domain and segment.segment_id in change_points:
                reasons.append("change_point_suspected")
            review[segment.segment_id] = reasons
            continue
        candidates.append((segment, _normalize(vectors.mean(axis=0))))

    if candidates:
        matrix = np.stack([vector for _, vector in candidates])
        labels = cluster_average_linkage(matrix, profile.cluster_distance_threshold)
    else:
        labels = np.zeros(0, dtype=np.int32)

    centroids: dict[int, np.ndarray] = {}
    for label in sorted(set(int(value) for value in labels)):
        members = matrix[labels == label]
        centroids[label] = _normalize(members.mean(axis=0))

    assigned: list[tuple[int, SegmentWindows, np.ndarray, MembershipDecision]] = []
    for index, (segment, vector) in enumerate(candidates):
        label = int(labels[index])
        # 区間自身を所属中心に含めると自己一致で同点が見えなくなるため、自分を除いた中心で判定する。
        peers = [k for k in range(len(candidates)) if k != index and int(labels[k]) == label]
        own_centroid = _normalize(matrix[peers].mean(axis=0)) if peers else None
        decision = decide_membership(
            vector,
            label,
            centroids,
            own_centroid,
            min_cluster_margin=profile.min_cluster_margin,
        )
        if decision.kind == "assigned":
            assigned.append((label, segment, vector, decision))
        else:
            review[segment.segment_id] = list(decision.reasons)

    speakers, assignments = _build_speakers(assigned, centroids)

    review_candidates = [
        {"segment_id": segment_id, "reasons": reasons} for segment_id, reasons in review.items()
    ]
    result: dict[str, object] = {
        "speakers": speakers,
        "assignments": assignments,
        "merge_history": [],
        "excluded_segment_ids": [],
        "review_candidates": review_candidates,
    }
    if use_domain:
        result["domain"] = profile.name
        result["change_points"] = change_points
    return result


# {
#   "責務": "_build_speakers: 確定した区間から話者一覧と割り当て一覧を組み立てる",
#   "処理": [
#     "ラベルごとに話者IDを振り、確定区間の長さを合計する",
#     "確定区間の平均から話者中心を求め、近い順に代表区間を選ぶ",
#     "割り当てにconfidence(1-cos距離のclamp)とスコアの意味を入れる"
#   ],
#   "引数": ["assigned: (ラベル, 区間, 代表ベクトル, 判定)の列", "centroids: 判定時のラベルと中心の辞書"],
#   "戻り値": ["(speakers, assignments)のlist"],
#   "副作用": "なし"
# }
def _build_speakers(
    assigned: list[tuple[int, SegmentWindows, np.ndarray, MembershipDecision]],
    centroids: dict[int, np.ndarray],
) -> tuple[list[dict], list[dict]]:
    speakers: list[dict] = []
    assignments: list[dict] = []
    for label in sorted({item[0] for item in assigned}):
        rows = [item for item in assigned if item[0] == label]
        vectors = np.stack([item[2] for item in rows])
        centroid = _normalize(vectors.mean(axis=0))
        speaker_id = f"spk_{label + 1:02d}"
        distances = [_cosine_distance(item[2], centroid) for item in rows]
        order = sorted(range(len(rows)), key=lambda k: (distances[k], rows[k][1].segment_id))
        representatives = [rows[k][1].segment_id for k in order[:REPRESENTATIVE_LIMIT]]
        total = float(sum(item[1].duration_sec for item in rows))
        speakers.append(
            {
                "speaker_id": speaker_id,
                "display_name": f"話者 {label + 1}",
                "representative_segment_ids": representatives,
                "total_duration_sec": total,
                "usable_duration_sec": total,
                "embedding_centroid": centroid.astype(float).tolist(),
                "merged_from": [],
                "user_selected": False,
            }
        )
        for _, segment, _, decision in rows:
            assignments.append(
                {
                    "segment_id": segment.segment_id,
                    "speaker_id": speaker_id,
                    "confidence": max(0.0, min(1.0, 1.0 - decision.own_distance)),
                    "score_kind": SCORE_KIND,
                    "calibration_status": CALIBRATION_STATUS,
                    "cluster_margin": decision.cluster_margin,
                    "duration_sec": float(segment.duration_sec),
                }
            )
    return speakers, assignments


# {
#   "責務": "apply_manual_overrides: 手動の話者除外・同一話者指定を再クラスタ結果へ重ねて、再解析で消えないようにする",
#   "処理": [
#     "excluded_segment_idsの区間を割り当て・レビュー候補から外し、excluded_segment_idsへ残す",
#     "same_speaker_groupsの各群を、群内で最も長く確定した話者へ寄せ、merge_historyへ記録する",
#     "寄せた割り当てにはuser_selected=Trueを付け、旧割り当ての観測値(confidence等)は保持する",
#     "どの区間も持たなくなった話者は除く"
#   ],
#   "引数": [
#     "result: analyze_segment_embeddingsの結果dict",
#     "overrides: excluded_segment_ids(区間IDの列)とsame_speaker_groups(区間IDの列の列)を持つdict。Noneまたは旧schemaで項目が無ければ何もしない"
#   ],
#   "戻り値": ["手動指定を反映した新しいdict(入力は変更しない)"],
#   "副作用": "なし"
# }
def apply_manual_overrides(result: dict, overrides: dict | None) -> dict:
    if not overrides:
        return result
    excluded = [str(v) for v in overrides.get("excluded_segment_ids") or []]
    groups = [[str(v) for v in g] for g in overrides.get("same_speaker_groups") or []]
    excluded_set = set(excluded)
    assignments = [dict(a) for a in result["assignments"] if a["segment_id"] not in excluded_set]
    review = [r for r in result["review_candidates"] if r["segment_id"] not in excluded_set]
    merge_history = list(result.get("merge_history") or [])
    for group in groups:
        members = [a for a in assignments if a["segment_id"] in group]
        if len({a["speaker_id"] for a in members}) < 2:
            continue
        totals: dict[str, float] = {}
        for a in members:
            totals[a["speaker_id"]] = totals.get(a["speaker_id"], 0.0) + a["duration_sec"]
        # 同じ長さなら話者IDの小さい方を採る(決定的にする)。
        target = sorted(totals, key=lambda k: (-totals[k], k))[0]
        merged_from = sorted(k for k in totals if k != target)
        for a in members:
            a["speaker_id"] = target
            a["user_selected"] = True
        # C#のSpeakerMergeRecordと同じキーで残す。
        merge_history.append(
            {
                "target_speaker_id": target,
                "source_speaker_ids": merged_from,
                "merged_segment_ids": sorted(a["segment_id"] for a in members),
                "kind": "user_same_speaker",
            }
        )
    kept_ids = {a["speaker_id"] for a in assignments}
    speakers = []
    for speaker in result["speakers"]:
        if speaker["speaker_id"] not in kept_ids:
            continue
        rows = [a for a in assignments if a["speaker_id"] == speaker["speaker_id"]]
        total = float(sum(a["duration_sec"] for a in rows))
        updated = dict(speaker)
        updated["total_duration_sec"] = total
        updated["usable_duration_sec"] = total
        updated["merged_from"] = sorted(
            {
                k
                for m in merge_history
                if m["target_speaker_id"] == speaker["speaker_id"]
                for k in m["source_speaker_ids"]
            }
        )
        updated["user_selected"] = any(a.get("user_selected") for a in rows)
        speakers.append(updated)
    previous = [str(v) for v in result.get("excluded_segment_ids") or []]
    return {
        **result,
        "speakers": speakers,
        "assignments": assignments,
        "review_candidates": review,
        "merge_history": merge_history,
        "excluded_segment_ids": sorted(set(previous) | excluded_set),
    }


# {
#   "責務": "compare_encoder_scores: 複数encoderの区間別scoreをモデル別に残し、不一致を判定する(平均しない)",
#   "処理": [
#     "モデル名ごとのscoreをそのまま保存する",
#     "同一区間でscoreの最大差がdisagreement_threshold以上なら不一致としてレビュー候補にする"
#   ],
#   "引数": [
#     "scores_by_model: モデル名から(区間ID→score)への辞書",
#     "disagreement_threshold: 不一致とみなす最大差。暫定値"
#   ],
#   "戻り値": ["区間IDごとのper_model(モデル別score)・max_gap・disagreementを持つdict"],
#   "副作用": "なし"
# }
def compare_encoder_scores(
    scores_by_model: dict[str, dict[str, float]],
    disagreement_threshold: float = 0.20,
) -> dict[str, dict]:
    segment_ids = sorted({sid for scores in scores_by_model.values() for sid in scores})
    out: dict[str, dict] = {}
    for sid in segment_ids:
        per_model = {m: float(s[sid]) for m, s in scores_by_model.items() if sid in s}
        gap = max(per_model.values()) - min(per_model.values()) if len(per_model) > 1 else 0.0
        out[sid] = {
            "per_model": per_model,
            "max_gap": gap,
            "disagreement": len(per_model) > 1 and gap >= disagreement_threshold,
        }
    return out


# {
#   "責務": "_load_mono_16k: 音声ファイルを16kHzのモノラルfloat32配列として読む(遅延import)",
#   "処理": [
#     "torchaudioで読み、2chは平均してモノラルにする",
#     "16kHzでなければ再サンプリングする"
#   ],
#   "引数": ["audio_path: 音声ファイルのパス"],
#   "戻り値": ["16kHzモノラルのfloat32配列"],
#   "副作用": "音声ファイルを読む"
# }
def _load_mono_16k(audio_path: str) -> np.ndarray:
    import torch
    import torchaudio

    waveform, sample_rate = torchaudio.load(audio_path)
    if waveform.ndim == 2:
        waveform = waveform.mean(dim=0, keepdim=True)
    if sample_rate != SAMPLE_RATE:
        waveform = torchaudio.functional.resample(waveform, sample_rate, SAMPLE_RATE)
    return waveform.reshape(-1).to(torch.float32).cpu().numpy()


# {
#   "責務": "_embed_waveform: 1つの窓のサンプルから話者埋め込みを取る(遅延import・モデル読込あり)",
#   "処理": [
#     "1秒未満なら0で埋める",
#     "話者encoderへ渡して埋め込みを取り出す"
#   ],
#   "引数": ["samples: 16kHzモノラルの窓サンプル"],
#   "戻り値": ["埋め込みベクトル(float32、正規化前)"],
#   "副作用": "初回のみ話者encoderを読み込む(_get_classifier)"
# }
def _embed_waveform(samples: np.ndarray) -> np.ndarray:
    import torch

    classifier = _get_classifier()
    if samples.shape[0] < MIN_EMBED_SAMPLES:
        samples = np.pad(samples, (0, MIN_EMBED_SAMPLES - samples.shape[0]))
    tensor = torch.from_numpy(np.ascontiguousarray(samples, dtype=np.float32)).unsqueeze(0)
    with torch.inference_mode():
        embedding = classifier.encode_batch(tensor)
    return embedding.squeeze().detach().cpu().numpy().astype(np.float32)


_classifier = None


# {
#   "責務": "_get_classifier: 話者encoderを1度だけ読み込んで使い回す(遅延import)",
#   "処理": ["未読込なら実行デバイスを選び、SpeechBrainのEncoderClassifierを読む"],
#   "引数": [],
#   "戻り値": ["EncoderClassifier"],
#   "副作用": "初回のみモデルを読み込む(ネットワークからのダウンロードを含む場合がある)"
# }
def _get_classifier():
    global _classifier

    if _classifier is None:
        import torch
        from speechbrain.inference.speaker import EncoderClassifier

        device = "cuda" if torch.cuda.is_available() else "cpu"
        _classifier = EncoderClassifier.from_hparams(
            source="speechbrain/spkrec-ecapa-voxceleb",
            run_opts={"device": device},
        )
    return _classifier


# {
#   "責務": "analyze_speakers: workerのpayloadから区間を窓に分けて埋め込みを取り、話者解析の結果を返す",
#   "処理": [
#     "区間ごとに音声を読み、plan_windowsの窓を切り出して埋め込みを取る",
#     "analyze_segment_embeddingsで確定・レビュー候補を作る",
#     "stage_versionを結果へ入れる"
#   ],
#   "引数": [
#     "payload: stage_versionとsegments(segment_id, audio_path, duration_sec)を持つdict",
#     "loader: パスから16kHzモノラル配列を返す関数(テスト用の注入点。省略時は実音声を読む)",
#     "embedder: 窓の配列から埋め込みを返す関数(テスト用の注入点。省略時は話者encoderを使う)"
#   ],
#   "戻り値": ["analyze_segment_embeddingsの結果にstage_versionを加えたdict"],
#   "副作用": "省略時は音声の読込とモデル読込を行う"
# }
def analyze_speakers(
    payload: dict,
    *,
    loader: Callable[[str], np.ndarray] | None = None,
    embedder: Callable[[np.ndarray], np.ndarray] | None = None,
) -> dict:
    stage_version = str(payload["stage_version"])
    raw_segments = list(payload.get("segments") or [])
    load = loader or _load_mono_16k
    embed = embedder or _embed_waveform

    segments: list[SegmentWindows] = []
    for item in raw_segments:
        segment_id = str(item["segment_id"])
        duration = float(item["duration_sec"])
        samples = np.asarray(load(str(item["audio_path"])), dtype=np.float32).reshape(-1)
        windows: list[WindowEmbedding] = []
        for start, end in plan_windows(duration):
            chunk = samples[int(start * SAMPLE_RATE) : int(round(end * SAMPLE_RATE))]
            vector = _normalize(embed(chunk))
            windows.append(WindowEmbedding(start_sec=start, end_sec=end, vector=vector))
        segments.append(
            SegmentWindows(segment_id=segment_id, duration_sec=duration, windows=tuple(windows))
        )

    result = apply_manual_overrides(
        analyze_segment_embeddings(segments), payload.get("manual_overrides")
    )
    return {"stage_version": stage_version, **result}

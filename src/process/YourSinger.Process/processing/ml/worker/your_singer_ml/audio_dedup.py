"""CPU で動作する音声指紋・オフセット付き近似重複グラフ構築と評価(#286)。

gold_audio.py の envelope-zcr-corr 設計と互換な特徴量を使いつつ、
worker 側で再利用できるようオフセット秒・判定不能理由・連結成分グループIDを返す。
"""

from __future__ import annotations

import array
import math
import sys
import wave
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from itertools import accumulate, combinations
from operator import mul
from pathlib import Path

FINGERPRINT_VERSION = "envelope-zcr-corr-v2-offset"
HOP_SECONDS = 0.01
HOPS_PER_FRAME = 5
FRAME_SECONDS = HOP_SECONDS * HOPS_PER_FRAME
SILENCE_RANGE = 4.0
MINIMUM_OVERLAP_FRAMES = 40
SIMILARITY_THRESHOLD = 0.90
MINIMUM_DEVIATION = 1e-3


@dataclass(frozen=True)
class Fingerprint:
    """1 音声の指紋列と長さ。"""

    frames: tuple[tuple[float, float], ...]
    duration_seconds: float


@dataclass(frozen=True)
class MatchResult:
    """2 音声の指紋比較結果。"""

    score: float | None
    offset_seconds: float | None
    status: str  # "duplicate" | "distinct" | "unjudgeable"
    reason: str | None = None


@dataclass(frozen=True)
class DuplicateGraph:
    """連結成分グループと重複エッジ・判定不能ペア。"""

    groups: dict[str, list[str]]
    item_to_group: dict[str, str]
    edges: list[dict[str, object]]
    unjudgeable_pairs: list[dict[str, object]]


def _summarize_hop(block: Sequence[float], previous: float) -> tuple[float, int, int, int]:
    inside = sum((a < 0) != (b < 0) for a, b in zip(block, block[1:]))
    return sum(x * x for x in block), len(block), inside, int((previous < 0) != (block[0] < 0))


def _frames_from_hops(
    hops: Sequence[tuple[float, int, int, int]],
) -> tuple[tuple[float, float], ...]:
    raw: list[tuple[float, float]] = []
    for start in range(len(hops) - HOPS_PER_FRAME + 1):
        window = hops[start : start + HOPS_PER_FRAME]
        energy = math.log10(sum(x[0] for x in window) / sum(x[1] for x in window) + 1e-8)
        crossings = sum(x[2] + x[3] for x in window) - window[0][3]
        raw.append((energy, math.log10(crossings / FRAME_SECONDS + 1)))
    floor = max((x[0] for x in raw), default=0.0) - SILENCE_RANGE
    return tuple((energy, rate) if energy > floor else (floor, 0.0) for energy, rate in raw)


def fingerprint_samples(samples: Sequence[float], sample_rate: int) -> Fingerprint:
    """正規化済み(-1..1)モノラル標本列から指紋を作る。"""
    if sample_rate <= 0 or sample_rate * HOP_SECONDS < 1:
        raise ValueError("標本化周波数が低すぎます。")
    hops: list[tuple[float, int, int, int]] = []
    total = 0
    previous = 0.0
    while total < len(samples):
        size = round((len(hops) + 1) * sample_rate * HOP_SECONDS) - total
        if total + size > len(samples):
            break
        block = samples[total : total + size]
        total += size
        hops.append(_summarize_hop(block, previous))
        previous = block[-1]
    return Fingerprint(frames=_frames_from_hops(hops), duration_seconds=total / sample_rate)


def _mono_from_pcm16(raw: bytes, channels: int) -> list[float]:
    values = array.array("h", raw[: len(raw) - len(raw) % 2])
    if sys.byteorder == "big":
        values.byteswap()
    return [
        sum(values[i : i + channels]) / channels / 32768
        for i in range(0, len(values) - channels + 1, channels)
    ]


def _fingerprint_wav_numpy(path: Path) -> Fingerprint | None:
    """NumPy が利用可能な場合に PCM16 WAV の指紋をベクトル演算で高速計算する。"""
    try:
        import numpy as np
    except ImportError:
        return None

    with wave.open(str(path), "rb") as reader:
        if reader.getsampwidth() != 2:
            raise ValueError("評価用の音声は 16bit PCM の WAV にします。")
        channels, rate = reader.getnchannels(), reader.getframerate()
        if rate * HOP_SECONDS < 1:
            raise ValueError("標本化周波数が低すぎます。")
        raw = reader.readframes(reader.getnframes())

    usable_bytes = len(raw) - (len(raw) % (2 * channels))
    if usable_bytes == 0:
        return Fingerprint(frames=(), duration_seconds=0.0)
    data = np.frombuffer(raw, dtype="<i2", count=usable_bytes // 2)
    mono = data.reshape(-1, channels).mean(axis=1, dtype=np.float64) / 32768.0
    total = int(mono.shape[0])

    # 全 hop の境界を純 Python 版と同じ規則でまとめて決める
    hop_count = int(total / (rate * HOP_SECONDS))
    while hop_count > 0 and round(hop_count * rate * HOP_SECONDS) > total:
        hop_count -= 1
    while round((hop_count + 1) * rate * HOP_SECONDS) <= total:
        hop_count += 1

    if hop_count <= 0:
        return Fingerprint(frames=(), duration_seconds=total / rate)

    ends = np.array([round((k + 1) * rate * HOP_SECONDS) for k in range(hop_count)], dtype=np.int64)
    starts = np.concatenate(([0], ends[:-1]))
    lengths = ends - starts

    squares = np.concatenate(([0.0], np.cumsum(mono * mono)))
    energy_sums = squares[ends] - squares[starts]

    neg = mono < 0.0
    if total > 1:
        transitions = np.concatenate(([neg[0]], neg[1:] != neg[:-1]))
    else:
        transitions = np.array([neg[0]], dtype=bool)
    trans_cum = np.concatenate(([0], np.cumsum(transitions, dtype=np.int64)))
    # 各 hop の「境界反転数」= starts[k] での反転、「hop 内反転数」= starts[k]+1..ends[k]-1 の反転
    boundary_cross = transitions[starts].astype(np.int64)
    inside_cross = (trans_cum[ends] - trans_cum[starts]) - boundary_cross

    hops = [
        (float(energy_sums[k]), int(lengths[k]), int(inside_cross[k]), int(boundary_cross[k]))
        for k in range(hop_count)
    ]
    return Fingerprint(frames=_frames_from_hops(hops), duration_seconds=total / rate)


def fingerprint_wav(path: Path) -> Fingerprint:
    """16bit PCM WAV から指紋を作る(NumPy 利用可ならベクトル演算で高速化)。"""
    try:
        fast = _fingerprint_wav_numpy(path)
        if fast is not None:
            return fast
        with wave.open(str(path), "rb") as reader:
            if reader.getsampwidth() != 2:
                raise ValueError("評価用の音声は 16bit PCM の WAV にします。")
            channels, rate = reader.getnchannels(), reader.getframerate()
            if rate * HOP_SECONDS < 1:
                raise ValueError("標本化周波数が低すぎます。")
            hops: list[tuple[float, int, int, int]] = []
            total = 0
            previous = 0.0
            while True:
                size = round((len(hops) + 1) * rate * HOP_SECONDS) - total
                block = _mono_from_pcm16(reader.readframes(size), channels)
                total += len(block)
                if len(block) < size:
                    break
                hops.append(_summarize_hop(block, previous))
                previous = block[-1]
    except (wave.Error, EOFError) as error:
        raise ValueError("WAV として読めません。") from error
    return Fingerprint(frames=_frames_from_hops(hops), duration_seconds=total / rate)


def _correlations(short: Sequence[float], long: Sequence[float]) -> list[float | None]:
    size = len(short)
    mean = sum(short) / size
    centered = [x - mean for x in short]
    power = sum(x * x for x in centered)
    totals = list(accumulate(long, initial=0.0))
    squares = list(accumulate((x * x for x in long), initial=0.0))
    floor = size * MINIMUM_DEVIATION**2
    scores: list[float | None] = []
    for offset in range(len(long) - size + 1):
        total = totals[offset + size] - totals[offset]
        window = squares[offset + size] - squares[offset] - total * total / size
        if power < floor or window < floor:
            scores.append(None)
            continue
        dot = sum(map(mul, centered, long[offset : offset + size]))
        scores.append(dot / math.sqrt(power * window))
    return scores


def match_fingerprints(
    first: Fingerprint | Sequence[tuple[float, float]],
    second: Fingerprint | Sequence[tuple[float, float]],
    threshold: float = SIMILARITY_THRESHOLD,
) -> MatchResult:
    """2 つの指紋を 10 ms 単位でずらして比較し、最大一致度とオフセット秒を返す。

    offset_seconds は「second 内で first が現れる開始時刻(負なら first 内での second の開始時刻)」。
    """
    seq_a = first.frames if isinstance(first, Fingerprint) else first
    seq_b = second.frames if isinstance(second, Fingerprint) else second
    a_is_short = len(seq_a) <= len(seq_b)
    short, long = (seq_a, seq_b) if a_is_short else (seq_b, seq_a)
    probe = short[::HOPS_PER_FRAME]
    if len(probe) < MINIMUM_OVERLAP_FRAMES:
        return MatchResult(
            score=None, offset_seconds=None, status="unjudgeable", reason="too_short"
        )

    best_score: float | None = None
    best_hop_offset: int | None = None
    for phase in range(HOPS_PER_FRAME):
        target = long[phase::HOPS_PER_FRAME]
        part = probe[: len(target)]
        if len(part) < MINIMUM_OVERLAP_FRAMES:
            continue
        axes = [_correlations([x[i] for x in part], [x[i] for x in target]) for i in (0, 1)]
        for idx, scores in enumerate(zip(*axes)):
            usable = [x for x in scores if x is not None]
            if not usable:
                continue
            value = min(usable)
            if best_score is None or value > best_score:
                best_score = value
                best_hop_offset = phase + idx * HOPS_PER_FRAME

    if best_score is None or best_hop_offset is None:
        return MatchResult(
            score=None, offset_seconds=None, status="unjudgeable", reason="low_variance"
        )
    signed_offset = best_hop_offset * HOP_SECONDS * (1.0 if a_is_short else -1.0)
    status = "duplicate" if best_score >= threshold else "distinct"
    return MatchResult(score=best_score, offset_seconds=round(signed_offset, 4), status=status)


def build_duplicate_graph(
    fingerprints: Mapping[str, Fingerprint | Sequence[tuple[float, float]]],
    threshold: float = SIMILARITY_THRESHOLD,
) -> DuplicateGraph:
    """全ペア比較と Union-Find により近似重複の連結成分グループを構築する。"""
    ids = sorted(fingerprints)
    parent = {item_id: item_id for item_id in ids}

    def find(key: str) -> str:
        while parent[key] != key:
            parent[key] = parent[parent[key]]
            key = parent[key]
        return key

    edges: list[dict[str, object]] = []
    unjudgeable: list[dict[str, object]] = []
    for left, right in combinations(ids, 2):
        result = match_fingerprints(fingerprints[left], fingerprints[right], threshold=threshold)
        if result.status == "unjudgeable":
            unjudgeable.append({"a": left, "b": right, "reason": result.reason})
        elif result.status == "duplicate":
            edges.append(
                {
                    "a": left,
                    "b": right,
                    "score": result.score,
                    "offset_seconds": result.offset_seconds,
                }
            )
            ra, rb = find(left), find(right)
            if ra != rb:
                if ra < rb:
                    parent[rb] = ra
                else:
                    parent[ra] = rb

    components: dict[str, list[str]] = {}
    for item_id in ids:
        components.setdefault(find(item_id), []).append(item_id)

    groups: dict[str, list[str]] = {}
    item_to_group: dict[str, str] = {}
    for idx, root in enumerate(sorted(components), start=1):
        group_id = f"dup_group_{idx:04d}"
        members = sorted(components[root])
        groups[group_id] = members
        for member in members:
            item_to_group[member] = group_id

    return DuplicateGraph(
        groups=groups,
        item_to_group=item_to_group,
        edges=edges,
        unjudgeable_pairs=unjudgeable,
    )


def evaluate_dedup_predictions(
    true_duplicate_pairs: Sequence[tuple[str, str]],
    graph: DuplicateGraph,
    split_by_item: Mapping[str, str] | None = None,
) -> dict[str, object]:
    """正解重複ペアに対する precision/recall/誤統合/分割リーク率を算出する。"""

    def canon(a: str, b: str) -> tuple[str, str]:
        return (a, b) if a <= b else (b, a)

    truth = {canon(a, b) for a, b in true_duplicate_pairs}
    predicted_pairs = set()
    for members in graph.groups.values():
        for a, b in combinations(members, 2):
            predicted_pairs.add(canon(a, b))

    tp = len(truth & predicted_pairs)
    fp = len(predicted_pairs - truth)
    fn = len(truth - predicted_pairs)
    precision = tp / (tp + fp) if (tp + fp) else None
    recall = tp / (tp + fn) if (tp + fn) else None

    split_leaks: list[dict[str, object]] = []
    if split_by_item is not None:
        for group_id, members in graph.groups.items():
            splits = sorted({split_by_item[m] for m in members if m in split_by_item})
            if len(splits) > 1:
                split_leaks.append({"group_id": group_id, "splits": splits, "members": members})

    return {
        "true_positives": tp,
        "false_positives": fp,
        "false_negatives": fn,
        "false_merge_count": fp,
        "precision": precision,
        "recall": recall,
        "split_leak_count": len(split_leaks),
        "split_leak_rate": len(split_leaks) / len(graph.groups) if graph.groups else 0.0,
        "split_leaks": split_leaks,
    }

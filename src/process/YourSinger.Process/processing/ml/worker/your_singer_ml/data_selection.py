"""希少音素保護・音素/音域層化・clean-first カリキュラムのデータ選択(#291)。

既存の固定 weight を基準にしつつ、重複グループを跨がない層化抽出や
希少音素の保持率を定量的に比較するための純粋計算モジュール。
"""

from __future__ import annotations

import math
from collections import Counter
from collections.abc import Mapping, Sequence


def compute_phoneme_rarity_weights(
    items: Sequence[Mapping[str, object]],
    *,
    base_weight_key: str = "training_weight",
    phonemes_key: str = "phonemes",
    min_weight: float = 0.25,
    max_weight: float = 2.0,
    rarity_strength: float = 0.5,
) -> list[dict[str, object]]:
    """希少音素を含む区間へ控えめな逆頻度ブーストを掛けた重みを返す。"""
    if not items:
        return []
    counts: Counter[str] = Counter()
    for item in items:
        phonemes = item.get(phonemes_key) or ()
        for phone in set(str(p) for p in phonemes):
            counts[phone] += 1

    max_count = max(counts.values(), default=1)
    out: list[dict[str, object]] = []
    for item in items:
        base = float(item.get(base_weight_key, 1.0))
        phonemes = [str(p) for p in (item.get(phonemes_key) or ())]
        if phonemes and rarity_strength > 0.0:
            # 区間内で最も希少な音素を基準にブースト比を求める
            rarest = min(counts[p] for p in set(phonemes))
            factor = 1.0 + rarity_strength * math.log1p(max_count / max(1, rarest)) / math.log1p(
                max(1, max_count)
            )
        else:
            factor = 1.0
        adjusted = max(min_weight, min(max_weight, base * factor))
        out.append(
            {
                "item_id": str(item["item_id"]),
                "base_weight": round(base, 6),
                "adjusted_weight": round(adjusted, 6),
                "rarity_factor": round(factor, 6),
            }
        )
    return out


def build_clean_first_curriculum(
    items: Sequence[Mapping[str, object]],
    *,
    quality_key: str = "quality_score",
    stages: int = 3,
) -> list[list[str]]:
    """品質スコアの高い順に段階的に学習対象を増やす累積カリキュラムを返す。"""
    if stages < 1:
        raise ValueError("stages は 1 以上にしてください。")
    if not items:
        return [[] for _ in range(stages)]

    ordered = sorted(
        items,
        key=lambda x: (-float(x.get(quality_key, 0.0)), str(x["item_id"])),
    )
    total = len(ordered)
    schedule: list[list[str]] = []
    for stage in range(1, stages + 1):
        cutoff = max(1, math.ceil(total * stage / stages))
        schedule.append([str(item["item_id"]) for item in ordered[:cutoff]])
    return schedule


def select_stratified_coreset(
    items: Sequence[Mapping[str, object]],
    target_size: int,
    *,
    phonemes_key: str = "phonemes",
    pitch_bin_key: str = "pitch_bin",
    quality_key: str = "quality_score",
    protect_rare_phonemes: bool = True,
) -> list[str]:
    """希少音素保護と音域バランスを考慮した決定的な層化 coreset 抽出を行う。"""
    if target_size < 0:
        raise ValueError("target_size は 0 以上にしてください。")
    if target_size == 0 or not items:
        return []
    if target_size >= len(items):
        return [str(item["item_id"]) for item in items]

    ranked = sorted(
        items,
        key=lambda x: (-float(x.get(quality_key, 0.0)), str(x["item_id"])),
    )
    selected: list[str] = []
    selected_set: set[str] = set()

    if protect_rare_phonemes:
        counts: Counter[str] = Counter()
        for item in ranked:
            for phone in set(str(p) for p in (item.get(phonemes_key) or ())):
                counts[phone] += 1
        # 出現数の少ない音素から順に、最高品質の1件を優先確保する
        for phone, _ in sorted(counts.items(), key=lambda kv: (kv[1], kv[0])):
            if len(selected) >= target_size:
                break
            already = any(
                phone in {str(p) for p in (it.get(phonemes_key) or ())}
                for it in ranked
                if str(it["item_id"]) in selected_set
            )
            if already:
                continue
            for item in ranked:
                item_id = str(item["item_id"])
                if item_id in selected_set:
                    continue
                if phone in {str(p) for p in (item.get(phonemes_key) or ())}:
                    selected.append(item_id)
                    selected_set.add(item_id)
                    break

    # 残りの枠は音域ビン(pitch_bin)ごとにラウンドロビンで品質順に埋める
    by_bin: dict[str, list[str]] = {}
    for item in ranked:
        item_id = str(item["item_id"])
        if item_id in selected_set:
            continue
        bin_name = str(item.get(pitch_bin_key, "unspecified"))
        by_bin.setdefault(bin_name, []).append(item_id)

    bin_names = sorted(by_bin)
    while len(selected) < target_size and bin_names:
        next_bins: list[str] = []
        for bin_name in bin_names:
            if len(selected) >= target_size:
                break
            queue = by_bin[bin_name]
            if queue:
                item_id = queue.pop(0)
                selected.append(item_id)
                selected_set.add(item_id)
            if queue:
                next_bins.append(bin_name)
        bin_names = next_bins

    return selected


def summarize_selection_coverage(
    all_items: Sequence[Mapping[str, object]],
    selected_ids: Sequence[str],
    *,
    phonemes_key: str = "phonemes",
    group_key: str = "group_id",
    quality_key: str = "quality_score",
    rare_threshold: int = 2,
) -> dict[str, object]:
    """選択前後の音素カバー率・希少音素保持率・品質平均・グループ数を算出する。"""
    selected_set = set(selected_ids)
    selected_items = [it for it in all_items if str(it["item_id"]) in selected_set]

    all_counts: Counter[str] = Counter()
    sel_counts: Counter[str] = Counter()
    for it in all_items:
        for p in set(str(x) for x in (it.get(phonemes_key) or ())):
            all_counts[p] += 1
    for it in selected_items:
        for p in set(str(x) for x in (it.get(phonemes_key) or ())):
            sel_counts[p] += 1

    rare_phones = {p for p, c in all_counts.items() if c <= rare_threshold}
    selected_groups = {str(it.get(group_key, it["item_id"])) for it in selected_items}
    mean_quality = (
        sum(float(it.get(quality_key, 0.0)) for it in selected_items) / len(selected_items)
        if selected_items
        else None
    )

    return {
        "total_items": len(all_items),
        "selected_items": len(selected_items),
        "phoneme_coverage": len(sel_counts) / len(all_counts) if all_counts else None,
        "rare_phoneme_coverage": (
            len(rare_phones & set(sel_counts)) / len(rare_phones) if rare_phones else None
        ),
        "distinct_groups": len(selected_groups),
        "mean_quality": mean_quality,
    }

"""data_selection モジュール(#291)の単体試験。"""

from __future__ import annotations

import unittest

from your_singer_ml.data_selection import (
    build_clean_first_curriculum,
    compute_phoneme_rarity_weights,
    select_stratified_coreset,
    summarize_selection_coverage,
)


def _sample_items() -> list[dict[str, object]]:
    return [
        {
            "item_id": "s1",
            "phonemes": ["a", "k", "a"],
            "pitch_bin": "low",
            "quality_score": 0.95,
            "training_weight": 1.0,
            "group_id": "g1",
        },
        {
            "item_id": "s2",
            "phonemes": ["a", "s", "a"],
            "pitch_bin": "low",
            "quality_score": 0.90,
            "training_weight": 1.0,
            "group_id": "g2",
        },
        {
            "item_id": "s3",
            "phonemes": ["a", "t", "a"],
            "pitch_bin": "mid",
            "quality_score": 0.85,
            "training_weight": 1.0,
            "group_id": "g3",
        },
        {
            "item_id": "s4",
            "phonemes": ["a", "n", "a"],
            "pitch_bin": "high",
            "quality_score": 0.80,
            "training_weight": 1.0,
            "group_id": "g4",
        },
        {
            "item_id": "s5_rare",
            "phonemes": ["a", "ry", "u"],
            "pitch_bin": "high",
            "quality_score": 0.60,
            "training_weight": 1.0,
            "group_id": "g5",
        },
    ]


class DataSelectionTests(unittest.TestCase):
    def test_rarity_weights_boost_rare_phonemes_within_bounds(self) -> None:
        weights = compute_phoneme_rarity_weights(_sample_items(), rarity_strength=0.5)
        by_id = {w["item_id"]: w for w in weights}
        self.assertGreater(by_id["s5_rare"]["adjusted_weight"], by_id["s1"]["base_weight"])
        for entry in weights:
            self.assertGreaterEqual(float(entry["adjusted_weight"]), 0.25)
            self.assertLessEqual(float(entry["adjusted_weight"]), 2.0)

    def test_clean_first_curriculum_expands_from_highest_quality(self) -> None:
        stages = build_clean_first_curriculum(_sample_items(), stages=3)
        self.assertEqual(len(stages), 3)
        self.assertEqual(stages[0], ["s1", "s2"])
        self.assertTrue(set(stages[0]).issubset(stages[1]))
        self.assertEqual(len(stages[-1]), 5)

    def test_stratified_coreset_preserves_rare_phonemes(self) -> None:
        items = _sample_items()
        selected = select_stratified_coreset(items, target_size=3, protect_rare_phonemes=True)
        self.assertEqual(len(selected), 3)
        self.assertIn("s5_rare", selected)
        summary = summarize_selection_coverage(items, selected, rare_threshold=1)
        self.assertGreater(float(summary["rare_phoneme_coverage"]), 0.5)
        self.assertIsNotNone(summary["mean_quality"])


if __name__ == "__main__":
    unittest.main()

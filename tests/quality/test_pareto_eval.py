"""pareto_eval(#295)の単体試験。"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

TOOLS_QUALITY = Path(__file__).resolve().parents[2] / "tools" / "quality"
if str(TOOLS_QUALITY) not in sys.path:
    sys.path.insert(0, str(TOOLS_QUALITY))

import pareto_eval  # noqa: E402


class ParetoEvalTests(unittest.TestCase):
    def test_classic_and_natural_remain_on_frontier_without_dropping_classic(self) -> None:
        directions = {"naturalness": False, "preset_fit": False, "cer": True}
        gates = [pareto_eval.GateRule(metric="cer", threshold=0.20, lower_better=True)]
        candidates = [
            {
                "candidate_id": "classic_a",
                "preset": "classic",
                "metrics": {"naturalness": 0.72, "preset_fit": 0.94, "cer": 0.08},
            },
            {
                "candidate_id": "natural_b",
                "preset": "natural",
                "metrics": {"naturalness": 0.91, "preset_fit": 0.78, "cer": 0.07},
            },
            {
                "candidate_id": "dominated_c",
                "preset": "natural",
                "metrics": {"naturalness": 0.80, "preset_fit": 0.75, "cer": 0.10},
            },
            {
                "candidate_id": "gate_bad_d",
                "preset": "classic",
                "metrics": {"naturalness": 0.99, "preset_fit": 0.99, "cer": 0.35},
            },
            {
                "candidate_id": "incomplete_e",
                "preset": "natural",
                "metrics": {"naturalness": 0.95, "preset_fit": 0.95},
            },
        ]
        result = pareto_eval.evaluate_pareto_candidates(
            candidates, directions=directions, gates=gates
        )
        frontier_ids = {c["candidate_id"] for c in result["frontier"]}
        self.assertEqual(frontier_ids, {"classic_a", "natural_b"})
        self.assertEqual([c["candidate_id"] for c in result["dominated"]], ["dominated_c"])
        self.assertEqual([c["candidate_id"] for c in result["gate_failed"]], ["gate_bad_d"])
        self.assertEqual([c["candidate_id"] for c in result["incomplete"]], ["incomplete_e"])
        self.assertEqual(result["incomplete"][0]["missing_metrics"], ["cer"])

    def test_summarize_blind_ab_groups_by_preset(self) -> None:
        trials = [
            {"preset": "classic", "model_a": "m1", "model_b": "m2", "winner": "a"},
            {"preset": "classic", "model_a": "m2", "model_b": "m1", "winner": "b"},
            {"preset": "classic", "model_a": "m1", "model_b": "m2", "winner": "tie"},
            {"preset": "natural", "model_a": "m1", "model_b": "m2", "winner": "b"},
        ]
        summary = pareto_eval.summarize_blind_ab(trials)
        self.assertEqual(summary["classic"]["total"], 3)
        self.assertEqual(summary["classic"]["wins"]["m1"], 2)
        self.assertAlmostEqual(summary["classic"]["win_rates"]["m1"], 2 / 3)
        self.assertAlmostEqual(summary["classic"]["tie_rate"], 1 / 3)
        self.assertEqual(summary["natural"]["wins"]["m2"], 1)

    def test_invalid_blind_ab_trials_are_rejected(self) -> None:
        for trial in (
            {"model_a": "a", "model_b": "b", "winner": "unknown"},
            {"model_a": "a", "model_b": "b"},
            {"model_a": "a", "model_b": "a", "winner": "a"},
            {"model_a": "a", "model_b": " a ", "winner": "a"},
            {"model_a": None, "model_b": "b", "winner": "b"},
            {"model_a": " ", "model_b": "b", "winner": "tie"},
        ):
            with self.subTest(trial=trial), self.assertRaises(ValueError):
                pareto_eval.summarize_blind_ab([trial])

    def test_blind_ab_pairs_separate_denominators_and_reversed_order(self) -> None:
        trials = [
            {"preset": "classic", "model_a": "a", "model_b": "b", "winner": "a"},
            {"preset": "classic", "model_a": "b", "model_b": "a", "winner": "b"},
            {"preset": "classic", "model_a": "a", "model_b": "c", "winner": "tie"},
        ]
        pairs = pareto_eval.summarize_blind_ab_pairs(trials)
        self.assertEqual(pairs[0]["total"], 2)
        self.assertEqual(pairs[0]["wins"], {"a": 2, "b": 0})
        self.assertEqual(pairs[1]["tie_rate"], 1.0)

    def test_blind_ab_pairs_reject_same_model(self) -> None:
        with self.assertRaises(ValueError):
            pareto_eval.summarize_blind_ab_pairs(
                [{"model_a": "a", "model_b": " a ", "winner": "tie"}]
            )

    def test_empty_directions_raises_value_error(self) -> None:
        with self.assertRaises(ValueError):
            pareto_eval.evaluate_pareto_candidates([], directions={})


if __name__ == "__main__":
    unittest.main()

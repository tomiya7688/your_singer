from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from your_singer_ml.diffsinger_variance_binarize import write_variance_config
from your_singer_ml.diffsinger_variance_input import (
    prepare_diffsinger_variance,
    validate_f0_series,
    validate_notes,
)


class DiffSingerVarianceTests(unittest.TestCase):
    def _valid_item(self, segment_id: str = "seg-1") -> dict:
        return {
            "segment_id": segment_id,
            "f0_hz": [0.0, 220.0, 240.0, 260.0],
            "notes": [{"lyric": "あ", "midi": 60, "duration_sec": 0.4}],
            "phonemes": ["a"],
            "durations": [0.4],
        }

    def test_validate_f0_rejects_nan_and_unvoiced(self) -> None:
        self.assertEqual(validate_f0_series([]), "invalid_f0_empty")
        self.assertEqual(validate_f0_series([float("nan")]), "invalid_f0_nonfinite")
        self.assertEqual(validate_f0_series([0.0, 0.0]), "invalid_f0_unvoiced")
        self.assertEqual(validate_f0_series([-10.0]), "invalid_f0_negative")
        self.assertEqual(validate_f0_series([3000.0]), "invalid_f0_out_of_range")
        self.assertIsNone(validate_f0_series([0.0, 440.0]))

    def test_validate_notes_rejects_empty_and_out_of_range(self) -> None:
        self.assertEqual(validate_notes([]), "empty_notes")
        self.assertEqual(
            validate_notes([{"lyric": "あ", "midi": 200, "duration_sec": 0.4}]),
            "invalid_note_value",
        )
        self.assertEqual(
            validate_notes([{"lyric": "あ", "midi": 60, "duration_sec": 0.0}]), "invalid_note_value"
        )
        self.assertIsNone(validate_notes([{"lyric": "あ", "midi": 60, "duration_sec": 0.4}]))

    def test_prepare_holds_invalid_and_writes_valid(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            result = prepare_diffsinger_variance(
                {
                    "project_root": str(root),
                    "job_id": "job-var-1",
                    "stage": "pitch",
                    "items": [
                        self._valid_item("seg-ok"),
                        {
                            "segment_id": "seg-bad-f0",
                            "f0_hz": [0.0],
                            "notes": [{"midi": 60, "duration_sec": 0.4}],
                        },
                        {"segment_id": "seg-empty-notes", "f0_hz": [220.0], "notes": []},
                    ],
                }
            )
            self.assertEqual(result["accepted_count"], 1)
            self.assertEqual(result["held_count"], 2)
            input_dir = Path(result["input_dir"])
            self.assertTrue((input_dir / "transcriptions.csv").is_file())
            saved = json.loads((input_dir / "variance_input.json").read_text(encoding="utf-8"))
            self.assertEqual(len(saved["items"]), 1)

    def test_write_variance_config_separates_duration_and_blocks_all_three(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            job_dir = root / "training" / "diffsinger" / "job-1"
            source = root / "source"
            (source / "configs").mkdir(parents=True)
            (source / "configs" / "variance.yaml").write_text("dummy: 1\n", encoding="utf-8")
            prepare_diffsinger_variance(
                {
                    "project_root": str(root),
                    "job_id": "job-1",
                    "stage": "variance",
                    "items": [self._valid_item()],
                }
            )
            with self.assertRaises(ValueError):
                write_variance_config(
                    job_dir,
                    source,
                    "spk_a",
                    "variance",
                    {
                        "predict_energy": True,
                        "predict_breathiness": True,
                        "predict_voicing": True,
                    },
                )
            cfg_path, _, _ = write_variance_config(
                job_dir,
                source,
                "spk_a",
                "variance",
                {"predict_breathiness": True},
            )
            text = cfg_path.read_text(encoding="utf-8")
            self.assertIn("predict_dur: false", text)
            self.assertIn("predict_pitch: false", text)
            self.assertIn("predict_breathiness: true", text)


if __name__ == "__main__":
    unittest.main()

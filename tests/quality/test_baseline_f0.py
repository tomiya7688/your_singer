"""baseline_f0 の複数推定器比較モード(#289/#128)の試験。"""

from __future__ import annotations

import json
import math
import random
import sys
import tempfile
import unittest
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TOOLS_QUALITY = ROOT / "tools" / "quality"
if str(TOOLS_QUALITY) not in sys.path:
    sys.path.insert(0, str(TOOLS_QUALITY))

import baseline_f0  # noqa: E402
import build_synthetic_gold  # noqa: E402
import evaluate  # noqa: E402
import gold_audio  # noqa: E402


def _write_pcm16_wav(path: Path, samples: list[int], sample_rate: int) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(sample_rate)
        frames = bytearray()
        for value in samples:
            clamped = max(-32768, min(32767, int(value)))
            frames.extend(clamped.to_bytes(2, byteorder="little", signed=True))
        handle.writeframes(bytes(frames))


def _make_manifest_with_cases(root: Path) -> Path:
    """純音・第2倍音強調・雑音・ビブラート・無音の合成 gold manifest を生成する。"""
    sample_rate = 16000
    duration_sec = 0.4
    total_samples = int(sample_rate * duration_sec)
    rng = random.Random(42)

    def build_case(item_id: str, kind: str) -> dict:
        samples: list[int] = []
        for idx in range(total_samples):
            t = idx / sample_rate
            if kind == "harmonic_octave_risk":
                # 第2倍音を強くして自己相関・YIN間のオクターブ感度を確かめる
                val = 4000.0 * math.sin(2.0 * math.pi * 220.0 * t) + 12000.0 * math.sin(
                    2.0 * math.pi * 440.0 * t
                )
            elif kind == "noisy":
                val = 8000.0 * math.sin(2.0 * math.pi * 330.0 * t) + rng.uniform(-1200.0, 1200.0)
            elif kind == "vibrato":
                # 5 Hz, ±25 cent 程度のビブラート
                freq = 261.63 * (2.0 ** ((25.0 * math.sin(2.0 * math.pi * 5.0 * t)) / 1200.0))
                val = 9000.0 * math.sin(2.0 * math.pi * freq * t)
            else:
                val = 0.0
            samples.append(int(val))

        rel = f"audio/{item_id}.wav"
        wav_path = root / rel
        _write_pcm16_wav(wav_path, samples, sample_rate)

        f0_points = []
        for frame_idx in range(36):
            time_sec = round(frame_idx * 0.010, 4)
            center_sec = round(time_sec + 0.020, 4)
            if kind == "silence":
                f0_points.append({"time": center_sec, "voiced": False, "hz": None})
            elif kind == "harmonic_octave_risk":
                f0_points.append({"time": center_sec, "voiced": True, "hz": 220.0})
            elif kind == "noisy":
                f0_points.append({"time": center_sec, "voiced": True, "hz": 330.0})
            else:
                hz = 261.63 * (
                    2.0 ** ((25.0 * math.sin(2.0 * math.pi * 5.0 * center_sec)) / 1200.0)
                )
                f0_points.append({"time": center_sec, "voiced": True, "hz": round(hz, 3)})

        return {
            "item_id": item_id,
            "source_id": f"synthetic_{item_id}",
            "session_id": f"synthetic_session_{item_id}",
            "phrase_group": None,
            "speaker_id": None,
            "content": "singing",
            "strata": ["clear_speech"],
            "split": "gold",
            "visibility": "public_synthetic",
            "audio": {
                "path": rel,
                "sha256": gold_audio.sha256_of(wav_path),
                "duration_seconds": duration_sec,
                "codec": "pcm_s16le",
                "derivation": "raw",
                "derived_from": None,
            },
            "annotations": {
                "f0": {"status": "annotated", "source": "synthetic_truth", "value": f0_points},
                "transcript": {"status": "not_annotatable", "source": None, "value": None},
                "reading": {"status": "not_annotatable", "source": None, "value": None},
                "boundaries": {"status": "not_annotatable", "source": None, "value": None},
            },
        }

    manifest = {
        "schema_version": "1",
        "set_id": "synthetic-f0-multi-eval",
        "set_version": "1",
        "items": [
            build_case("harmonic_octave_risk", "harmonic_octave_risk"),
            build_case("noisy_tone", "noisy"),
            build_case("vibrato_tone", "vibrato"),
            build_case("silence", "silence"),
        ],
    }
    manifest_path = root / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return manifest_path


class BaselineF0MultiEstimatorTests(unittest.TestCase):
    def test_default_mode_preserves_baseline_pipeline_name(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = build_synthetic_gold.build(Path(tmp))
            result = baseline_f0.run_baseline(manifest)
            self.assertEqual(result["run"]["pipeline"], "baseline-v1-autocorrelation-f0")
            self.assertNotIn("estimator", result["run"]["settings"])
            report = evaluate.evaluate(manifest, result)
            self.assertEqual(report["gold_status"], "pass")

    def test_multi_agree_records_provenance_and_adoption_rate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = build_synthetic_gold.build(Path(tmp))
            result = baseline_f0.run_baseline(
                manifest, time_reference="window_center", estimator="multi_agree"
            )
            self.assertEqual(result["run"]["pipeline"], "candidate-v1-multi-estimator-f0")
            self.assertEqual(result["run"]["settings"]["estimator"], "multi_agree")
            self.assertIn("f0_octave_sha256", result["run"]["revisions"])
            for item_out in result["items"].values():
                f0 = item_out["f0"]
                self.assertEqual(f0["status"], "ok")
                prov = f0["provenance"]
                self.assertIn("adoption_rate", prov)
                self.assertIn("voiced_adoption_rate", prov)
                self.assertIn("relations", prov)
                self.assertGreaterEqual(prov["adoption_rate"], 0.0)
                self.assertLessEqual(prov["adoption_rate"], 1.0)
            report = evaluate.evaluate(manifest, result)
            self.assertEqual(report["gold_status"], "pass")

    def test_compare_estimators_evaluates_synthetic_cases(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = _make_manifest_with_cases(Path(tmp))
            comparison = baseline_f0.compare_estimators(manifest, time_reference="window_center")
            self.assertEqual(set(comparison), {"autocorrelation", "yin", "multi_agree"})
            for mode in ("autocorrelation", "yin", "multi_agree"):
                gold_f0 = comparison[mode]["report"]["splits"]["gold"]["f0"]["rates"]
                self.assertIsNotNone(gold_f0["raw_pitch_accuracy"])
                self.assertIsNotNone(gold_f0["octave_error"])
                self.assertIsNotNone(gold_f0["gross_pitch_error"])
            # multi_agree は採用率サマリーを持ち、無音以外で一致フレームを採用できること
            self.assertGreater(comparison["multi_agree"]["mean_adoption_rate"], 0.0)
            self.assertLessEqual(comparison["multi_agree"]["mean_adoption_rate"], 1.0)

    def test_custom_tolerance_is_recorded_in_settings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = build_synthetic_gold.build(Path(tmp))
            strict = baseline_f0.run_baseline(
                manifest, estimator="multi_agree", tolerance_cents=15.0
            )
            self.assertEqual(strict["run"]["settings"]["tolerance_cents"], 15.0)
            report = evaluate.evaluate(manifest, strict)
            self.assertIn("config_hash", report)

    def test_invalid_estimator_raises_value_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = build_synthetic_gold.build(Path(tmp))
            with self.assertRaises(ValueError):
                baseline_f0.run_baseline(manifest, estimator="unknown_mode")


if __name__ == "__main__":
    unittest.main()

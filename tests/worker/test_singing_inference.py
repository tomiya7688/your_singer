from __future__ import annotations

import json
import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

from your_singer_ml import singing_inference


def _write_sine_wav(
    path: Path, freq_hz: float, duration_sec: float = 0.5, sample_rate: int = 44100
) -> None:
    frames = int(sample_rate * duration_sec)
    samples = [
        int(0.4 * 32767 * math.sin(2.0 * math.pi * freq_hz * idx / sample_rate))
        for idx in range(frames)
    ]
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(struct.pack(f"<{len(samples)}h", *samples))


class SingingInferenceTests(unittest.TestCase):
    def _valid_phrases(self) -> list[dict]:
        return [
            {
                "id": "scale_a4",
                "lyrics": "ららら",
                "notes": [{"lyric": "ら", "midi": 69, "duration_sec": 0.4}],
            }
        ]

    def _prepare_export(self, root: Path) -> Path:
        export_dir = root / "export"
        export_dir.mkdir(parents=True, exist_ok=True)
        (export_dir / "dsconfig.yaml").write_text("phonemes: phonemes.txt\n", encoding="utf-8")
        (export_dir / "acoustic.onnx").write_bytes(b"ONNX")
        return export_dir

    def test_parse_phrases_rejects_out_of_range_midi(self) -> None:
        bad = [
            {
                "id": "bad",
                "lyrics": "あ",
                "notes": [{"lyric": "あ", "midi": 200, "duration_sec": 0.5}],
            }
        ]
        with self.assertRaises(ValueError):
            singing_inference.parse_phrases(bad)

    def test_verify_returns_runtime_unavailable_when_runtime_missing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trainer = root / "trainer"
            trainer.mkdir()
            export_dir = self._prepare_export(root)
            result = singing_inference.verify_singing_model(
                {
                    "trainer_root": str(trainer),
                    "export_dir": str(export_dir),
                    "output_dir": str(root / "out"),
                    "phrases": self._valid_phrases(),
                }
            )
            self.assertEqual(result["status"], "runtime_unavailable")

    def test_verify_completes_and_measures_rendered_wav(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trainer = root / "trainer"
            (trainer / "runtime").mkdir(parents=True)
            (trainer / "runtime" / "python.exe").write_bytes(b"")
            source = trainer / "source"
            (source / "scripts").mkdir(parents=True)
            (source / "scripts" / "infer_onnx.py").write_text("# stub\n", encoding="utf-8")
            export_dir = self._prepare_export(root)
            out_dir = root / "out"

            def fake_run(cmd, **kwargs):
                req_path = Path(cmd[cmd.index("--request") + 1])
                req = json.loads(req_path.read_text(encoding="utf-8"))
                _write_sine_wav(Path(req["output_dir"]) / "scale_a4.wav", 440.0, duration_sec=0.5)
                return mock.Mock(returncode=0, stdout="ok\n")

            with mock.patch.object(singing_inference, "run_reclaiming", side_effect=fake_run):
                result = singing_inference.verify_singing_model(
                    {
                        "trainer_root": str(trainer),
                        "export_dir": str(export_dir),
                        "output_dir": str(out_dir),
                        "phrases": self._valid_phrases(),
                    }
                )

            self.assertEqual(result["status"], "completed")
            self.assertEqual(len(result["phrases"]), 1)
            phrase = result["phrases"][0]
            self.assertTrue(phrase["valid"])
            self.assertTrue(phrase["nonsilent_passed"])
            self.assertTrue(phrase["f0_tracking_passed"])
            self.assertIsNone(phrase["error"])

    def test_verify_reports_inference_failed_on_nonzero_exit(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            trainer = root / "trainer"
            (trainer / "runtime").mkdir(parents=True)
            (trainer / "runtime" / "python.exe").write_bytes(b"")
            source = trainer / "source"
            (source / "scripts").mkdir(parents=True)
            (source / "scripts" / "infer_onnx.py").write_text("# stub\n", encoding="utf-8")
            export_dir = self._prepare_export(root)

            with mock.patch.object(
                singing_inference,
                "run_reclaiming",
                return_value=mock.Mock(returncode=2, stdout="boom\n"),
            ):
                result = singing_inference.verify_singing_model(
                    {
                        "trainer_root": str(trainer),
                        "export_dir": str(export_dir),
                        "output_dir": str(root / "out"),
                        "phrases": self._valid_phrases(),
                    }
                )

            self.assertEqual(result["status"], "inference_failed")


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

TOOLS_QUALITY = Path(__file__).resolve().parents[2] / "tools" / "quality"
if str(TOOLS_QUALITY) not in sys.path:
    sys.path.insert(0, str(TOOLS_QUALITY))

import baseline_transcript  # noqa: E402
import build_synthetic_gold  # noqa: E402
import evaluate  # noqa: E402


class BaselineTranscriptTests(unittest.TestCase):
    def _create_gold(self, root: Path) -> Path:
        build_synthetic_gold.build(root)
        return root / "manifest.json"

    def test_missing_model_records_not_run_without_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = self._create_gold(Path(tmp))
            result = baseline_transcript.run_baseline(manifest, transcriber=None)
            self.assertEqual(result["schema_version"], "1")
            for item_output in result["items"].values():
                self.assertEqual(item_output["transcript"]["status"], "not_run")
                self.assertEqual(item_output["transcript"]["reason"], "model_missing")

    def test_fake_transcriber_is_reproducible_and_compatible_with_evaluate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = self._create_gold(Path(tmp))
            first = baseline_transcript.run_baseline(
                manifest, transcriber=lambda _path: "こんにちは", model_revision="rev-1"
            )
            second = baseline_transcript.run_baseline(
                manifest, transcriber=lambda _path: "こんにちは", model_revision="rev-1"
            )
            self.assertEqual(first, second)
            report = evaluate.evaluate(manifest, first)
            self.assertIn("config_hash", report)
            self.assertEqual(len(report["items"]), 3)

    def test_failure_keeps_only_error_type_without_leaking_paths(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            manifest = self._create_gold(Path(tmp))

            def boom(path: Path) -> str:
                raise RuntimeError(f"secret path: {path}")

            result = baseline_transcript.run_baseline(manifest, transcriber=boom)
            dumped = json.dumps(result, ensure_ascii=False)
            self.assertNotIn("secret path", dumped)
            for item_output in result["items"].values():
                self.assertEqual(item_output["transcript"]["status"], "failed")
                self.assertEqual(item_output["transcript"]["error"], "RuntimeError")

    def test_tampered_audio_is_marked_failed(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            manifest = self._create_gold(root)
            data = json.loads(manifest.read_text(encoding="utf-8"))
            first_audio = root / data["items"][0]["audio"]["path"]
            first_audio.write_bytes(first_audio.read_bytes() + b"\x00")
            result = baseline_transcript.run_baseline(manifest, transcriber=lambda _p: "あ")
            first_id = data["items"][0]["item_id"]
            self.assertEqual(result["items"][first_id]["transcript"]["status"], "failed")
            self.assertEqual(result["items"][first_id]["transcript"]["error"], "ValueError")


if __name__ == "__main__":
    unittest.main()

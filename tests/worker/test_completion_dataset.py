from __future__ import annotations

import contextlib
import io
import json
import unittest
from unittest import mock

from your_singer_ml import main as worker_main
from your_singer_ml.completion_dataset import build_completion_dataset_command

CORE = ["a", "i", "u"]
EMBED = [1.0, 0.0, 0.0]


# {
#   "責務": {"measured": "校正済みの信頼度記録を作る（テスト用の合成値）"},
#   "引数": {"value": "0〜1の値"},
#   "戻り値": {"record": "ConfidenceValue.from_record が受け付ける dict"}
# }
def measured(value: float) -> dict:
    return {
        "raw_score": value,
        "score_kind": "fixture_confidence",
        "calibration_status": "measured",
        "calibration_dataset_id": "fixture-calibration-1",
        "calibration_domain": "talk",
    }


# {
#   "責務": {"seg": "既定値が健全な合成の区間入力を作る"},
#   "引数": {"segment_id": "区間ID", "speaker": "話者ID"},
#   "戻り値": {"raw": "入力dict"}
# }
def seg(segment_id: str, speaker: str = "spk_a") -> dict:
    return {
        "segment_id": segment_id,
        "speaker_id": speaker,
        "domain": "talk",
        "source_id": "observed:fixture",
        "exclusion_reason": None,
        "asr_confidence": measured(0.9),
        "alignment_confidence": measured(0.9),
        "phonemes": [{"phoneme": "a", "confidence": measured(0.9)}],
        "f0_median_hz": None,
        "duration_s": 0.5,
        "condition": "chest",
        "speaker_embedding": list(EMBED),
    }


# {
#   "責務": {"payload": "コマンドの要求データ（合成の区間2件）を作る"},
#   "引数": {"enabled": "補完の有効指定"},
#   "戻り値": {"payload": "segments, enabled, core_phonemes を持つ dict"}
# }
def payload(enabled: bool) -> dict:
    return {
        "segments": [seg("seg_1"), seg("seg_2")],
        "enabled": enabled,
        "core_phonemes": CORE,
    }


class CompletionDatasetCommandTests(unittest.TestCase):
    def test_returns_fingerprints_and_segment_records(self) -> None:
        result = build_completion_dataset_command(payload(False))
        self.assertFalse(result["enabled"])
        self.assertEqual(2, len(result["segments"]))
        self.assertIn("input_fingerprint", result)
        self.assertIn("dataset_fingerprint", result)

    def test_same_request_gives_same_result(self) -> None:
        self.assertEqual(
            build_completion_dataset_command(payload(True)),
            build_completion_dataset_command(payload(True)),
        )

    def test_segment_order_does_not_change_fingerprints(self) -> None:
        forward = payload(False)
        backward = payload(False)
        backward["segments"] = list(reversed(backward["segments"]))
        a = build_completion_dataset_command(forward)
        b = build_completion_dataset_command(backward)
        self.assertEqual(a["input_fingerprint"], b["input_fingerprint"])
        self.assertEqual(a["dataset_fingerprint"], b["dataset_fingerprint"])

    def test_on_and_off_have_different_input_fingerprints(self) -> None:
        on = build_completion_dataset_command(payload(True))
        off = build_completion_dataset_command(payload(False))
        self.assertNotEqual(on["input_fingerprint"], off["input_fingerprint"])

    def test_label_corrections_default_to_empty(self) -> None:
        self.assertEqual(
            build_completion_dataset_command(payload(False)),
            build_completion_dataset_command({**payload(False), "label_corrections": []}),
        )

    def test_rejects_invalid_fields(self) -> None:
        cases = [
            ({"enabled": False, "core_phonemes": CORE}, "segments"),
            ({"segments": [], "core_phonemes": CORE}, "enabled"),
            ({"segments": [], "enabled": "yes", "core_phonemes": CORE}, "enabled"),
            ({"segments": [], "enabled": False}, "core_phonemes"),
            (
                {"segments": [], "enabled": False, "core_phonemes": CORE, "label_corrections": "x"},
                "label_corrections",
            ),
        ]
        for request, message in cases:
            with self.subTest(message=message):
                with self.assertRaisesRegex(ValueError, message):
                    build_completion_dataset_command(request)

    def test_rejects_non_dict_payload(self) -> None:
        with self.assertRaises(ValueError):
            build_completion_dataset_command([])  # type: ignore[arg-type]


class WorkerProtocolTests(unittest.TestCase):
    def _call(self, request: dict) -> dict:
        stdin = io.StringIO(json.dumps(request, ensure_ascii=False) + "\n")
        stdout = io.StringIO()
        with (
            mock.patch("sys.stdin", stdin),
            mock.patch("sys.stdout", stdout),
            contextlib.redirect_stderr(io.StringIO()),
        ):
            worker_main.main()
        return json.loads(stdout.getvalue())

    def test_command_is_registered_and_returns_ok(self) -> None:
        response = self._call(
            {"request_id": "r1", "command": "build_completion_dataset", "payload": payload(False)}
        )
        self.assertEqual("ok", response["status"])
        self.assertEqual("r1", response["request_id"])
        self.assertEqual(2, len(response["result"]["segments"]))

    def test_invalid_payload_returns_error_response(self) -> None:
        response = self._call(
            {"request_id": "r2", "command": "build_completion_dataset", "payload": {"segments": 1}}
        )
        self.assertEqual("error", response["status"])
        self.assertIn("segments", response["error"])


if __name__ == "__main__":
    unittest.main()

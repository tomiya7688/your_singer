from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from your_singer_ml.mfa_alignment_result import MfaAlignmentResultReader
from your_singer_ml.mfa_boundary_quality import (
    build_verification_checks,
    evaluate_boundary_error,
    measurement_reuse_status,
    phoneme_sequence_sha256,
)
from your_singer_ml.mfa_measurement import MfaMeasurementStore


# {
#   責務: [MfaBoundaryQualityTests: MFA境界の検証状態・誤差・再利用可否を架空データで確認する]
#   処理: [1: 形式的一致と音声一致未確認を分けて記録する 2: 手動境界が無ければ誤差を未計測とする
#           3: 歌詞・音声hashが変わった旧記録を再利用しない 4: 未校正の0を実測0と区別する]
# }
class MfaBoundaryQualityTests(unittest.TestCase):
    # {
    #   責務: [setUp: 公開可能な架空のMFA結果と音素列を用意する]
    #   副作用: [無音を含む三音素の架空document、期待音素、音声長を保持する]
    # }
    def setUp(self):
        self.phonemes = ["g", "u", "r"]
        self.duration = 1.0
        self.document = {
            "tiers": {
                "phones": {
                    "entries": [
                        [0.0, 0.1, "sil"],
                        [0.1, 0.23, "ɡ"],
                        [0.23, 0.7, "ɯ"],
                        [0.7, 0.9, "ɾ"],
                        [0.9, 1.0, "sil"],
                    ]
                }
            }
        }

    # {
    #   責務: [test_format_match_is_not_reported_as_lyric_or_boundary_truth: 形式一致だけで正しいと判断しない]
    # }
    def test_format_match_is_not_reported_as_lyric_or_boundary_truth(self):
        checks = build_verification_checks(self.document, self.phonemes, self.duration)
        self.assertEqual("matched", checks["phoneme_sequence"])
        self.assertEqual("ok", checks["monotonic"])
        self.assertEqual("ok", checks["time_range"])
        self.assertEqual("ok", checks["overlap"])
        self.assertEqual("unmeasured", checks["audio_agreement"])
        self.assertIs(False, checks["verified_against_audio"])

    # {
    #   責務: [test_checks_report_each_violation_separately: 順序・範囲・重なり・歌詞不一致を別statusにする]
    # }
    def test_checks_report_each_violation_separately(self):
        cases = {
            # 開始が終了以上になる順序違反。
            "monotonic": lambda entries: entries[1].__setitem__(0, 0.3),
            # 音声長を超える時刻。
            "time_range": lambda entries: entries[3].__setitem__(1, 1.5),
            # 前の区間の終端より前に開始する重なり。
            "overlap": lambda entries: entries[2].__setitem__(0, 0.15),
        }
        for name, mutate in cases.items():
            with self.subTest(name=name):
                document = copy.deepcopy(self.document)
                mutate(document["tiers"]["phones"]["entries"])
                checks = build_verification_checks(document, self.phonemes, self.duration)
                self.assertEqual("violated", checks[name])
        checks = build_verification_checks(
            copy.deepcopy(self.document), ["g", "a", "r"], self.duration
        )
        self.assertEqual("mismatch", checks["phoneme_sequence"])

    # {
    #   責務: [test_manual_boundaries_yield_measured_error: 手動正解がある時だけ境界誤差を計算する]
    # }
    def test_manual_boundaries_yield_measured_error(self):
        timings = MfaAlignmentResultReader.read(self.document, self.phonemes, self.duration)
        reference = [
            {"phoneme": "g", "start_sec": 0.12, "end_sec": 0.22},
            {"phoneme": "u", "start_sec": 0.23, "end_sec": 0.71},
            {"phoneme": "r", "start_sec": 0.70, "end_sec": 0.95},
        ]
        result = evaluate_boundary_error(timings, reference)
        self.assertEqual("measured", result["status"])
        self.assertEqual(3, result["count"])
        # 開始・終了の絶対誤差 0.02,0.01,0,0.01,0,0.05 の平均と最大を確認する。
        self.assertAlmostEqual(0.05, result["max_abs_error_sec"], places=6)
        self.assertAlmostEqual(0.09 / 6, result["mean_abs_error_sec"], places=6)

    # {
    #   責務: [test_missing_or_mismatched_reference_is_unmeasured: 手動正解が無い・音素が違う時は誤差を0としない]
    # }
    def test_missing_or_mismatched_reference_is_unmeasured(self):
        timings = MfaAlignmentResultReader.read(self.document, self.phonemes, self.duration)
        for reference in (None, []):
            with self.subTest(reference=reference):
                result = evaluate_boundary_error(timings, reference)
                self.assertEqual("unmeasured", result["status"])
                self.assertNotIn("mean_abs_error_sec", result)
        result = evaluate_boundary_error(
            timings, [{"phoneme": "a", "start_sec": 0.1, "end_sec": 0.2}]
        )
        self.assertEqual("mismatch", result["status"])
        self.assertNotIn("max_abs_error_sec", result)

    # {
    #   責務: [test_stale_or_legacy_measurement_is_not_reused: 歌詞・音声が変わった記録や旧形式を再利用しない]
    # }
    def test_stale_or_legacy_measurement_is_not_reused(self):
        audio_sha = "1" * 64
        phoneme_sha = phoneme_sequence_sha256(self.phonemes)
        record = {
            "schema_version": 1,
            "audio_sha256": audio_sha,
            "phoneme_sha256": phoneme_sha,
        }
        self.assertEqual("reusable", measurement_reuse_status(record, audio_sha, self.phonemes))
        self.assertEqual("stale_audio", measurement_reuse_status(record, "2" * 64, self.phonemes))
        self.assertEqual(
            "stale_phonemes", measurement_reuse_status(record, audio_sha, ["g", "a", "r"])
        )
        legacy = {"schema_version": 1, "audio_sha256": audio_sha}
        self.assertEqual(
            "legacy_unverified", measurement_reuse_status(legacy, audio_sha, self.phonemes)
        )
        self.assertEqual(
            "schema_mismatch",
            measurement_reuse_status({"schema_version": 0}, audio_sha, self.phonemes),
        )

    # {
    #   責務: [test_saved_measurement_binds_lyrics_and_marks_boundaries_as_estimated: 保存記録が音素hashと推定区分を持つ]
    # }
    def test_saved_measurement_binds_lyrics_and_marks_boundaries_as_estimated(self):
        timings = MfaAlignmentResultReader.read(self.document, self.phonemes, self.duration)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "measurements"
            path = MfaMeasurementStore(root).save(
                self.document,
                timings,
                self.duration,
                "3" * 64,
                {"alignment_method": "fixture", "mfa_version": "0", "model_sha256": "4" * 64},
            )
            record = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(phoneme_sequence_sha256(self.phonemes), record["phoneme_sha256"])
        self.assertEqual("estimated", record["boundary_kind"])
        self.assertEqual("matched", record["checks"]["phoneme_sequence"])
        self.assertEqual("unmeasured", record["checks"]["audio_agreement"])
        self.assertIs(False, record["checks"]["verified_against_audio"])

    # {
    #   責務: [test_uncalibrated_zero_is_not_a_measured_zero: MFAの0を未校正として読み、実測0と混同しない]
    # }
    def test_uncalibrated_zero_is_not_a_measured_zero(self):
        timings = MfaAlignmentResultReader.read(self.document, self.phonemes, self.duration)
        self.assertTrue(all(timing["confidence_status"] == "uncalibrated" for timing in timings))
        self.assertTrue(all(timing["confidence"] == 0.0 for timing in timings))

    # {
    #   責務: [test_phoneme_hash_is_order_sensitive: 歌詞の並びが変わればhashも変わる]
    # }
    def test_phoneme_hash_is_order_sensitive(self):
        self.assertNotEqual(
            phoneme_sequence_sha256(["g", "u", "r"]), phoneme_sequence_sha256(["u", "g", "r"])
        )
        self.assertEqual(64, len(phoneme_sequence_sha256(["a"])))


if __name__ == "__main__":
    unittest.main()

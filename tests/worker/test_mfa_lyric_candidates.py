from __future__ import annotations

import copy
import unittest

from your_singer_ml.mfa_boundary_quality import (
    evaluate_boundary_candidates,
    evaluate_lyric_alignment,
    measurement_reuse_status,
    phoneme_sequence_sha256,
)


# {
#   責務: [MfaLyricCandidateTests: MFA歌詞不一致の未校正記録と境界候補評価を架空の境界データで確認する]
#   処理: [1: MFA形式の成功と歌詞一致を分けて判定する 2: 不一致・未対応音素を未校正として残す 3: 境界順序・範囲・重なりの違反を個別に検出する 4: 歌詞修正後の旧hashを再利用しない]
# }
class MfaLyricCandidateTests(unittest.TestCase):
    # {
    #   責務: [setUp: 公開可能な架空のMFA結果と歌詞由来の音素列を用意する]
    #   副作用: [無音を含む三音素の架空document、期待音素、音声長、手動正解相当の区間を保持する]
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
        self.timings = [
            {"phoneme": "g", "start_sec": 0.1, "end_sec": 0.23},
            {"phoneme": "u", "start_sec": 0.23, "end_sec": 0.7},
            {"phoneme": "r", "start_sec": 0.7, "end_sec": 0.9},
        ]

    # {
    #   責務: [test_successful_mfa_with_lyric_mismatch_is_recorded_as_uncalibrated: MFAが形式的に成功しても歌詞が違えば不一致として未校正で残す]
    # }
    def test_successful_mfa_with_lyric_mismatch_is_recorded_as_uncalibrated(self):
        record = evaluate_lyric_alignment(self.document, ["g", "a", "r"], self.duration)
        self.assertEqual("lyric_mismatch", record["lyric_status"])
        self.assertEqual("uncalibrated", record["confidence_status"])
        self.assertIsNone(record["confidence"])
        self.assertIs(False, record["duration_teacher_usable"])

    # {
    #   責務: [test_matched_lyric_is_usable_only_with_valid_timing: 歌詞一致かつ時刻が正しい時だけ教師に使える]
    # }
    def test_matched_lyric_is_usable_only_with_valid_timing(self):
        record = evaluate_lyric_alignment(self.document, self.phonemes, self.duration)
        self.assertEqual("matched", record["lyric_status"])
        self.assertIs(True, record["duration_teacher_usable"])
        self.assertEqual(64, len(record["phoneme_sha256"]))

    # {
    #   責務: [test_uncalibrated_zero_is_not_reported_as_measured_zero: MFAの未校正信頼度0を実測0や正常値として出さない]
    # }
    def test_uncalibrated_zero_is_not_reported_as_measured_zero(self):
        record = evaluate_lyric_alignment(self.document, self.phonemes, self.duration)
        self.assertIsNone(record["confidence"])
        self.assertNotEqual(0.0, record["confidence"])
        self.assertEqual("uncalibrated", record["confidence_status"])

    # {
    #   責務: [test_unsupported_and_invalid_inputs_are_statuses: 促音など未対応音素と壊れたMFA出力を例外でなく状態で残す]
    # }
    def test_unsupported_and_invalid_inputs_are_statuses(self):
        unsupported = evaluate_lyric_alignment(self.document, ["g", "cl", "r"], self.duration)
        self.assertEqual("unsupported_phoneme", unsupported["lyric_status"])
        self.assertIs(False, unsupported["duration_teacher_usable"])
        broken = {"tiers": {"phones": {"entries": [[0.0, "x", "g"]]}}}
        invalid = evaluate_lyric_alignment(broken, self.phonemes, self.duration)
        self.assertEqual("invalid_format", invalid["lyric_status"])
        self.assertIs(False, invalid["duration_teacher_usable"])

    # {
    #   責務: [test_boundary_violations_are_reported_separately: 境界順序・時間範囲・重なりの違反を別の理由として出す]
    # }
    def test_boundary_violations_are_reported_separately(self):
        cases = {
            # 開始が前の区間より前になる順序違反。
            "monotonic": lambda t: t[1].__setitem__("start_sec", 0.05),
            # 音声長を超える時刻。
            "time_range": lambda t: t[2].__setitem__("end_sec", 1.5),
            # 前の区間の終端より前に開始する重なり。
            "overlap": lambda t: t[1].__setitem__("start_sec", 0.2),
        }
        for name, mutate in cases.items():
            with self.subTest(name=name):
                timings = copy.deepcopy(self.timings)
                mutate(timings)
                result = evaluate_boundary_candidates(
                    {"candidate": timings}, self.phonemes, self.duration, None
                )
                self.assertEqual("invalid", result["candidate"]["status"])
                self.assertIn(name, result["candidate"]["reasons"])

    # {
    #   責務: [test_valid_candidate_compares_with_existing_measurement: 構造が正しい候補だけ既存の手動正解と誤差を比べ、参照が無ければ未計測にする]
    # }
    def test_valid_candidate_compares_with_existing_measurement(self):
        reference = [
            {"phoneme": "g", "start_sec": 0.12, "end_sec": 0.22},
            {"phoneme": "u", "start_sec": 0.23, "end_sec": 0.71},
            {"phoneme": "r", "start_sec": 0.70, "end_sec": 0.95},
        ]
        measured = evaluate_boundary_candidates(
            {"mfa": self.timings}, self.phonemes, self.duration, reference
        )
        self.assertEqual("valid", measured["mfa"]["status"])
        self.assertEqual("measured", measured["mfa"]["error"]["status"])
        self.assertIs(False, measured["mfa"]["verified_against_audio"])
        unmeasured = evaluate_boundary_candidates(
            {"mfa": self.timings}, self.phonemes, self.duration, None
        )
        self.assertEqual("unmeasured", unmeasured["mfa"]["error"]["status"])
        self.assertNotIn("mean_abs_error_sec", unmeasured["mfa"]["error"])

    # {
    #   責務: [test_invalid_candidate_has_no_error_value: 不正な候補は誤差を計算せず、誤差0として見せない]
    # }
    def test_invalid_candidate_has_no_error_value(self):
        result = evaluate_boundary_candidates(
            {"bad": [{"phoneme": "g", "start_sec": "x", "end_sec": 0.2}]},
            ["g"],
            self.duration,
            None,
        )
        self.assertEqual("invalid", result["bad"]["status"])
        self.assertIsNone(result["bad"]["error"])

    # {
    #   責務: [test_user_lyric_edit_does_not_reuse_old_hash: 歌詞を修正すると旧測定hashを継承せず再測定の対象にする]
    # }
    def test_user_lyric_edit_does_not_reuse_old_hash(self):
        old_record = {
            "schema_version": 1,
            "audio_sha256": "1" * 64,
            "phoneme_sha256": phoneme_sequence_sha256(self.phonemes),
        }
        edited = ["g", "a", "r"]
        self.assertEqual("stale_phonemes", measurement_reuse_status(old_record, "1" * 64, edited))
        self.assertNotEqual(phoneme_sequence_sha256(self.phonemes), phoneme_sequence_sha256(edited))


if __name__ == "__main__":
    unittest.main()

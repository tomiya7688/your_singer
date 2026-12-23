from __future__ import annotations

import json
import unittest
from pathlib import Path

from your_singer_ml.transcript_candidates import (
    MANIFEST_SCHEMA_VERSION,
    TranscriptCandidate,
    apply_lyric_correction,
    build_transcript_manifest,
    character_error_rate,
    collect_candidates,
    compare_with_baseline,
    evaluate_candidates,
    normalize_japanese_text,
    plan_reanalysis,
    transcript_fingerprint,
)

# 合成データ用の読み表。実際の辞書や音声は使わない。
_READINGS = {"雨": "あめ", "飴": "あめ"}


# {
#   "責務": {"_fake_phonemize": "テスト用に読みと長音・促音を簡易な音素列へ変換する"},
#   "処理": [
#     "正規化したうえで既知の漢字を読みへ置き換える",
#     "長音記号は直前の音素の長音として、促音はqとして扱う"
#   ],
#   "引数": {"text": "変換する文字列"},
#   "戻り値": {"phones": "合成用の音素列"}
# }
def _fake_phonemize(text: str) -> list[str]:
    reading = "".join(_READINGS.get(ch, ch) for ch in normalize_japanese_text(text))
    phones: list[str] = []
    for ch in reading:
        if ch == "ー":
            if phones:
                phones[-1] = phones[-1] + ":"
        elif ch == "っ":
            phones.append("q")
        else:
            phones.append(ch)
    return phones


# {
#   "責務": {"_candidate": "テスト用の文字起こし候補を作る"},
#   "処理": ["入力音声のhashと候補の種類から候補を作る"],
#   "引数": {
#     "text": "認識文字列",
#     "model_id": "ASR方式",
#     "source_kind": "raw・sep・cleanedのいずれか",
#     "sha": "入力音声hash"
#   },
#   "戻り値": {"candidate": "合成データの文字起こし候補"}
# }
def _candidate(
    text: str, model_id: str = "asr-a", source_kind: str = "raw", sha: str = "a" * 64, **extra
) -> TranscriptCandidate:
    return TranscriptCandidate(
        source_kind=source_kind,
        input_audio_sha256=sha,
        model_id=model_id,
        model_revision=extra.pop("model_revision", "rev-1"),
        text=text,
        **extra,
    )


class NormalizeJapaneseTextTests(unittest.TestCase):
    def test_fullwidth_and_halfwidth_forms_are_unified(self):
        self.assertEqual("ABC123", normalize_japanese_text("ＡＢＣ１２３"))

    def test_long_vowel_marks_are_unified_to_one_symbol(self):
        self.assertEqual(normalize_japanese_text("ラーメン"), normalize_japanese_text("ラ〜メン"))
        self.assertEqual(normalize_japanese_text("ラーメン"), normalize_japanese_text("ラ～メン"))

    def test_katakana_and_hiragana_readings_compare_equal_including_sokuon(self):
        self.assertEqual("きって", normalize_japanese_text("キッテ"))
        self.assertEqual(normalize_japanese_text("きって"), normalize_japanese_text("キッテ"))

    def test_spaces_and_punctuation_are_removed(self):
        self.assertEqual("きみの声が", normalize_japanese_text("きみの、声 が！"))

    def test_long_vowel_is_not_conflated_with_repeated_vowel(self):
        self.assertNotEqual(normalize_japanese_text("おーい"), normalize_japanese_text("おおい"))


class CharacterErrorRateTests(unittest.TestCase):
    def test_cer_counts_edits_on_normalized_text(self):
        self.assertEqual(0.0, character_error_rate("きみの声が", "きみの声が"))
        # 正規化後の参照「きみの声が」は5文字で、末尾1文字の欠落は1/5。
        self.assertAlmostEqual(1 / 5, character_error_rate("きみの声が", "きみの声"))

    def test_empty_reference_is_unmeasured_not_zero(self):
        self.assertIsNone(character_error_rate("", "あ"))

    def test_compare_with_baseline_reports_candidate_minus_baseline(self):
        result = compare_with_baseline("きみのこえ", "きみのこを", "きみのこえ")

        self.assertAlmostEqual(0.2, result["baseline_cer"])
        self.assertAlmostEqual(0.0, result["candidate_cer"])
        self.assertAlmostEqual(-0.2, result["delta_cer"])

    def test_compare_with_empty_reference_returns_none_values(self):
        result = compare_with_baseline("", "あ", "い")

        self.assertIsNone(result["baseline_cer"])
        self.assertIsNone(result["candidate_cer"])
        self.assertIsNone(result["delta_cer"])


class EvaluateCandidatesTests(unittest.TestCase):
    def test_two_independent_backends_agreeing_count_as_two_votes(self):
        result = evaluate_candidates(
            [_candidate("きみの声", "asr-a"), _candidate("きみの声", "asr-b")],
            _fake_phonemize,
        )

        self.assertEqual("agreed", result["decision"])
        self.assertEqual(2, result["independent_votes"])
        self.assertEqual("きみの声", result["selected_text"])

    def test_same_backend_on_raw_and_sep_inputs_is_one_vote(self):
        result = evaluate_candidates(
            [
                _candidate("きみの声", "asr-a", "raw", "1" * 64),
                _candidate("きみの声", "asr-a", "sep", "2" * 64),
            ],
            _fake_phonemize,
        )

        self.assertEqual("needs_review", result["decision"])
        self.assertEqual(1, result["independent_votes"])
        self.assertIn("single_backend", result["reasons"])

    def test_identical_candidate_listed_twice_is_not_double_counted(self):
        same = _candidate("きみの声", "asr-a")
        result = evaluate_candidates([same, same], _fake_phonemize)

        self.assertEqual(1, result["independent_votes"])
        self.assertEqual("needs_review", result["decision"])

    def test_shared_wrong_text_is_agreement_but_never_claimed_correct(self):
        result = evaluate_candidates(
            [_candidate("きみの星", "asr-a"), _candidate("きみの星", "asr-b")],
            _fake_phonemize,
        )

        # 2つのASRが同じ誤りに同意しても、正解率は未計測のまま扱う。
        self.assertEqual("agreed", result["decision"])
        self.assertEqual({"status": "not_measured"}, result["accuracy"])
        self.assertNotIn("probability", repr(result).lower())

    def test_kanji_and_kana_with_same_reading_agree(self):
        result = evaluate_candidates(
            [_candidate("雨", "asr-a"), _candidate("あめ", "asr-b")],
            _fake_phonemize,
        )

        self.assertEqual("agreed", result["decision"])
        self.assertEqual(2, result["independent_votes"])

    def test_majority_disagreement_needs_review_and_records_phoneme_difference(self):
        result = evaluate_candidates(
            [
                _candidate("きみの声", "asr-a"),
                _candidate("きみの声", "asr-b"),
                _candidate("きみの星", "asr-c"),
            ],
            _fake_phonemize,
        )

        self.assertEqual("needs_review", result["decision"])
        self.assertEqual("きみの声", result["selected_text"])
        self.assertIn("candidates_disagree", result["reasons"])
        minority = [group for group in result["groups"] if group["backend_votes"] == 1][0]
        self.assertTrue(minority["mismatch_from_selected"])

    def test_tied_disagreement_is_unresolved_without_selection(self):
        result = evaluate_candidates(
            [_candidate("きみ", "asr-a"), _candidate("きみの", "asr-b")],
            _fake_phonemize,
        )

        self.assertEqual("unresolved", result["decision"])
        self.assertIsNone(result["selected_text"])

    def test_long_vowel_difference_keeps_separate_groups(self):
        result = evaluate_candidates(
            [_candidate("おーい", "asr-a"), _candidate("おおい", "asr-b")],
            _fake_phonemize,
        )

        self.assertEqual(2, len(result["groups"]))
        self.assertEqual("unresolved", result["decision"])

    def test_sokuon_difference_keeps_separate_groups(self):
        result = evaluate_candidates(
            [_candidate("きって", "asr-a"), _candidate("きて", "asr-b")],
            _fake_phonemize,
        )

        self.assertEqual(2, len(result["groups"]))
        self.assertEqual("unresolved", result["decision"])

    def test_low_snr_input_never_becomes_agreed(self):
        result = evaluate_candidates(
            [
                _candidate("きみの声", "asr-a", input_snr_db=3.0),
                _candidate("きみの声", "asr-b", input_snr_db=3.0),
            ],
            _fake_phonemize,
        )

        self.assertEqual("needs_review", result["decision"])
        self.assertIn("low_snr", result["reasons"])

    def test_alignment_support_is_recorded_but_does_not_add_a_vote(self):
        units = [
            {"text": "きみ", "start_sec": 0.0, "end_sec": 0.5, "confidence": 0.9},
            {"text": "の", "start_sec": 0.5, "end_sec": 0.7, "confidence": 0.9},
        ]
        result = evaluate_candidates(
            [_candidate("きみの", "asr-a", alignment_units=units)],
            _fake_phonemize,
        )

        self.assertEqual(1, result["independent_votes"])
        self.assertIn("alignment_supported", result["reasons"])
        self.assertEqual("needs_review", result["decision"])

    def test_empty_transcripts_keep_audio_for_voice_features_only(self):
        result = evaluate_candidates(
            [_candidate(""), _candidate("   ", "asr-b")],
            _fake_phonemize,
        )

        self.assertEqual("unresolved", result["decision"])
        self.assertIn("no_text", result["reasons"])
        self.assertEqual({"voice_features": True, "lyric_training": False}, result["usable_for"])

    def test_no_candidates_is_unresolved(self):
        result = evaluate_candidates([], _fake_phonemize)

        self.assertEqual("unresolved", result["decision"])
        self.assertEqual(0, result["independent_votes"])


class CandidateRecordTests(unittest.TestCase):
    def test_raw_logprob_is_stored_as_uncalibrated_score_not_probability(self):
        record = _candidate(
            "きみの声", "asr-a", score_kind="avg_logprob", score_value=-0.42
        ).to_record()

        self.assertEqual(
            {"kind": "avg_logprob", "value": -0.42, "calibration_status": "uncalibrated"},
            record["score"],
        )
        self.assertEqual("きみの声", record["normalized_text"])
        self.assertFalse([key for key in record if "prob" in key.lower()])

    def test_candidate_without_score_records_null_score(self):
        record = _candidate("きみの声").to_record()

        self.assertIsNone(record["score"])

    def test_candidate_id_is_deterministic_and_depends_on_input_hash(self):
        first = _candidate("きみの声", "asr-a", "raw", "1" * 64)
        same = _candidate("きみの声", "asr-a", "raw", "1" * 64)
        other_input = _candidate("きみの声", "asr-a", "raw", "2" * 64)

        self.assertEqual(first.candidate_id, same.candidate_id)
        self.assertNotEqual(first.candidate_id, other_input.candidate_id)


# {
#   "責務": {"FakeSource": "入力ごとの出力を決めて返す、合成データ用のASR方式"},
#   "フィールド": {
#     "model_id": "方式の識別子",
#     "model_revision": "固定のテスト版",
#     "_outputs": "候補音声名から(文字列, 生スコア, 単語時刻)への対応",
#     "_fail_on": "この名前の音声で例外を送出する"
#   },
#   "処理": ["候補音声名で出力を引き、失敗指定があれば例外を送出する"]
# }
class FakeSource:
    def __init__(self, model_id: str, outputs: dict[str, tuple], fail_on: str | None = None):
        self.model_id = model_id
        self.model_revision = "rev-test"
        self._outputs = outputs
        self._fail_on = fail_on

    def transcribe(self, audio_path: Path):
        if audio_path.name == self._fail_on:
            raise RuntimeError("合成データの失敗")
        return self._outputs[audio_path.name]


class CollectCandidatesTests(unittest.TestCase):
    def test_every_source_runs_on_every_input_with_input_hash_and_kind(self):
        outputs = {"raw.wav": ("きみの声", -0.3, []), "sep.wav": ("きみの声", None, [])}
        sources = [FakeSource("asr-a", outputs), FakeSource("asr-b", outputs)]
        inputs = [
            {"source_kind": "raw", "audio_path": "raw.wav", "input_audio_sha256": "1" * 64},
            {
                "source_kind": "sep",
                "audio_path": "sep.wav",
                "input_audio_sha256": "2" * 64,
                "input_snr_db": 20.0,
            },
        ]

        candidates, failures = collect_candidates(sources, inputs)

        self.assertEqual(4, len(candidates))
        self.assertEqual([], failures)
        self.assertEqual({"raw", "sep"}, {c.source_kind for c in candidates})
        self.assertEqual("avg_logprob", candidates[0].score_kind)
        self.assertIsNone(candidates[2].score_kind)

    def test_failing_source_is_reported_and_other_candidates_are_kept(self):
        outputs = {"raw.wav": ("きみの声", None, [])}
        sources = [FakeSource("asr-a", outputs, fail_on="raw.wav"), FakeSource("asr-b", outputs)]
        inputs = [{"source_kind": "raw", "audio_path": "raw.wav", "input_audio_sha256": "1" * 64}]

        candidates, failures = collect_candidates(sources, inputs)

        self.assertEqual(["asr-b"], [c.model_id for c in candidates])
        self.assertEqual("asr-a", failures[0]["model_id"])
        self.assertIn("合成データの失敗", failures[0]["reason"])


class TranscriptFingerprintTests(unittest.TestCase):
    def test_same_inputs_give_same_fingerprint_and_any_change_differs(self):
        base = transcript_fingerprint("きみの声", "1" * 64, ["asr-a@rev-1"], "rule-1")

        self.assertEqual(
            base, transcript_fingerprint("きみの声", "1" * 64, ["asr-a@rev-1"], "rule-1")
        )
        self.assertNotEqual(
            base, transcript_fingerprint("きみの星", "1" * 64, ["asr-a@rev-1"], "rule-1")
        )
        self.assertNotEqual(
            base, transcript_fingerprint("きみの声", "2" * 64, ["asr-a@rev-1"], "rule-1")
        )
        self.assertNotEqual(
            base, transcript_fingerprint("きみの声", "1" * 64, ["asr-a@rev-2"], "rule-1")
        )
        self.assertNotEqual(
            base, transcript_fingerprint("きみの声", "1" * 64, ["asr-a@rev-1"], "rule-2")
        )


class PlanReanalysisTests(unittest.TestCase):
    _UNITS = [
        {"text": "きみ", "start_sec": 0.0, "end_sec": 0.5, "confidence": 0.9},
        {"text": "の", "start_sec": 0.5, "end_sec": 0.7, "confidence": 0.9},
        {"text": "声", "start_sec": 0.7, "end_sec": 1.1, "confidence": 0.8},
        {"text": "が", "start_sec": 1.1, "end_sec": 1.3, "confidence": 0.9},
    ]

    def test_unchanged_transcript_keeps_everything(self):
        plan = plan_reanalysis("きみの声が", "きみの声が", self._UNITS)

        self.assertEqual("keep", plan["action"])
        self.assertEqual([0, 1, 2, 3], plan["kept_unit_indices"])
        self.assertEqual([], plan["invalidated_unit_indices"])

    def test_punctuation_only_change_keeps_phoneme_alignment(self):
        plan = plan_reanalysis("きみの声が", "きみの、声が", self._UNITS)

        self.assertEqual("keep", plan["action"])

    def test_correction_reanalyzes_only_the_changed_unit(self):
        plan = plan_reanalysis("きみの声が", "きみの星が", self._UNITS)

        self.assertEqual("reanalyze_changed_span", plan["action"])
        self.assertEqual([2], plan["invalidated_unit_indices"])
        self.assertEqual([0, 1, 3], plan["kept_unit_indices"])

    def test_sokuon_correction_invalidates_only_the_affected_unit(self):
        units = [
            {"text": "きっ", "start_sec": 0.0, "end_sec": 0.4, "confidence": 0.9},
            {"text": "て", "start_sec": 0.4, "end_sec": 0.6, "confidence": 0.9},
            {"text": "ね", "start_sec": 0.6, "end_sec": 0.8, "confidence": 0.9},
        ]
        plan = plan_reanalysis("きって ね", "きて ね", units)

        self.assertEqual([0], plan["invalidated_unit_indices"])
        self.assertEqual([1, 2], plan["kept_unit_indices"])

    def test_units_missing_from_the_new_transcript_are_invalidated(self):
        units = [
            {"text": "きみ", "start_sec": 0.0, "end_sec": 0.5, "confidence": 0.9},
            {"text": "空白", "start_sec": 0.5, "end_sec": 0.9, "confidence": 0.9},
        ]
        plan = plan_reanalysis("きみの", "きみの", units)

        self.assertEqual([1], plan["invalidated_unit_indices"])
        self.assertEqual("reanalyze_changed_span", plan["action"])

    def test_without_units_any_change_requires_full_reanalysis(self):
        plan = plan_reanalysis("きみの声", "きみの星", [])

        self.assertEqual("reanalyze_all", plan["action"])
        self.assertEqual([], plan["kept_unit_indices"])


# {
#   "責務": {"CandidateAlignmentTests": "候補ごとの音素整合の成否・理由と選択理由を確認する"},
#   "処理": [
#     "単語整合が一致・不一致・無しの各候補で成否と理由を検証する",
#     "合成データだけで、同じ誤りへの同意と低SNRの候補を区別する"
#   ],
#   "補足": ["合成データのみ。実モデルや非公開の音声・歌詞は使わない。"]
# }
class CandidateAlignmentTests(unittest.TestCase):
    def test_matching_units_are_recorded_as_aligned_with_reason(self):
        units = [
            {"text": "きみ", "start_sec": 0.0, "end_sec": 0.5, "confidence": 0.9},
            {"text": "の", "start_sec": 0.5, "end_sec": 0.7, "confidence": 0.9},
        ]
        result = evaluate_candidates(
            [_candidate("きみの", "asr-a", alignment_units=units)], _fake_phonemize
        )

        (item,) = result["candidate_alignments"]
        self.assertEqual("aligned", item["alignment_status"])
        self.assertEqual("aligned", item["alignment_reason"])
        self.assertTrue(item["selected"])

    def test_mismatching_units_are_recorded_as_failed_with_phoneme_mismatch(self):
        units = [{"text": "あめ", "start_sec": 0.0, "end_sec": 0.5, "confidence": 0.9}]
        result = evaluate_candidates(
            [_candidate("きみの", "asr-a", alignment_units=units)], _fake_phonemize
        )

        (item,) = result["candidate_alignments"]
        self.assertEqual("failed", item["alignment_status"])
        self.assertEqual("phoneme_mismatch", item["alignment_reason"])
        self.assertFalse(any(group["alignment_supported"] for group in result["groups"]))

    def test_missing_or_zero_length_units_give_distinct_failure_reasons(self):
        zero = [{"text": "きみ", "start_sec": 0.5, "end_sec": 0.5, "confidence": 0.9}]
        result = evaluate_candidates(
            [
                _candidate("きみ", "asr-a", alignment_units=[]),
                _candidate("きみ", "asr-b", alignment_units=zero),
            ],
            _fake_phonemize,
        )

        reasons = {
            item["model_id"]: item["alignment_reason"] for item in result["candidate_alignments"]
        }
        self.assertEqual({"asr-a": "no_units", "asr-b": "no_valid_units"}, reasons)

    def test_selection_reason_and_selected_flag_follow_the_majority(self):
        result = evaluate_candidates(
            [
                _candidate("きみの声", "asr-a"),
                _candidate("きみの声", "asr-b"),
                _candidate("君の声", "asr-c"),
            ],
            _fake_phonemize,
        )

        self.assertEqual("needs_review", result["decision"])
        self.assertEqual("majority_backend_support", result["selection_reason"])
        selected = [item for item in result["candidate_alignments"] if item["selected"]]
        # 同じ読みの候補は1つだけを選択済みとして記録する。
        self.assertEqual(1, len(selected))
        self.assertEqual(3, len(result["candidate_alignments"]))

    def test_tied_candidates_record_no_majority_and_no_selected_flag(self):
        result = evaluate_candidates(
            [_candidate("きみの声", "asr-a"), _candidate("君の声", "asr-b")],
            _fake_phonemize,
        )

        self.assertEqual("unresolved", result["decision"])
        self.assertEqual("no_majority", result["selection_reason"])
        self.assertFalse(any(item["selected"] for item in result["candidate_alignments"]))

    def test_low_snr_single_backend_keeps_selection_reason_and_needs_review(self):
        result = evaluate_candidates(
            [_candidate("きみの声", "asr-a", input_snr_db=3.0)], _fake_phonemize
        )

        self.assertEqual("needs_review", result["decision"])
        self.assertEqual("single_backend", result["selection_reason"])
        self.assertIn("low_snr", result["reasons"])
        self.assertEqual(1, result["independent_votes"])


class TranscriptManifestTests(unittest.TestCase):
    def test_manifest_stores_every_candidate_failure_and_projection(self):
        candidates = [
            _candidate("きみの声", "asr-a", "raw", "1" * 64),
            _candidate("きみの声", "asr-b", "sep", "2" * 64),
        ]
        manifest = build_transcript_manifest(
            candidates, [{"source_kind": "cleaned"}], _fake_phonemize
        )

        self.assertEqual(MANIFEST_SCHEMA_VERSION, manifest["schema_version"])
        self.assertEqual(2, len(manifest["candidates"]))
        self.assertEqual([{"source_kind": "cleaned"}], manifest["failures"])
        self.assertEqual("きみの声", manifest["projection"]["selected_text"])
        self.assertEqual("agreed", manifest["projection"]["decision"])
        self.assertIsNone(manifest["lyric_override"])

    def test_manifest_has_no_probability_key_and_is_json_serializable(self):
        candidates = [_candidate("きみの声", "asr-a", score_kind="avg_logprob", score_value=-0.4)]
        manifest = build_transcript_manifest(candidates, [], _fake_phonemize)
        encoded = json.dumps(manifest, ensure_ascii=False)

        self.assertNotIn("probability", encoded)
        self.assertEqual("uncalibrated", manifest["candidates"][0]["score"]["calibration_status"])
        self.assertEqual("not_measured", manifest["evaluation"]["accuracy"]["status"])

    def test_duplicate_candidate_is_stored_once_in_manifest(self):
        candidate = _candidate("きみの声", "asr-a")
        manifest = build_transcript_manifest([candidate, candidate], [], _fake_phonemize)

        self.assertEqual(1, len(manifest["candidates"]))
        self.assertEqual(1, manifest["evaluation"]["independent_votes"])

    def test_low_snr_candidates_are_kept_for_voice_features_but_need_review(self):
        manifest = build_transcript_manifest(
            [_candidate("きみの声", "asr-a", input_snr_db=2.0)], [], _fake_phonemize
        )

        self.assertEqual("needs_review", manifest["projection"]["decision"])
        self.assertTrue(manifest["evaluation"]["usable_for"]["voice_features"])
        self.assertFalse(manifest["evaluation"]["usable_for"]["lyric_training"])

    def test_empty_manifest_is_unresolved_and_keeps_voice_features(self):
        manifest = build_transcript_manifest([], [], _fake_phonemize)

        self.assertEqual("unresolved", manifest["projection"]["decision"])
        self.assertIsNone(manifest["projection"]["selected_text"])
        self.assertTrue(manifest["evaluation"]["usable_for"]["voice_features"])


class LyricCorrectionTests(unittest.TestCase):
    def _manifest(self):
        units = [
            {"text": "きみ", "start_sec": 0.0, "end_sec": 0.5},
            {"text": "の", "start_sec": 0.5, "end_sec": 0.7},
            {"text": "声", "start_sec": 0.7, "end_sec": 1.2},
        ]
        return build_transcript_manifest(
            [
                _candidate("きみの声", "asr-a", "raw", "1" * 64, alignment_units=units),
                _candidate("きみの声", "asr-b", "raw", "1" * 64),
            ],
            [],
            _fake_phonemize,
        )

    def test_correction_marks_old_alignments_stale_and_keeps_raw_candidates(self):
        before = self._manifest()
        after = apply_lyric_correction(before, "きみの海")

        self.assertEqual(before["candidates"], after["candidates"])
        self.assertTrue(
            all(
                item["alignment_status"] == "stale"
                for item in after["evaluation"]["candidate_alignments"]
            )
        )
        self.assertEqual(
            "lyric_corrected", after["evaluation"]["candidate_alignments"][0]["alignment_reason"]
        )
        self.assertEqual(
            "reanalyze_changed_span", after["lyric_override"]["reanalysis_plan"]["action"]
        )
        self.assertEqual(
            [2], after["lyric_override"]["reanalysis_plan"]["invalidated_unit_indices"]
        )
        self.assertEqual("きみの海", after["lyric_override"]["transcript"])

    def test_correction_changes_fingerprint_and_keeps_input_hash(self):
        before = self._manifest()
        after = apply_lyric_correction(before, "きみの海")
        same = apply_lyric_correction(before, "きみの声")

        self.assertNotEqual(
            after["lyric_override"]["fingerprint"], same["lyric_override"]["fingerprint"]
        )
        self.assertEqual("1" * 64, after["candidates"][0]["input_audio_sha256"])

    def test_unchanged_lyric_keeps_alignments_without_reanalysis(self):
        before = self._manifest()
        after = apply_lyric_correction(before, "きみの声")

        self.assertEqual("keep", after["lyric_override"]["reanalysis_plan"]["action"])
        self.assertFalse(
            any(
                item["alignment_status"] == "stale"
                for item in after["evaluation"]["candidate_alignments"]
            )
        )

    def test_input_manifest_is_not_mutated(self):
        before = self._manifest()
        snapshot = json.dumps(before, sort_keys=True, ensure_ascii=False)
        apply_lyric_correction(before, "きみの海")

        self.assertEqual(snapshot, json.dumps(before, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    unittest.main()

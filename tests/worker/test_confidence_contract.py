from __future__ import annotations

import unittest

from your_singer_ml.confidence_contract import (
    CALIBRATION_STATUSES,
    ConfidenceValue,
    apply_domain,
    build_calibration_record,
    compare_scores,
    expected_calibration_error,
    brier_score,
    job_fingerprint,
    layered_calibration_gap,
    map_legacy_status,
    measured_metric_names,
    quality_input_for_weight,
    to_selection_candidate,
    ui_label,
)


# {
#   責務: [ConfidenceContractTests: 信頼度の測定状態・score_kind・校正・用途別の引渡しを架空データで確認する]
#   処理: [1: 異種のscore比較を拒否する 2: 未計測・未校正・測定済0を区別する 3: 校正指標と層別誤差を計算する
#           4: domain shiftと旧記録を未校正側へ倒す 5: 重みへ未校正0を低品質として渡さない]
# }
class ConfidenceContractTests(unittest.TestCase):
    # {
    #   責務: [test_scores_of_different_kinds_are_not_compared: score_kindが違う値の大小比較を拒否する]
    # }
    def test_scores_of_different_kinds_are_not_compared(self):
        cosine = ConfidenceValue(
            raw_score=0.8,
            score_kind="cosine_similarity_clamped",
            calibration_status="uncalibrated",
            model_revision="speaker-fixture-1",
        )
        logprob = ConfidenceValue(
            raw_score=-0.4,
            score_kind="asr_avg_logprob",
            calibration_status="uncalibrated",
            model_revision="asr-fixture-1",
        )
        with self.assertRaisesRegex(ValueError, "score_kind"):
            compare_scores(cosine, logprob)
        same_kind = ConfidenceValue(
            raw_score=0.5,
            score_kind="cosine_similarity_clamped",
            calibration_status="uncalibrated",
            model_revision="speaker-fixture-1",
        )
        self.assertEqual(1, compare_scores(cosine, same_kind))

    # {
    #   責務: [test_unknown_is_not_zero_and_measured_zero_is_kept: 未計測・未校正・測定済0を別の値として扱う]
    # }
    def test_unknown_is_not_zero_and_measured_zero_is_kept(self):
        unknown = ConfidenceValue(
            raw_score=None,
            score_kind="f0_periodicity",
            calibration_status="unavailable",
            model_revision="f0-fixture-1",
        )
        measured_zero = ConfidenceValue(
            raw_score=0.0,
            score_kind="f0_periodicity",
            calibration_status="measured",
            model_revision="f0-fixture-1",
            calibration_dataset_id="calib-fixture-1",
        )
        self.assertIsNone(unknown.raw_score)
        self.assertEqual(0.0, measured_zero.raw_score)
        self.assertNotEqual(unknown.calibration_status, measured_zero.calibration_status)
        # 値があるのに未計測の状態、または値が無いのに測定済の状態は不正として拒否する。
        with self.assertRaises(ValueError):
            ConfidenceValue(
                raw_score=0.3,
                score_kind="f0_periodicity",
                calibration_status="unavailable",
                model_revision="f0-fixture-1",
            )
        with self.assertRaises(ValueError):
            ConfidenceValue(
                raw_score=None,
                score_kind="f0_periodicity",
                calibration_status="measured",
                model_revision="f0-fixture-1",
            )

    # {
    #   責務: [test_ui_never_presents_uncalibrated_score_as_probability: 未校正scoreを正解率に見せない]
    # }
    def test_ui_never_presents_uncalibrated_score_as_probability(self):
        uncalibrated = ConfidenceValue(
            raw_score=0.7,
            score_kind="asr_avg_logprob_exp",
            calibration_status="uncalibrated",
            model_revision="asr-fixture-1",
        )
        label = ui_label(uncalibrated)
        self.assertNotIn("%", label)
        self.assertNotIn("正解率", label)
        self.assertIn("未校正", label)
        calibrated = ConfidenceValue(
            raw_score=0.7,
            score_kind="asr_avg_logprob_exp",
            calibration_status="measured",
            model_revision="asr-fixture-1",
            calibration_dataset_id="calib-fixture-1",
        )
        self.assertIn("校正済", ui_label(calibrated))

    # {
    #   責務: [test_calibration_metrics_require_enough_labels: 校正指標とラベル不足の扱いを確認する]
    # }
    def test_calibration_metrics_require_enough_labels(self):
        probabilities = [0.1, 0.2, 0.8, 0.9]
        labels = [0, 0, 1, 1]
        self.assertAlmostEqual(0.025, brier_score(probabilities, labels), places=6)
        measured = expected_calibration_error(probabilities, labels, bins=2, min_samples=4)
        self.assertEqual("measured", measured["status"])
        self.assertAlmostEqual(0.15, measured["value"], places=6)
        # 少数サンプルのECEで安全と判断しないため、最低件数に満たなければ値を返さない。
        result = expected_calibration_error(probabilities, labels, bins=2, min_samples=10)
        self.assertEqual("insufficient_labels", result["status"])
        self.assertNotIn("value", result)
        with self.assertRaises(ValueError):
            brier_score([0.5], [0, 1])

    # {
    #   責務: [test_layered_gap_separates_domains: 歌唱・発話などの層ごとに校正誤差を分けて記録する]
    # }
    def test_layered_gap_separates_domains(self):
        records = [
            {"domain": "singing", "probability": 0.9, "label": 1},
            {"domain": "singing", "probability": 0.8, "label": 0},
            {"domain": "speech", "probability": 0.9, "label": 1},
            {"domain": "speech", "probability": 0.95, "label": 1},
        ]
        gaps = layered_calibration_gap(records, "domain", bins=2, min_samples=2)
        self.assertEqual({"singing", "speech"}, set(gaps))
        self.assertEqual("measured", gaps["speech"]["status"])
        self.assertEqual("measured", gaps["singing"]["status"])
        self.assertNotEqual(gaps["singing"]["value"], gaps["speech"]["value"])
        sparse = layered_calibration_gap(records, "domain", bins=2, min_samples=3)
        self.assertEqual("insufficient_labels", sparse["singing"]["status"])

    # {
    #   責務: [test_domain_shift_downgrades_calibration: 校正と違う領域では校正済みを名乗らない]
    # }
    def test_domain_shift_downgrades_calibration(self):
        calibrated = ConfidenceValue(
            raw_score=0.6,
            score_kind="speaker_probe",
            calibration_status="measured",
            model_revision="speaker-fixture-2",
            calibration_dataset_id="calib-singing-1",
            calibration_domain="singing",
        )
        same = apply_domain(calibrated, "singing")
        shifted = apply_domain(calibrated, "speech")
        self.assertEqual("measured", same.calibration_status)
        self.assertEqual("uncalibrated", shifted.calibration_status)
        self.assertEqual(0.6, shifted.raw_score)
        self.assertIsNone(shifted.calibration_dataset_id)

    # {
    #   責務: [test_job_fingerprint_changes_with_calibration: 校正や版が変われば学習ジョブの指紋も変わる]
    # }
    def test_job_fingerprint_changes_with_calibration(self):
        base = [
            ConfidenceValue(
                raw_score=0.6,
                score_kind="speaker_probe",
                calibration_status="uncalibrated",
                model_revision="speaker-fixture-2",
            )
        ]
        recalibrated = [
            ConfidenceValue(
                raw_score=0.6,
                score_kind="speaker_probe",
                calibration_status="measured",
                model_revision="speaker-fixture-2",
                calibration_dataset_id="calib-singing-1",
            )
        ]
        self.assertEqual(job_fingerprint(base), job_fingerprint(list(base)))
        self.assertNotEqual(job_fingerprint(base), job_fingerprint(recalibrated))

    # {
    #   責務: [test_old_record_maps_to_legacy_unknown: 旧形式の記録は判別不能な状態として読む]
    # }
    def test_old_record_maps_to_legacy_unknown(self):
        self.assertEqual("measured", map_legacy_status("calibrated"))
        self.assertEqual("uncalibrated", map_legacy_status("uncalibrated"))
        self.assertEqual("unavailable", map_legacy_status("unavailable"))
        self.assertEqual("legacy_unknown", map_legacy_status(None))
        self.assertEqual("invalid", map_legacy_status("bogus"))
        self.assertEqual(
            {"measured", "uncalibrated", "unavailable", "legacy_unknown", "invalid"},
            set(CALIBRATION_STATUSES),
        )
        legacy = ConfidenceValue.from_record({"raw_score": 0.4, "model_revision": "old-1"})
        self.assertEqual("legacy_unknown", legacy.calibration_status)
        self.assertEqual("unknown", legacy.score_kind)

    # {
    #   責務: [test_uncalibrated_zero_is_not_excluded_as_low_quality: 未校正0を低品質として機械除外しない]
    # }
    def test_uncalibrated_zero_is_not_excluded_as_low_quality(self):
        uncalibrated_zero = ConfidenceValue(
            raw_score=0.0,
            score_kind="f0_periodicity",
            calibration_status="uncalibrated",
            model_revision="f0-fixture-1",
        )
        self.assertIsNone(quality_input_for_weight(uncalibrated_zero))
        measured_zero = ConfidenceValue(
            raw_score=0.0,
            score_kind="f0_periodicity",
            calibration_status="measured",
            model_revision="f0-fixture-1",
            calibration_dataset_id="calib-fixture-1",
        )
        self.assertEqual(0.0, quality_input_for_weight(measured_zero))
        unknown = ConfidenceValue(
            raw_score=None,
            score_kind="f0_periodicity",
            calibration_status="unavailable",
            model_revision="f0-fixture-1",
        )
        self.assertIsNone(quality_input_for_weight(unknown))

    # {
    #   責務: [test_selection_handover_keeps_unknown_and_uncalibrated_out_of_scores: 候補判定へ渡す値で未計測・未校正を数値として使わない]
    #   処理: [1: 測定済0・未校正0・未計測を候補へ変換する 2: 測定済0だけ数値で残り、他はNoneになることを確認する 3: 校正済みの指標名だけ集まることを確認する]
    # }
    def test_selection_handover_keeps_unknown_and_uncalibrated_out_of_scores(self):
        values = {
            "speech_preservation": ConfidenceValue(
                raw_score=0.0,
                score_kind="asr_logprob_sigmoid",
                calibration_status="measured",
                model_revision="asr-fixture-1",
                calibration_dataset_id="calib-fixture-1",
            ),
            "music_residual": ConfidenceValue(
                raw_score=0.0,
                score_kind="classifier_music_score",
                calibration_status="uncalibrated",
                model_revision="cls-fixture-1",
            ),
            "artifact": ConfidenceValue(
                raw_score=None,
                score_kind="artifact_score",
                calibration_status="unavailable",
            ),
        }
        candidate = to_selection_candidate("raw-0", values)
        self.assertEqual(candidate["candidate_id"], "raw-0")
        self.assertEqual(candidate["status"], "valid")
        self.assertEqual(
            candidate["metrics"],
            {"speech_preservation": 0.0, "music_residual": None, "artifact": None},
        )
        self.assertEqual(
            candidate["score_kinds"],
            {
                "speech_preservation": "asr_logprob_sigmoid",
                "music_residual": "classifier_music_score",
                "artifact": "artifact_score",
            },
        )
        self.assertEqual(measured_metric_names(values), frozenset({"speech_preservation"}))

    # {
    #   責務: [test_selection_handover_is_not_excluded_as_speech_loss_when_uncalibrated: 未校正0を声の消失として機械除外しない]
    #   処理: [1: 未校正0の speech_preservation を候補判定へ渡す 2: 声の消失ではなく測定欠損として扱われることを確認する]
    # }
    def test_selection_handover_is_not_excluded_as_speech_loss_when_uncalibrated(self):
        from your_singer_ml.candidate_selection import select_for_task

        values = {
            "speech_preservation": ConfidenceValue(
                raw_score=0.0,
                score_kind="asr_logprob_sigmoid",
                calibration_status="uncalibrated",
                model_revision="asr-fixture-1",
            ),
        }
        result = select_for_task("asr", [to_selection_candidate("raw-0", values)], frozenset())
        verdict = result["candidate_verdicts"]["raw-0"]
        self.assertEqual(verdict["verdict"], "exclude")
        self.assertEqual(verdict["reason_codes"], ["unmeasured:speech_preservation"])
        self.assertNotIn("invalid:speech_loss", verdict["reason_codes"])

    # {
    #   責務: [test_calibration_record_without_labels_is_unmeasured: 正解ラベルが無ければ校正指標を記録せず未計測とする]
    #   処理: [1: ラベルなしで記録を作る 2: 未計測と理由が入り校正指標が無いことを確認する 3: 測定済0と混同しないことを確認する]
    # }
    def test_calibration_record_without_labels_is_unmeasured(self):
        record = build_calibration_record(
            [], None, dataset_id=None, domain="singing", model_revision="m-1", bins=2, min_samples=4
        )
        self.assertEqual("unmeasured", record["status"])
        self.assertEqual("no_labels", record["reason"])
        self.assertNotIn("brier", record)
        self.assertNotIn("ece", record)

    # {
    #   責務: [test_calibration_record_keeps_provenance: 測定済の記録に校正データID・領域・版を残す]
    #   処理: [1: 十分な件数で記録を作る 2: Brierと校正誤差とprovenanceが入ることを確認する 3: 校正データIDが無い測定は拒否する]
    # }
    def test_calibration_record_keeps_provenance(self):
        probabilities = [0.1, 0.2, 0.8, 0.9]
        labels = [0, 0, 1, 1]
        record = build_calibration_record(
            probabilities,
            labels,
            dataset_id="cal-fixture-1",
            domain="singing",
            model_revision="m-1",
            bins=2,
            min_samples=4,
        )
        self.assertEqual("measured", record["status"])
        self.assertEqual("cal-fixture-1", record["calibration_dataset_id"])
        self.assertEqual("singing", record["calibration_domain"])
        self.assertEqual("m-1", record["model_revision"])
        self.assertEqual(4, record["count"])
        self.assertAlmostEqual(0.025, record["brier"], places=6)
        self.assertEqual("measured", record["ece"]["status"])
        with self.assertRaises(ValueError):
            build_calibration_record(
                probabilities,
                labels,
                dataset_id=None,
                domain="singing",
                model_revision="m-1",
                bins=2,
                min_samples=4,
            )

    # {
    #   責務: [test_calibration_record_small_sample_keeps_ece_insufficient: 件数不足のECEは値を出さず記録だけ残す]
    #   処理: [1: 最低件数に満たない記録を作る 2: ECEが insufficient_labels で値を持たないことを確認する]
    # }
    def test_calibration_record_small_sample_keeps_ece_insufficient(self):
        record = build_calibration_record(
            [0.2, 0.8],
            [0, 1],
            dataset_id="cal-fixture-2",
            domain="speech",
            model_revision="m-1",
            bins=2,
            min_samples=10,
        )
        self.assertEqual("measured", record["status"])
        self.assertEqual("insufficient_labels", record["ece"]["status"])
        self.assertNotIn("value", record["ece"])

    # {
    #   責務: [test_selection_handover_carries_model_revision_and_original_flag: 候補へ渡す時にモデル版と元音の印が残ることを確認する]
    #   処理: [1: 版の違う測定値と元音フラグ付きで候補を作る 2: model_revisions と is_original が候補に残り、版の不一致で unknown になることを確認する]
    # }
    def test_selection_handover_carries_model_revision_and_original_flag(self):
        from your_singer_ml.candidate_selection import select_for_task

        def values(revision: str) -> dict:
            return {
                "speech_preservation": ConfidenceValue(
                    raw_score=0.9,
                    score_kind="asr_logprob_sigmoid",
                    calibration_status="uncalibrated",
                    model_revision=revision,
                ),
            }

        original = to_selection_candidate("raw-0", values("asr-fixture-1"), is_original=True)
        other = to_selection_candidate("sep-1", values("asr-fixture-2"))
        self.assertEqual(original["model_revisions"], {"speech_preservation": "asr-fixture-1"})
        self.assertTrue(original["is_original"])
        self.assertFalse(other["is_original"])
        result = select_for_task("asr", [original, other], frozenset({"speech_preservation"}))
        self.assertEqual(result["decision"], "unknown")
        self.assertIn("model_revision_mismatch", result["reasons"])


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import copy
import math
import random
import unittest

from your_singer_ml.completion_engine import (
    DESCRIPTION_OFF,
    DESCRIPTION_ON,
    ENGINE_VERSION,
    build_completion_dataset,
    dataset_difference,
    estimate_speaker_feature,
    normalize_observation,
)

CORE = ["a", "i", "u"]
EMBED_A = [1.0, 0.0, 0.0]
EMBED_B = [0.0, 1.0, 0.0]


# {
#   "責務": {"measured": "校正済みの信頼度記録を作る（テスト用の合成値）"},
#   "引数": {"value": "0〜1の値。None なら記録自体を作らない"},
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
#   "責務": {"uncalibrated": "未校正の信頼度記録を作る（確率として扱わない）"},
#   "引数": {"value": "生スコア"},
#   "戻り値": {"record": "calibration_status が uncalibrated の dict"}
# }
def uncalibrated(value: float) -> dict:
    return {
        "raw_score": value,
        "score_kind": "fixture_cosine",
        "calibration_status": "uncalibrated",
    }


# {
#   "責務": {"seg": "既定値が健全な合成の区間入力を作る"},
#   "処理": ["既定値の区間を作る", "指定された項目で上書きする"],
#   "引数": {"segment_id": "区間ID", "speaker": "話者ID", "overrides": "上書きする項目"},
#   "戻り値": {"raw": "入力dict"}
# }
def seg(segment_id: str, speaker: str = "spk_a", **overrides) -> dict:
    raw = {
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
        "speaker_embedding": list(EMBED_A),
    }
    raw.update(overrides)
    return raw


# {
#   "責務": {"full_coverage_segments": "核となる音素を全て3件以上観測した、十分な量の区間を作る"},
#   "処理": ["音素ごとに3件の区間を作る", "f0 は小さな変動を付けて決定的に変える"],
#   "戻り値": {"segments": "区間入力の配列"}
# }
def full_coverage_segments(speaker: str = "spk_a") -> list[dict]:
    segments = []
    pitches = [210.0, 220.0, 230.0, 225.0, 215.0, 222.0, 218.0, 224.0, 219.0]
    index = 0
    for phoneme in CORE:
        for _ in range(3):
            segments.append(
                seg(
                    f"{speaker}-{phoneme}-{index}",
                    speaker,
                    domain="singing",
                    phonemes=[{"phoneme": phoneme, "confidence": measured(0.9)}],
                    f0_median_hz=pitches[index % len(pitches)],
                )
            )
            index += 1
    return segments


class CompletionEngineInputTests(unittest.TestCase):
    # {
    #   "責務": {"CompletionEngineInputTests": "入力の検証と、入力順に依存しない決定性を確認する"},
    #   "処理": ["不正な入力を拒否する", "入力順を変えても指紋と区間の結果が同じであることを確認する"]
    # }

    # {
    #   "責務": {"test_invalid_inputs_are_rejected": "語彙違い・重複・生成会話の不正を拒否する"}
    # }
    def test_invalid_inputs_are_rejected(self):
        with self.assertRaisesRegex(ValueError, "domain"):
            normalize_observation(seg("x1", domain="unknown"))
        with self.assertRaisesRegex(ValueError, "除外理由"):
            normalize_observation(seg("x2", exclusion_reason="bad_reason"))
        with self.assertRaisesRegex(ValueError, "トーク"):
            normalize_observation(seg("x3", domain="singing", source_id="generated:c1"))
        with self.assertRaisesRegex(ValueError, "重複"):
            build_completion_dataset([seg("dup"), seg("dup")], enabled=True, core_phonemes=CORE)

    # {
    #   "責務": {"test_result_does_not_depend_on_input_order": "入力順を変えても指紋・区間の結果が一致する"}
    # }
    def test_result_does_not_depend_on_input_order(self):
        segments = full_coverage_segments() + [seg("tail-1", "spk_b")]
        shuffled = copy.deepcopy(segments)
        random.Random(7).shuffle(shuffled)
        first = build_completion_dataset(segments, enabled=True, core_phonemes=CORE)
        second = build_completion_dataset(shuffled, enabled=True, core_phonemes=CORE)
        self.assertEqual(first["dataset_fingerprint"], second["dataset_fingerprint"])
        self.assertEqual(first["input_fingerprint"], second["input_fingerprint"])
        self.assertEqual(first["segments"], second["segments"])
        self.assertEqual(ENGINE_VERSION, first["engine_version"])


class ConfidenceAndStateTests(unittest.TestCase):
    # {
    #   "責務": {"ConfidenceAndStateTests": "信頼度による状態・重み・除外の違いを確認する"},
    #   "処理": ["測定済みゼロは未計測と違い、低重みで残す", "未計測・未校正は除外も低重みもしない", "有用な情報が無い区間だけ破棄する"]
    # }

    # {
    #   "責務": {"test_measured_zero_is_rejected": "測定済み0は有用な情報が無い失敗として除外する（C#の自動補正と同じ決定）"}
    # }
    def test_measured_zero_is_rejected(self):
        for field in ("asr_confidence", "alignment_confidence"):
            with self.subTest(field=field):
                result = build_completion_dataset(
                    [seg("zero", **{field: measured(0.0)})], enabled=True, core_phonemes=CORE
                )
                segment = result["segments"][0]
                self.assertEqual("rejected", segment["state"])
                self.assertFalse(segment["usable"])
                self.assertEqual("no_usable_information", segment["exclusion_reason"])
                self.assertEqual(0.0, segment["weight_factor"])

    # {
    #   "責務": {"test_small_measured_value_is_kept_as_low_weight": "0より大きく低い測定値は除外せず重みを下げて残す"}
    # }
    def test_small_measured_value_is_kept_as_low_weight(self):
        result = build_completion_dataset(
            [seg("low", asr_confidence=measured(0.2))], enabled=True, core_phonemes=CORE
        )
        segment = result["segments"][0]
        self.assertEqual("weak_observed", segment["state"])
        self.assertEqual(0.25, segment["weight_factor"])
        self.assertTrue(segment["usable"])
        self.assertIn("very_low_confidence:asr", segment["reason_codes"])

    # {
    #   "責務": {"test_unmeasured_and_uncalibrated_are_not_excluded": "未計測・未校正の信頼度で除外も低重みもしない"}
    # }
    def test_unmeasured_and_uncalibrated_are_not_excluded(self):
        result = build_completion_dataset(
            [
                seg("none", asr_confidence=None, alignment_confidence=None),
                seg(
                    "uncal",
                    asr_confidence=uncalibrated(0.01),
                    alignment_confidence=uncalibrated(0.0),
                ),
            ],
            enabled=True,
            core_phonemes=CORE,
        )
        for segment in result["segments"]:
            self.assertTrue(segment["usable"], segment["segment_id"])
            self.assertEqual("observed", segment["state"])
            self.assertEqual(1.0, segment["weight_factor"])
        self.assertIn("confidence_uncalibrated:asr", result["segments"][1]["reason_codes"])

    # {
    #   "責務": {"test_invalid_confidence_is_not_used_as_low_value": "矛盾する信頼度記録を低値扱いせず、区間は残す"}
    # }
    def test_invalid_confidence_is_not_used_as_low_value(self):
        broken = {"raw_score": 0.1, "score_kind": "x", "calibration_status": "measured"}
        result = build_completion_dataset(
            [seg("broken", asr_confidence=broken)], enabled=True, core_phonemes=CORE
        )
        self.assertTrue(result["segments"][0]["usable"])
        self.assertEqual(1.0, result["segments"][0]["weight_factor"])
        self.assertIn("confidence_invalid:asr", result["segments"][0]["reason_codes"])

    # {
    #   "責務": {"test_hard_exclusions_are_rejected_in_both_modes": "誤話者・破損などは ON/OFF のどちらでも除外する"}
    # }
    def test_hard_exclusions_are_rejected_in_both_modes(self):
        raw = [seg("wrong", exclusion_reason="wrong_speaker"), seg("ok")]
        for enabled in (True, False):
            result = build_completion_dataset(raw, enabled=enabled, core_phonemes=CORE)
            wrong = next(s for s in result["segments"] if s["segment_id"] == "wrong")
            self.assertTrue(
                next(s for s in result["segments"] if s["segment_id"] == "ok")["usable"]
            )
            self.assertEqual("rejected", wrong["state"])
            self.assertFalse(wrong["usable"])
            self.assertEqual({"wrong_speaker": 1}, result["summary"]["exclusions"])

    # {
    #   "責務": {"test_segment_without_any_information_is_rejected": "音素も音高も話者特徴も無い区間だけ破棄する"}
    # }
    def test_segment_without_any_information_is_rejected(self):
        empty = seg("empty", phonemes=[], speaker_embedding=None)
        result = build_completion_dataset([empty], enabled=True, core_phonemes=CORE)
        self.assertEqual("rejected", result["segments"][0]["state"])
        self.assertEqual("no_usable_information", result["segments"][0]["exclusion_reason"])


class OutlierAndLabelCorrectionTests(unittest.TestCase):
    # {
    #   "責務": {"OutlierAndLabelCorrectionTests": "外れ値の補正・破棄と、音素ラベル補正の採用条件を確認する"},
    #   "処理": ["中程度の外れ値は境界へ戻し、極端な外れ値は他に使える情報が残れば最低帯の重みで残し、残らなければ破棄する", "補正は被覆が十分でも行う", "補正候補は採用基準で判定する"]
    # }

    # {
    #   "責務": {"_pitch_group": "同じ話者の正常な音高の区間を作る"},
    #   "戻り値": {"segments": "正常な f0 の区間入力の配列"}
    # }
    def _pitch_group(self, speaker: str = "spk_a") -> list[dict]:
        normal = [210.0, 220.0, 230.0, 225.0, 215.0, 222.0, 218.0]
        return [
            seg(f"{speaker}-n{i}", speaker, domain="singing", f0_median_hz=value)
            for i, value in enumerate(normal)
        ]

    # {
    #   "責務": {"test_moderate_pitch_outlier_is_corrected_to_boundary": "中程度の音高外れ値を境界へ補正し、観測値は残す"}
    # }
    def test_moderate_pitch_outlier_is_corrected_to_boundary(self):
        raw = self._pitch_group() + [seg("jump", "spk_a", domain="singing", f0_median_hz=290.0)]
        result = build_completion_dataset(raw, enabled=True, core_phonemes=CORE)
        jump = next(s for s in result["segments"] if s["segment_id"] == "jump")
        self.assertEqual("corrected", jump["state"])
        self.assertEqual(0.75, jump["weight_factor"])
        record = next(r for r in jump["records"] if r["method"] == "robust-outlier-correction")
        self.assertEqual(290.0, record["original_value"])
        self.assertLess(record["corrected_value"], 290.0)
        self.assertEqual("uncalibrated", record["confidence"]["calibration_status"])
        self.assertEqual(jump["projected"]["f0_median_hz"], record["corrected_value"])

    # {
    #   "責務": {"test_extreme_pitch_outlier_is_kept_as_very_low_weight": "2オクターブ級の極端な外れ値も、他に有用な情報があれば低重みで残し、音高を境界へ写す"}
    # }
    def test_extreme_pitch_outlier_is_kept_as_very_low_weight(self):
        raw = self._pitch_group() + [seg("octave", "spk_a", domain="singing", f0_median_hz=880.0)]
        result = build_completion_dataset(raw, enabled=True, core_phonemes=CORE)
        octave = next(s for s in result["segments"] if s["segment_id"] == "octave")
        self.assertEqual("corrected", octave["state"])
        # 指定された最低帯の重み。定数を経由せず値そのものを確認する。
        self.assertEqual(0.25, octave["weight_factor"])
        self.assertTrue(octave["usable"])
        self.assertIsNone(octave["exclusion_reason"])
        record = next(
            r for r in octave["records"] if r["method"] == "robust-extreme-outlier-downweight"
        )
        self.assertEqual("extreme_outlier_downweighted:f0_median_hz", record["reason"])
        self.assertEqual(880.0, record["original_value"])
        # このfixtureの上側の補正境界。中央値とMADから独立に求めた値（log2の中央値7.787888、
        # ばらつき1/12、z=3.5）と一致することを確認する。
        self.assertAlmostEqual(270.513, octave["projected"]["f0_median_hz"], places=3)
        self.assertEqual(270.513, round(record["corrected_value"], 3))

    # {
    #   "責務": {"test_extreme_outlier_with_only_speaker_embedding_is_kept": "外れ値の特徴しか無くても、話者特徴が残る区間は低重みで残す"}
    # }
    def test_extreme_outlier_with_only_speaker_embedding_is_kept(self):
        raw = self._pitch_group() + [
            seg(
                "embedded",
                "spk_a",
                domain="singing",
                f0_median_hz=880.0,
                phonemes=[],
                speaker_embedding=list(EMBED_A),
            )
        ]
        result = build_completion_dataset(raw, enabled=True, core_phonemes=CORE)
        embedded = next(s for s in result["segments"] if s["segment_id"] == "embedded")
        self.assertEqual("corrected", embedded["state"])
        self.assertEqual(0.25, embedded["weight_factor"])
        self.assertTrue(embedded["usable"])
        self.assertIsNone(embedded["exclusion_reason"])

    # {
    #   "責務": {"test_two_extreme_features_are_rejected_together": "音高と長さの両方が極端な区間は、互いを残せる情報と数えず除外する"}
    # }
    def test_two_extreme_features_are_rejected_together(self):
        raw = self._pitch_group() + [
            seg(
                "double",
                "spk_a",
                domain="singing",
                f0_median_hz=880.0,
                duration_s=30.0,
                phonemes=[],
                speaker_embedding=None,
                asr_confidence=None,
                alignment_confidence=None,
            )
        ]
        result = build_completion_dataset(raw, enabled=True, core_phonemes=CORE)
        double = next(s for s in result["segments"] if s["segment_id"] == "double")
        self.assertEqual("rejected", double["state"])
        self.assertFalse(double["usable"])
        self.assertEqual(0.0, double["weight_factor"])
        self.assertIn(
            double["exclusion_reason"],
            ("extreme_outlier:f0_median_hz", "extreme_outlier:duration_s"),
        )

    # {
    #   "責務": {"test_pitch_interpolation_uses_corrected_pitch": "音高補間は観測の極端な値ではなく補正後の音高で集計する"}
    # }
    def test_pitch_interpolation_uses_corrected_pitch(self):
        raw = self._pitch_group() + [
            seg("f-norm", "spk_a", domain="singing", condition="falsetto", f0_median_hz=220.0),
            seg("f-jump", "spk_a", domain="singing", condition="falsetto", f0_median_hz=880.0),
            seg("f-missing", "spk_a", domain="singing", condition="falsetto", f0_median_hz=None),
        ]
        result = build_completion_dataset(raw, enabled=True, core_phonemes=CORE)
        estimate = next(e for e in result["estimates"] if e.get("segment_id") == "f-missing")
        self.assertEqual("same_condition_group", estimate["reason"])
        # 補正後の音高266.803と220.0の中央値。補正しない880.0を使うと550.0になる。
        self.assertAlmostEqual(243.401, estimate["estimated_value"], places=3)

    # {
    #   "責務": {"test_extreme_outlier_without_other_information_is_rejected": "外れ値の音高しか有用な情報が残らない区間は従来どおり除外する"}
    # }
    def test_extreme_outlier_without_other_information_is_rejected(self):
        raw = self._pitch_group() + [
            seg(
                "lonely",
                "spk_a",
                domain="singing",
                f0_median_hz=880.0,
                duration_s=None,
                phonemes=[],
                speaker_embedding=None,
                asr_confidence=None,
                alignment_confidence=None,
            )
        ]
        result = build_completion_dataset(raw, enabled=True, core_phonemes=CORE)
        lonely = next(s for s in result["segments"] if s["segment_id"] == "lonely")
        self.assertEqual("rejected", lonely["state"])
        self.assertFalse(lonely["usable"])
        self.assertEqual(0.0, lonely["weight_factor"])
        self.assertEqual("extreme_outlier:f0_median_hz", lonely["exclusion_reason"])

    # {
    #   "責務": {"test_correction_applies_even_with_full_coverage": "50音が十分あっても必要な外れ値補正をONで行う"}
    # }
    def test_correction_applies_even_with_full_coverage(self):
        raw = full_coverage_segments() + [
            seg("spike", "spk_a", domain="singing", f0_median_hz=290.0)
        ]
        raw += [seg(f"more-{i}", "spk_a", domain="singing", f0_median_hz=220.0) for i in range(4)]
        result = build_completion_dataset(raw, enabled=True, core_phonemes=CORE)
        spike = next(s for s in result["segments"] if s["segment_id"] == "spike")
        self.assertEqual("corrected", spike["state"])
        off = build_completion_dataset(raw, enabled=False, core_phonemes=CORE)
        spike_off = next(s for s in off["segments"] if s["segment_id"] == "spike")
        self.assertEqual("observed", spike_off["state"])
        self.assertEqual(290.0, spike_off["projected"]["f0_median_hz"])

    # {
    #   "責務": {"test_verified_label_fix_is_applied": "2方式一致・閾値以上の補正候補だけを採用する"}
    # }
    def test_verified_label_fix_is_applied(self):
        raw = [seg("lab", phonemes=[{"phoneme": "a", "confidence": measured(0.2)}])]
        fix = {
            "segment_id": "lab",
            "from": "a",
            "to": "i",
            "verified": True,
            "confidence": 0.8,
            "improvement": 0.3,
        }
        result = build_completion_dataset(
            raw, enabled=True, core_phonemes=CORE, label_corrections=[fix]
        )
        segment = result["segments"][0]
        self.assertEqual("corrected", segment["state"])
        self.assertEqual("transcript-consensus-1", segment["method"])
        self.assertEqual("applied", segment["application_status"])
        self.assertEqual("i", segment["records"][0]["corrected_value"])

        weak = dict(fix, verified=False)
        result = build_completion_dataset(
            raw, enabled=True, core_phonemes=CORE, label_corrections=[weak]
        )
        segment = result["segments"][0]
        self.assertEqual("weak_observed", segment["state"])
        self.assertEqual("deferred", segment["application_status"])

    # {
    #   "責務": {"test_stale_label_fix_is_rejected": "学習入力に無い区間や元ラベルの補正候補を拒否する"}
    # }
    def test_stale_label_fix_is_rejected(self):
        raw = [seg("lab")]
        stale = {
            "segment_id": "gone",
            "from": "a",
            "to": "i",
            "verified": True,
            "confidence": 0.9,
            "improvement": 0.5,
        }
        with self.assertRaisesRegex(ValueError, "区間が学習入力にありません"):
            build_completion_dataset(
                raw, enabled=True, core_phonemes=CORE, label_corrections=[stale]
            )


class EstimationTests(unittest.TestCase):
    # {
    #   "責務": {"EstimationTests": "欠損音素・少量の音素・文脈の補間を、推定の記録として分けて残すことを確認する"}
    # }

    # {
    #   "責務": {"test_missing_phoneme_uses_other_phoneme_references": "他音素の参照から話者特徴を推定し、観測の被覆は増やさない"}
    # }
    def test_missing_phoneme_uses_other_phoneme_references(self):
        raw = [
            seg(f"ref-{i}", phonemes=[{"phoneme": "a", "confidence": measured(0.9)}])
            for i in range(3)
        ]
        result = build_completion_dataset(raw, enabled=True, core_phonemes=["a", "u"])
        missing = [e for e in result["estimates"] if e["phoneme"] == "u"]
        self.assertEqual(1, len(missing))
        self.assertEqual("cross-phoneme-speaker-feature-estimation", missing[0]["method"])
        self.assertEqual("applied", missing[0]["application_status"])
        self.assertEqual([1.0, 0.0, 0.0], missing[0]["result_values"])
        self.assertEqual("uncalibrated", missing[0]["confidence"]["calibration_status"])
        self.assertTrue(all(s["state"] != "estimated" for s in result["segments"][:3]))

    # {
    #   "責務": {"test_missing_phoneme_without_references_is_deferred": "参照が無ければ推定せず保留の記録にする"}
    # }
    def test_missing_phoneme_without_references_is_deferred(self):
        raw = [seg("solo", speaker_embedding=None)]
        result = build_completion_dataset(raw, enabled=True, core_phonemes=["a", "u"])
        missing = next(e for e in result["estimates"] if e["phoneme"] == "u")
        self.assertEqual("missing-phoneme-generation", missing["method"])
        self.assertEqual("deferred", missing["application_status"])
        self.assertIsNone(missing["result_values"])

    # {
    #   "責務": {"test_sparse_phoneme_gets_prior_and_keeps_observations": "観測の少ない音素は話者の音高の事前分布で補助推定する"}
    # }
    def test_sparse_phoneme_gets_prior_and_keeps_observations(self):
        raw = [
            seg(f"s{i}", f0_median_hz=f0, phonemes=[{"phoneme": "a", "confidence": measured(0.9)}])
            for i, f0 in enumerate([210.0, 220.0, 230.0, 225.0, 215.0])
        ]
        raw.append(
            seg("rare", f0_median_hz=None, phonemes=[{"phoneme": "u", "confidence": measured(0.9)}])
        )
        result = build_completion_dataset(raw, enabled=True, core_phonemes=["a", "u"])
        sparse = next(
            e for e in result["estimates"] if e["phoneme"] == "u" and e["segment_id"] is None
        )
        self.assertEqual("sparse-support-prior", sparse["method"])
        self.assertEqual(1, sparse["support_count"])
        self.assertGreater(sparse["estimated_value"], 0.0)

    # {
    #   "責務": {"test_missing_pitch_is_interpolated_from_same_condition": "欠損音高の歌唱区間を同じ発声条件の音高から補間の記録にする"}
    # }
    def test_missing_pitch_is_interpolated_from_same_condition(self):
        raw = [
            seg("c1", domain="singing", f0_median_hz=200.0, condition="head"),
            seg("c2", domain="singing", f0_median_hz=240.0, condition="head"),
            seg("gap", domain="singing", f0_median_hz=None, condition="head"),
        ]
        result = build_completion_dataset(raw, enabled=True, core_phonemes=CORE)
        interp = next(e for e in result["estimates"] if e["segment_id"] == "gap")
        self.assertEqual("context-range-interpolation", interp["method"])
        self.assertEqual("same_condition_group", interp["reason"])
        # 対数尺度の中央値は幾何平均になる（200Hzと240Hzならsqrt(200*240)）。
        self.assertAlmostEqual(math.sqrt(200.0 * 240.0), interp["estimated_value"], places=6)
        gap = next(s for s in result["segments"] if s["segment_id"] == "gap")
        self.assertIsNone(gap["projected"]["f0_median_hz"])

    # {
    #   "責務": {"test_unvoiced_pitch_is_not_interpolated": "無声（f0=0）の区間は補間しない"}
    # }
    def test_unvoiced_pitch_is_not_interpolated(self):
        raw = [seg("silent", domain="singing", f0_median_hz=0.0)]
        result = build_completion_dataset(raw, enabled=True, core_phonemes=CORE)
        self.assertFalse([e for e in result["estimates"] if e["segment_id"] == "silent"])

    # {
    #   "責務": {"test_speaker_feature_estimation_rejects_bad_references": "次元不一致・ゼロノルム・参照不足を推定しない"}
    # }
    def test_speaker_feature_estimation_rejects_bad_references(self):
        self.assertIsNone(estimate_speaker_feature([[1.0, 0.0]])[0])
        centroid, consistency, reason = estimate_speaker_feature([[1.0, 0.0], [1.0, 0.0, 0.0]])
        self.assertIsNone(centroid)
        self.assertEqual("dimension_mismatch", reason)
        self.assertIsNone(estimate_speaker_feature([[0.0, 0.0], [0.0, 0.0]])[0])
        centroid, consistency, reason = estimate_speaker_feature([[1.0, 0.0], [1.0, 0.0]])
        self.assertEqual("ok", reason)
        self.assertAlmostEqual(1.0, consistency)


class OnOffAndGeneratedTests(unittest.TestCase):
    # {
    #   "責務": {"OnOffAndGeneratedTests": "ON/OFF による学習候補の差分と、生成会話の扱いを確認する"},
    #   "処理": ["OFFは観測を優先し補正・推定をしない", "ONとOFFの差分を区間ごとに追跡できる", "生成会話はONだけ低重みで追加する"]
    # }

    # {
    #   "責務": {"_mixed_input": "ON/OFF の差が出る区間を含む入力を作る"},
    #   "戻り値": {"raw": "入力の配列"}
    # }
    def _mixed_input(self) -> list[dict]:
        raw = [
            seg(f"n{i}", f0_median_hz=f0)
            for i, f0 in enumerate([210.0, 220.0, 230.0, 225.0, 215.0, 222.0])
        ]
        raw.append(seg("spike", f0_median_hz=290.0))
        raw.append(seg("weak", asr_confidence=measured(0.5)))
        raw.append(seg("gen", source_id="generated:c-1", domain="talk"))
        return raw

    # {
    #   "責務": {"test_off_keeps_observations_and_drops_generated": "OFFは補正・推定をせず、生成会話を追加しない"}
    # }
    def test_off_keeps_observations_and_drops_generated(self):
        result = build_completion_dataset(self._mixed_input(), enabled=False, core_phonemes=CORE)
        self.assertEqual([], result["estimates"])
        by_id = {s["segment_id"]: s for s in result["segments"]}
        self.assertEqual("observed", by_id["spike"]["state"])
        self.assertEqual("observed", by_id["weak"]["state"])
        self.assertEqual(1.0, by_id["weak"]["weight_factor"])
        self.assertEqual("rejected", by_id["gen"]["state"])
        self.assertEqual("generated_disabled", by_id["gen"]["exclusion_reason"])

    # {
    #   "責務": {"test_on_corrects_and_records_generated_as_low_weight": "ONは補正・低重みの候補化・生成会話の追加を行う"}
    # }
    def test_on_corrects_and_records_generated_as_low_weight(self):
        result = build_completion_dataset(self._mixed_input(), enabled=True, core_phonemes=CORE)
        by_id = {s["segment_id"]: s for s in result["segments"]}
        self.assertEqual("corrected", by_id["spike"]["state"])
        self.assertEqual("weak_observed", by_id["weak"]["state"])
        self.assertEqual(0.5, by_id["weak"]["weight_factor"])
        self.assertEqual("estimated", by_id["gen"]["state"])
        self.assertEqual(0.5, by_id["gen"]["weight_factor"])
        self.assertIsNone(by_id["gen"]["projected"]["f0_median_hz"])
        # 生成会話の話者特徴は観測の参照に使わないため、学習投影にも載せない。
        self.assertIsNone(by_id["gen"]["speaker_embedding"])

    # {
    #   "責務": {"test_on_off_difference_is_traceable": "ON/OFFの差分と指紋の差を区間ごとに一覧にできる"}
    # }
    def test_on_off_difference_is_traceable(self):
        raw = self._mixed_input()
        on = build_completion_dataset(raw, enabled=True, core_phonemes=CORE)
        off = build_completion_dataset(raw, enabled=False, core_phonemes=CORE)
        diff = dataset_difference(on, off)
        self.assertTrue(diff["dataset_changed"])
        changed = {(d["segment_id"], d["field"]) for d in diff["differences"]}
        self.assertIn(("spike", "state"), changed)
        self.assertIn(("spike", "projected"), changed)
        self.assertIn(("weak", "weight_factor"), changed)
        self.assertIn(("gen", "usable"), changed)
        self.assertIn((None, "estimates"), changed)
        self.assertNotEqual(on["input_fingerprint"], off["input_fingerprint"])
        self.assertNotEqual(on["dataset_fingerprint"], off["dataset_fingerprint"])

    # {
    #   "責務": {"test_same_input_gives_same_fingerprints": "同じ入力・同じ指定なら、何度作っても指紋が一致する"}
    # }
    def test_same_input_gives_same_fingerprints(self):
        raw = self._mixed_input()
        first = build_completion_dataset(raw, enabled=False, core_phonemes=CORE)
        second = build_completion_dataset(copy.deepcopy(raw), enabled=False, core_phonemes=CORE)
        self.assertEqual(first["dataset_fingerprint"], second["dataset_fingerprint"])
        self.assertEqual(first["input_fingerprint"], second["input_fingerprint"])

    # {
    #   "責務": {"test_on_off_mismatch_is_rejected": "ON/OFFの指定が逆の結果を差分に使わない"}
    # }
    def test_on_off_mismatch_is_rejected(self):
        on = build_completion_dataset(self._mixed_input(), enabled=True, core_phonemes=CORE)
        with self.assertRaisesRegex(ValueError, "逆"):
            dataset_difference(on, on)

    # {
    #   "責務": {"test_ui_descriptions_do_not_claim_certainty": "UI説明の定数が効果を断定しない（必ず・確実などを含まない）"},
    #   "処理": ["ONとOFFの説明が空でないことを確認する", "断定の語を含まないことを確認する"]
    # }
    def test_ui_descriptions_do_not_claim_certainty(self):
        for text in (DESCRIPTION_ON, DESCRIPTION_OFF):
            self.assertTrue(text)
            for absolute in ("必ず", "確実", "常に", "本人らしさが下が"):
                self.assertNotIn(absolute, text)


if __name__ == "__main__":
    unittest.main()

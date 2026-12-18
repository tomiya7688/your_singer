from __future__ import annotations

import array
import math
import random
import unittest

from your_singer_ml.audio_features import _estimate_pitch
from your_singer_ml.f0_octave import (
    classify_octave_relation,
    default_estimators,
    estimate_frame_series,
    estimate_yin_pitch,
    judge_frames,
    score_against_reference,
    summarize_relations,
)


# {
#   責務: [make_tone: 既知の周波数の正弦波PCM16を作る]
#   引数: [freq: 基本周波数(Hz), sample_rate: サンプルレート, seconds: 長さ(秒), amplitude: 振幅, noise: 雑音の振幅, seed: 雑音の乱数種]
#   戻り値: [samples: PCM16モノラル音声]
# }
def make_tone(
    freq: float,
    sample_rate: int,
    seconds: float = 0.5,
    amplitude: float = 8000.0,
    noise: float = 0.0,
    seed: int = 1,
) -> array.array:
    rng = random.Random(seed)
    values = array.array("h")
    for index in range(int(sample_rate * seconds)):
        value = amplitude * math.sin(2.0 * math.pi * freq * index / sample_rate)
        if noise:
            value += rng.uniform(-noise, noise)
        values.append(max(-32768, min(32767, int(value))))
    return values


# {
#   責務: [ToneEstimatorTests: 既知周波数の正弦波で推定と照合の挙動を確認する]
#   処理: [1: 複数サンプルレートで基音を確認する 2: 無音・オクターブ差・不一致・推定器欠落を確認する]
# }
class ToneEstimatorTests(unittest.TestCase):
    # {
    #   責務: [test_yin_tracks_pure_tone_across_sample_rates: YINが純音の基音を各サンプルレートで求めることを確認する]
    #   処理: [1: 220Hzの純音を16k/44.1k/48kで推定する 2: 50セント以内であることを確認する]
    # }
    def test_yin_tracks_pure_tone_across_sample_rates(self) -> None:
        for rate in (16000, 44100, 48000):
            with self.subTest(rate=rate):
                pitch, confidence = estimate_yin_pitch(make_tone(220.0, rate), rate)
                self.assertIsNotNone(pitch)
                cents = 1200.0 * math.log2(pitch / 220.0)
                self.assertLessEqual(abs(cents), 50.0)
                self.assertGreater(confidence, 0.5)

    # {
    #   責務: [test_both_estimators_agree_on_clean_tone: 2推定器が同じ純音で一致することを確認する]
    #   処理: [1: 330Hzの純音で自己相関とYINを求める 2: judge_frames で agree と採用を確認する]
    # }
    def test_both_estimators_agree_on_clean_tone(self) -> None:
        rate = 44100
        series = estimate_frame_series(make_tone(330.0, rate, 0.3), rate, default_estimators())
        judged = judge_frames(series["autocorrelation"], series["yin"])
        self.assertTrue(judged)
        relations = {item["relation"] for item in judged}
        self.assertEqual(relations, {"agree"})
        self.assertTrue(all(item["adopted_hz"] is not None for item in judged))

    # {
    #   責務: [test_silence_is_unvoiced: 無音が無声として扱われることを確認する]
    #   処理: [1: 無音で両推定器を走らせる 2: 両方未検出で unvoiced になることを確認する]
    # }
    def test_silence_is_unvoiced(self) -> None:
        rate = 16000
        silence = array.array("h", [0] * (rate // 4))
        self.assertEqual(estimate_yin_pitch(silence, rate)[0], None)
        series = estimate_frame_series(silence, rate, default_estimators())
        judged = judge_frames(series["autocorrelation"], series["yin"])
        self.assertTrue(judged)
        self.assertEqual({item["relation"] for item in judged}, {"unvoiced"})

    # {
    #   責務: [test_octave_up_and_down_are_detected: 2倍と1/2倍の誤りをオクターブ誤りとして検出することを確認する]
    #   処理: [1: 基準の2倍と1/2倍の推定値を分類する 2: 誤差の小さい同一値が agree になることを確認する]
    # }
    def test_octave_up_and_down_are_detected(self) -> None:
        self.assertEqual(classify_octave_relation(220.0, 440.0), "octave_up")
        self.assertEqual(classify_octave_relation(440.0, 220.0), "octave_down")
        self.assertEqual(classify_octave_relation(220.0, 221.0), "agree")

    # {
    #   責務: [test_disagreement_is_not_averaged: 不一致のフレームで平均の偽音高を作らないことを確認する]
    #   処理: [1: 1.3倍(約4半音半)の比較系列を作る 2: 不一致となり採用F0が無いことを確認する]
    # }
    def test_disagreement_is_not_averaged(self) -> None:
        primary = {
            "status": "ok",
            "reason": None,
            "frames": [{"time_sec": 0.0, "hz": 220.0, "confidence": 1.0}],
        }
        secondary = {
            "status": "ok",
            "reason": None,
            "frames": [{"time_sec": 0.0, "hz": 286.0, "confidence": 1.0}],
        }
        judged = judge_frames(primary, secondary)
        self.assertEqual(judged[0]["relation"], "disagree")
        self.assertIsNone(judged[0]["adopted_hz"])

    # {
    #   責務: [test_voicing_mismatch_is_reported: 片方だけ有声のフレームを有声不一致として記録することを確認する]
    #   処理: [1: 主系列だけ有声の入力を作る 2: voicing_mismatch と採用なしを確認する]
    # }
    def test_voicing_mismatch_is_reported(self) -> None:
        self.assertEqual(classify_octave_relation(220.0, None), "voicing_mismatch")
        self.assertEqual(classify_octave_relation(None, None), "unvoiced")

    # {
    #   責務: [test_missing_estimator_is_recorded: モデル未導入の推定器を利用不可として残し、他の推定器は動かすことを確認する]
    #   処理: [1: 例外を出す推定器と自己相関を並べる 2: unavailable と unavailable の照合結果を確認する]
    # }
    def test_missing_estimator_is_recorded(self) -> None:
        def missing_model(frame, rate):
            raise ImportError("model not installed")

        rate = 16000
        samples = make_tone(220.0, rate, 0.2)
        series = estimate_frame_series(
            samples, rate, {"autocorrelation": _estimate_pitch, "rmvpe": missing_model}
        )
        self.assertEqual(series["autocorrelation"]["status"], "ok")
        self.assertEqual(series["rmvpe"]["status"], "unavailable")
        judged = judge_frames(series["autocorrelation"], series["rmvpe"])
        self.assertEqual({item["relation"] for item in judged}, {"unavailable"})
        summary = summarize_relations(judged)
        self.assertEqual(summary["adoption_rate"], 0.0)

    # {
    #   責務: [test_octave_error_from_second_estimator_is_flagged: 第2推定器が2倍を返すとき、オクターブ誤りとして検出することを確認する]
    #   処理: [1: YINの結果を2倍にする推定器を作る 2: judge_frames が octave_up と判定することを確認する]
    # }
    def test_octave_error_from_second_estimator_is_flagged(self) -> None:
        def doubled(frame, rate):
            pitch, confidence = estimate_yin_pitch(frame, rate)
            return (None if pitch is None else pitch * 2.0), confidence

        rate = 44100
        samples = make_tone(220.0, rate, 0.3)
        series = estimate_frame_series(
            samples, rate, {"autocorrelation": _estimate_pitch, "doubled": doubled}
        )
        judged = judge_frames(series["autocorrelation"], series["doubled"])
        summary = summarize_relations(judged)
        self.assertIn("octave_up", summary["counts"])
        self.assertEqual(summary["adoption_rate"], 0.0)

    # {
    #   責務: [test_sample_rate_change_keeps_frame_times: サンプルレートが変わっても時刻の格子が元音声の秒数に一致することを確認する]
    #   処理: [1: 同じ長さの音声を2つのサンプルレートで系列化する 2: 最終フレームの時刻がほぼ一致することを確認する]
    # }
    def test_sample_rate_change_keeps_frame_times(self) -> None:
        last_times = []
        for rate in (16000, 48000):
            series = estimate_frame_series(make_tone(220.0, rate, 0.5), rate, default_estimators())
            last_times.append(series["yin"]["frames"][-1]["time_sec"])
        self.assertLess(abs(last_times[0] - last_times[1]), 0.02)


# {
#   責務: [ReferenceScoreTests: 基準F0との照合指標（RPA・オクターブ誤り・有声一致）を確認する]
#   処理: [1: 完全一致、オクターブ誤り、無声の誤有声を作って指標を確認する]
# }
class ReferenceScoreTests(unittest.TestCase):
    # {
    #   責務: [test_score_counts_rpa_octave_and_voicing: 基準に対する指標の値を確認する]
    #   処理: [1: 正解・2倍・無声・誤有声のフレームを並べる 2: RPA・オクターブ誤り・誤有声率を確認する]
    # }
    def test_score_counts_rpa_octave_and_voicing(self) -> None:
        reference = [
            {"time_sec": 0.0, "hz": 220.0},
            {"time_sec": 0.01, "hz": 220.0},
            {"time_sec": 0.02, "hz": 220.0},
            {"time_sec": 0.03, "hz": None},
        ]
        estimate = [
            {"time_sec": 0.0, "hz": 220.0},
            {"time_sec": 0.01, "hz": 440.0},
            {"time_sec": 0.02, "hz": None},
            {"time_sec": 0.03, "hz": 300.0},
        ]
        score = score_against_reference(reference, estimate)
        self.assertAlmostEqual(score["rpa"], 1 / 3)
        self.assertAlmostEqual(score["octave_error_rate"], 1 / 3)
        self.assertAlmostEqual(score["voicing_recall"], 2 / 3)
        self.assertAlmostEqual(score["voicing_false_rate"], 1.0)
        self.assertAlmostEqual(score["voicing_agreement"], 1 / 2)

    # {
    #   責務: [test_noisy_tone_within_tolerance: 雑音付きの純音でも自己相関とYINが基音を外さないことを確認する]
    #   処理: [1: 440Hzに弱い雑音を重ねる 2: 両推定器の推定値を50セント以内で確認する]
    # }
    def test_noisy_tone_within_tolerance(self) -> None:
        rate = 44100
        samples = make_tone(440.0, rate, 0.3, amplitude=8000.0, noise=300.0)
        for name, estimator in default_estimators().items():
            with self.subTest(estimator=name):
                pitch, _ = estimator(samples[: int(rate * 0.04)], rate)
                self.assertIsNotNone(pitch)
                self.assertLessEqual(abs(1200.0 * math.log2(pitch / 440.0)), 50.0)


if __name__ == "__main__":
    unittest.main()

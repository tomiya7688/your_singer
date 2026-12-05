from __future__ import annotations

import array
import math
import random
import unittest

from your_singer_ml import content_classification
from your_singer_ml.audio_features import _estimate_pitch, _extract_frame_features
from your_singer_ml.pitch_period import select_period


# {
#   責務: [PitchAutocorrelationTests: FFT化後も有限区間の正規化相関を維持することを確認する]
#   処理: [1: スカラー参照実装と比較する 2: 無音・短い入力を確認する]
# }
class PitchAutocorrelationTests(unittest.TestCase):
    # {
    #   責務: [reference_pitch: 相関の定義を独立したスカラー計算で表し、共通の周期選択を適用する]
    #   引数: [frame: PCMフレーム, sample_rate: サンプルレート]
    #   戻り値: [pitch: 選んだ周期の周波数, confidence: 全体最大の正規化相関]
    # }
    @staticmethod
    def reference_pitch(frame: array.array, sample_rate: int) -> tuple[float | None, float]:
        mean = sum(frame) / len(frame)
        centered = [sample - mean for sample in frame]
        min_lag = max(1, int(sample_rate / 1200))
        max_lag = min(len(frame) - 2, int(sample_rate / 60))
        first_lag = max(1, min_lag - 1)
        correlations = []
        for lag in range(first_lag, min(len(frame) - 2, max_lag + 1) + 1):
            left, right = centered[:-lag], centered[lag:]
            denominator = math.sqrt(
                sum(sample * sample for sample in left) * sum(sample * sample for sample in right)
            )
            correlations.append(
                sum(a * b for a, b in zip(left, right)) / denominator if denominator > 1e-9 else 0.0
            )
        lag, best = select_period(correlations, first_lag, min_lag, max_lag)
        return (sample_rate / lag if best >= 0.45 else None, max(0.0, min(1.0, best)))

    # {
    #   責務: [test_fft_matches_scalar_normalized_autocorrelation: 遅延ごとの正規化が元の定義と一致することを確認する]
    # }
    def test_fft_matches_scalar_normalized_autocorrelation(self):
        generator = random.Random(7)
        for sample_rate in (8000, 12000, 48000):
            frame = array.array(
                "h",
                (
                    int(
                        2200 * math.sin(2 * math.pi * 233 * index / sample_rate)
                        + 700 * math.sin(2 * math.pi * 518 * index / sample_rate)
                        + generator.uniform(-500, 500)
                    )
                    for index in range(int(sample_rate * 0.04))
                ),
            )
            with self.subTest(sample_rate=sample_rate):
                reference_pitch, reference_confidence = self.reference_pitch(frame, sample_rate)
                pitch, confidence = _estimate_pitch(frame, sample_rate)
                self.assertEqual(reference_pitch, pitch)
                self.assertAlmostEqual(reference_confidence, confidence, places=10)

    # {
    #   責務: [test_silence_short_and_invalid_rate_have_no_pitch: 検出できない入力へF0を割り当てない]
    # }
    def test_silence_short_and_invalid_rate_have_no_pitch(self):
        for frame, rate in (
            (array.array("h", [0] * 320), 8000),
            (array.array("h", [1000]), 48000),
            (array.array("h", [1000] * 320), 0),
            (array.array("h", [1000] * 320), 8000),
        ):
            with self.subTest(length=len(frame), rate=rate):
                self.assertEqual((None, 0.0), _estimate_pitch(frame, rate))


# {
#   "責務": "tone: 指定周波数の40msの正弦波を作る",
#   "処理": ["位相をずらした正弦波を PCM16 にする"],
#   "引数": ["sample_rate: サンプルレート", "hz: 周波数", "seconds: 長さ"],
#   "戻り値": ["frame: PCMフレーム"]
# }
def tone(sample_rate: int, hz: float, seconds: float = 0.040) -> array.array:
    count = int(sample_rate * seconds)
    return array.array(
        "h", (int(12000 * math.sin(2 * math.pi * hz * i / sample_rate + 0.7)) for i in range(count))
    )


# {
#   "責務": "PitchPeriodTests: 周期の整数倍を基本周期として選ばないことを確認する",
#   "フィールド": []
# }
class PitchPeriodTests(unittest.TestCase):
    def test_clean_tones_are_not_reported_at_a_multiple_of_their_period(self):
        for rate in (8000, 16000, 44100, 48000):
            for hz in (110, 220, 440, 880):
                frame = tone(rate, hz)
                with self.subTest(rate=rate, hz=hz):
                    self.assertAlmostEqual(
                        0, 1200 * math.log2(_estimate_pitch(frame, rate)[0] / hz), delta=50
                    )
                    classified = content_classification._estimate_pitch(frame, rate)
                    self.assertAlmostEqual(0, 1200 * math.log2(classified / hz), delta=50)

    def test_stronger_longer_period_wins_over_a_weak_short_peak(self):
        # 遅延3の山は全体最大の0.9倍に届かないので、基本周期は遅延6になる。
        values = [0.0, 0.1, 0.0, 0.6, 0.0, 0.2, 0.9, 0.2, 0.0]
        self.assertEqual((6, 0.9), select_period(values, 0, 1, 7))
        values[3] = 0.85
        self.assertEqual((3, 0.9), select_period(values, 0, 1, 7))

    def test_range_without_a_peak_keeps_the_global_maximum(self):
        self.assertEqual((1, 0.9), select_period([0.95, 0.9, 0.5, 0.2, 0.1], 0, 1, 3))

    def test_noise_stays_unvoiced(self):
        generator = random.Random(7)
        samples = array.array("h", (generator.randint(-12000, 12000) for _ in range(48000)))
        _, _, voicing = _extract_frame_features(samples, 48000)
        self.assertEqual(0, sum(item["value"] for item in voicing))


if __name__ == "__main__":
    unittest.main()

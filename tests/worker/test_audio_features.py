from __future__ import annotations

import array
import math
import random
import unittest

from your_singer_ml.audio_features import (
    _estimate_pitch,
    _estimate_pitch_yin,
    _extract_frame_features,
    _octave_ambiguous,
)

# 合成信号の試験で使う標本化周波数と音高(歌声の音域 82〜1000 Hz を覆う)。
TEST_RATES = (16000, 44100, 48000)
TEST_FREQUENCIES = (82.4, 110.0, 146.8, 220.0, 330.0, 440.0, 587.3, 880.0, 1000.0)
# 音高の許容差(セント)。半音の半分を超える誤りを誤推定とする。
PITCH_TOLERANCE_CENTS = 50.0


# {
#   責務: [synth_tone: 基音と倍音から PCM16 の合成音を作る(雑音は一様乱数で加える)]
#   処理: [1: 各倍音を 1/k の振幅で重ねる 2: 一様乱数の雑音を加える 3: PCM16 の範囲へ丸める]
#   引数: [
#     frequency: 基音のHz, rate: 標本化周波数, length: 標本数,
#     partials: 倍音の番号の並び(1は基音), noise: 雑音の振幅, seed: 乱数の種
#   ]
#   戻り値: [samples: PCM16モノラルの配列]
# }
def synth_tone(frequency, rate, length, partials=(1,), noise=0.0, seed=1):
    generator = random.Random(seed)
    values = []
    for index in range(length):
        value = sum(
            6000.0 / harmonic * math.sin(2 * math.pi * frequency * harmonic * index / rate)
            for harmonic in partials
        )
        value += generator.uniform(-noise, noise) if noise else 0.0
        values.append(int(max(-32768, min(32767, value))))
    return array.array("h", values)


# {
#   責務: [cents_between: 2つの周波数の差をセントで求める]
#   引数: [estimate: 推定F0, truth: 正解F0]
#   戻り値: [cents: 差の絶対値(セント)]
# }
def cents_between(estimate, truth):
    return abs(1200.0 * math.log2(estimate / truth))


# {
#   責務: [PrimaryPitchAccuracyTests: 主経路 _estimate_pitch が合成信号で正しい基音を返すことを確認する]
#   処理: [
#     1: 純音を各標本化周波数で確認する(オクターブ誤りを含む)
#     2: 倍音を含む音を確認する
#     3: 雑音付きの音を確認する
#     4: 無声の雑音を有声にしないことを確認する
#     5: フレーム単位の有声判定と音高を確認する
#   ]
# }
class PrimaryPitchAccuracyTests(unittest.TestCase):
    # {
    #   責務: [assert_pitch_within: 推定F0が正解の許容差内であることを確認する]
    #   引数: [rate: 標本化周波数, frequency: 正解F0, partials: 倍音, noise: 雑音の振幅]
    # }
    def assert_pitch_within(self, rate, frequency, partials=(1,), noise=0.0):
        frame = synth_tone(frequency, rate, int(rate * 0.04), partials, noise)
        pitch, confidence = _estimate_pitch(frame, rate)
        with self.subTest(rate=rate, frequency=frequency, partials=partials, noise=noise):
            self.assertIsNotNone(pitch, "有声の音を無声と判定しました。")
            self.assertLessEqual(cents_between(pitch, frequency), PITCH_TOLERANCE_CENTS)
            self.assertGreaterEqual(confidence, 0.55)

    # {
    #   責務: [test_pure_tones_are_not_sub_or_super_harmonic: 純音が整数倍の周期へ誤らない]
    # }
    def test_pure_tones_are_not_sub_or_super_harmonic(self):
        for rate in TEST_RATES:
            for frequency in TEST_FREQUENCIES:
                self.assert_pitch_within(rate, frequency)

    # {
    #   責務: [test_harmonic_tones_keep_fundamental: 複数の倍音を持つ音でも基音を返す]
    # }
    def test_harmonic_tones_keep_fundamental(self):
        for rate in TEST_RATES:
            for frequency in TEST_FREQUENCIES:
                self.assert_pitch_within(rate, frequency, partials=(1, 2, 3, 4))

    # {
    #   責務: [test_noisy_tones_keep_fundamental: 雑音を加えた音でも基音を返す]
    # }
    def test_noisy_tones_keep_fundamental(self):
        for rate in TEST_RATES:
            for frequency in TEST_FREQUENCIES:
                self.assert_pitch_within(rate, frequency, noise=1500.0)

    # {
    #   責務: [test_unvoiced_noise_has_no_pitch: 無声の雑音へF0を割り当てない]
    # }
    def test_unvoiced_noise_has_no_pitch(self):
        for rate in TEST_RATES:
            for seed in range(5):
                generator = random.Random(seed)
                frame = array.array(
                    "h", (generator.randint(-6000, 6000) for _ in range(int(rate * 0.04)))
                )
                with self.subTest(rate=rate, seed=seed):
                    pitch, confidence = _estimate_pitch(frame, rate)
                    self.assertIsNone(pitch)
                    self.assertLess(confidence, 0.45)

    # {
    #   責務: [test_frame_features_voice_tone_and_reject_noise: 1秒の音で有声フレームと音高を確認し、雑音の区間は無声にする]
    # }
    def test_frame_features_voice_tone_and_reject_noise(self):
        rate = 16000
        tone = synth_tone(440.0, rate, rate)
        f0_values, _, voicing = _extract_frame_features(tone, rate)
        voiced = [f0["value"] for f0, vox in zip(f0_values, voicing) if vox["value"] == 1.0]
        self.assertGreaterEqual(len(voiced), 0.95 * len(f0_values))
        for hz in voiced:
            self.assertLessEqual(cents_between(hz, 440.0), PITCH_TOLERANCE_CENTS)

        generator = random.Random(3)
        noise = array.array("h", (generator.randint(-6000, 6000) for _ in range(rate)))
        _, _, noise_voicing = _extract_frame_features(noise, rate)
        self.assertEqual(0, sum(1 for vox in noise_voicing if vox["value"] == 1.0))


# {
#   責務: [PitchAutocorrelationTests: FFT化後も有限区間の正規化相関を維持することを確認する]
#   処理: [1: スカラー参照実装と比較する 2: 無音・短い入力を確認する]
# }
class PitchAutocorrelationTests(unittest.TestCase):
    # {
    #   責務: [reference_pitch: 遅延ごとの正規化相関を独立したスカラー計算で求め、主経路と同じ規則で周期を選ぶ]
    #   処理: [
    #     1: 各遅延の正規化相関を求める
    #     2: 全体最大の90%以上で最も短い局所的な山を選ぶ(探索範囲の下端は山としない)
    #     3: 両隣の放物線補間で遅延の小数部を求める
    #   ]
    #   引数: [frame: PCMフレーム, sample_rate: サンプルレート]
    #   戻り値: [pitch: 選んだ周波数, confidence: 選んだ山の正規化相関]
    # }
    @staticmethod
    def reference_pitch(frame: array.array, sample_rate: int) -> tuple[float | None, float]:
        mean = sum(frame) / len(frame)
        centered = [sample - mean for sample in frame]
        lags = list(
            range(max(1, int(sample_rate / 1200)), min(len(frame) - 2, int(sample_rate / 60)) + 1)
        )
        correlations = []
        for lag in lags:
            left, right = centered[:-lag], centered[lag:]
            denominator = math.sqrt(
                sum(sample * sample for sample in left) * sum(sample * sample for sample in right)
            )
            correlations.append(
                sum(a * b for a, b in zip(left, right)) / denominator if denominator > 1e-9 else 0.0
            )
        threshold = 0.9 * max(correlations)
        index = next(
            (
                k
                for k, value in enumerate(correlations)
                if value >= threshold
                and 0 < k < len(correlations) - 1
                and value
                >= max(
                    correlations[
                        max(0, k - max(1, round(lags[k] * 0.125))) : k
                        + max(1, round(lags[k] * 0.125))
                        + 1
                    ]
                )
            ),
            correlations.index(max(correlations)),
        )
        best_correlation = correlations[index]
        if best_correlation < 0.45:
            return None, max(0.0, min(1.0, best_correlation))
        offset = 0.0
        if 0 < index < len(correlations) - 1:
            left_value, right_value = correlations[index - 1], correlations[index + 1]
            curvature = left_value - 2.0 * best_correlation + right_value
            if abs(curvature) >= 1e-12:
                offset = max(-0.5, min(0.5, 0.5 * (left_value - right_value) / curvature))
        return sample_rate / (lags[index] + offset), max(0.0, min(1.0, best_correlation))

    # {
    #   責務: [test_fft_matches_scalar_normalized_autocorrelation: 遅延ごとの正規化が元の定義と一致することを確認する]
    #   処理: [
    #     1: 同じ周期の規則で、FFT版と独立したスカラー版の結果を比べる
    #     2: 周波数は補間の丸め誤差を許容して比べ、相関値は10桁まで比べる
    #   ]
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
                if reference_pitch is None:
                    self.assertIsNone(pitch)
                else:
                    # 補間の丸め誤差(浮動小数の計算順)だけを許容する。
                    self.assertAlmostEqual(reference_pitch, pitch, places=6)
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
#   責務: [OctaveErrorTests: 第2推定器(YIN)との比較で1オクターブ誤りを検出することを確認する]
#   処理: [1: 単音で2つの推定器が一致し誤検出しないことを確認する 2: 1オクターブ差だけを検出する]
# }
class OctaveErrorTests(unittest.TestCase):
    # {
    #   責務: [test_clean_tone_has_no_octave_ambiguity: 単音では2推定器が一致し有声判定を落とさない]
    # }
    def test_clean_tone_has_no_octave_ambiguity(self):
        rate = 16000
        frame = array.array(
            "h",
            (int(6000 * math.sin(2 * math.pi * 220 * i / rate)) for i in range(int(rate * 0.04))),
        )
        pitch, _ = _estimate_pitch(frame, rate)
        yin = _estimate_pitch_yin(frame, rate)
        self.assertIsNotNone(pitch)
        self.assertIsNotNone(yin)
        self.assertAlmostEqual(220.0, yin, delta=4.0)
        self.assertFalse(_octave_ambiguous(pitch, yin))

    # {
    #   責務: [test_only_exact_octave_ratios_are_ambiguous: 2倍・1/2倍だけを1オクターブ誤りとし、他の比は通す]
    # }
    def test_only_exact_octave_ratios_are_ambiguous(self):
        self.assertTrue(_octave_ambiguous(220.0, 440.0))
        self.assertTrue(_octave_ambiguous(440.0, 221.0))
        self.assertFalse(_octave_ambiguous(220.0, 330.0))  # 3:2(完全5度)は誤りではない
        self.assertFalse(_octave_ambiguous(220.0, None))
        self.assertFalse(_octave_ambiguous(None, 220.0))


if __name__ == "__main__":
    unittest.main()

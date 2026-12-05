from __future__ import annotations

import array
import random
import unittest

from your_singer_ml.content_classification import _estimate_pitch

# 合成信号の試験。音高の共通定義は test_audio_features と揃える(歌声の音域 82〜1000 Hz)。
from test_audio_features import (
    TEST_FREQUENCIES,
    TEST_RATES,
    PITCH_TOLERANCE_CENTS,
    cents_between,
    synth_tone,
)


# {
#   "責務": "ContentPitchAccuracyTests: 歌唱・会話の分類で使う_estimate_pitchが合成信号で正しい基音を返すことを確認する",
#   "処理": [
#     "1: 純音を各標本化周波数と音高で確認する(整数倍の周期へ誤らないこと)",
#     "2: 倍音を含む音を確認する",
#     "3: 雑音を加えた音を確認する",
#     "4: 無声の雑音へ音高を割り当てないことを確認する"
#   ]
# }
class ContentPitchAccuracyTests(unittest.TestCase):
    # {
    #   "責務": "assert_pitch_within: 推定F0が正解の許容差内であり、有声と判定されることを確認する",
    #   "引数": {
    #     "rate": "標本化周波数",
    #     "frequency": "正解F0",
    #     "partials": "倍音の番号",
    #     "noise": "雑音の振幅"
    #   }
    # }
    def assert_pitch_within(self, rate, frequency, partials=(1,), noise=0.0):
        frame = synth_tone(frequency, rate, int(rate * 0.04), partials, noise)
        pitch = _estimate_pitch(frame, rate)
        with self.subTest(rate=rate, frequency=frequency, partials=partials, noise=noise):
            self.assertIsNotNone(pitch, "有声の音を無声と判定しました。")
            self.assertLessEqual(cents_between(pitch, frequency), PITCH_TOLERANCE_CENTS)

    # {
    #   "責務": "test_pure_tones_are_not_sub_or_super_harmonic: 純音が整数倍の周期へ誤らない",
    #   "処理": ["1: 標本化周波数と音高の全組み合わせで純音を確認する"]
    # }
    def test_pure_tones_are_not_sub_or_super_harmonic(self):
        for rate in TEST_RATES:
            for frequency in TEST_FREQUENCIES:
                self.assert_pitch_within(rate, frequency)

    # {
    #   "責務": "test_harmonic_tones_keep_fundamental: 倍音を含む音でも基音を返す",
    #   "処理": ["1: 第1〜第4倍音を含む音を全組み合わせで確認する"]
    # }
    def test_harmonic_tones_keep_fundamental(self):
        for rate in TEST_RATES:
            for frequency in TEST_FREQUENCIES:
                self.assert_pitch_within(rate, frequency, partials=(1, 2, 3, 4))

    # {
    #   "責務": "test_noisy_tones_keep_fundamental: 雑音を加えた音でも基音を返す",
    #   "処理": ["1: 振幅1500の一様雑音を加えた純音を全組み合わせで確認する"]
    # }
    def test_noisy_tones_keep_fundamental(self):
        for rate in TEST_RATES:
            for frequency in TEST_FREQUENCIES:
                self.assert_pitch_within(rate, frequency, noise=1500.0)

    # {
    #   "責務": "test_unvoiced_noise_has_no_pitch: 無声の雑音へF0を割り当てない",
    #   "処理": ["1: 乱数の雑音フレームを複数の種で確認し、音高がNoneであることを確かめる"]
    # }
    def test_unvoiced_noise_has_no_pitch(self):
        for rate in TEST_RATES:
            for seed in range(5):
                generator = random.Random(seed)
                frame = array.array(
                    "h", (generator.randint(-6000, 6000) for _ in range(int(rate * 0.04)))
                )
                with self.subTest(rate=rate, seed=seed):
                    self.assertIsNone(_estimate_pitch(frame, rate))


if __name__ == "__main__":
    unittest.main()

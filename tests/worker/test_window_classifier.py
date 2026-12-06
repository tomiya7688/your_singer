from __future__ import annotations

import math
import random
import unittest
from array import array

from your_singer_ml import window_classifier

SAMPLE_RATE = 16000
VALID_LABELS = {"singing", "speech", "ambiguous", "silence"}


# {
#   "責務": "sine_pcm: 指定周波数の正弦波をPCM16で作る(合成信号のみ)",
#   "処理": ["サンプルごとに正弦波の値を計算し、int16の配列にする"],
#   "引数": ["freq: 周波数(Hz)", "seconds: 長さ(秒)", "amp: 振幅"],
#   "戻り値": ["pcm: PCM16モノラルのサンプル列"],
#   "エラー": ["なし"]
# }
def sine_pcm(freq: float, seconds: float, amp: int = 6000) -> array:
    count = int(seconds * SAMPLE_RATE)
    return array(
        "h",
        (round(amp * math.sin(2 * math.pi * freq * i / SAMPLE_RATE)) for i in range(count)),
    )


# {
#   "責務": "speech_like_pcm: ノイズ区間と高さの違う短い正弦区間を交互に並べ、音声に近い変化を作る",
#   "処理": [
#     "80msの白色ノイズと120msの正弦区間を交互に並べる",
#     "正弦区間ごとに乱数で高さを選ぶ"
#   ],
#   "引数": ["seconds: 長さ(秒)", "seed: 乱数の種"],
#   "戻り値": ["pcm: PCM16モノラルのサンプル列"],
#   "エラー": ["なし"]
# }
def speech_like_pcm(seconds: float, seed: int = 1) -> array:
    rng = random.Random(seed)
    count = int(seconds * SAMPLE_RATE)
    out = array("h")
    while len(out) < count:
        noise_len = int(0.08 * SAMPLE_RATE)
        out.extend(array("h", (rng.randint(-5000, 5000) for _ in range(noise_len))))
        out.extend(sine_pcm(rng.choice([150, 190, 240, 310, 380]), 0.12, amp=5000))
    return out[:count]


# {
#   "責務": "WindowClassifierTests: 窓分類の判定、窓の時刻、無音、短い入力、入力検証を確認する",
#   "処理": [
#     "合成信号で歌唱・音声・無音・短い入力の判定を確認する",
#     "不正なサンプルレートでValueErrorになることを確認する"
#   ]
# }
class WindowClassifierTests(unittest.TestCase):
    # {
    #   "責務": "test_stable_tone_is_singing: 安定した持続音が歌唱と判定されることを確認する",
    #   "処理": ["3秒の220Hz正弦波を分類する", "全窓がsingingで信頼度が上限以下であることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_stable_tone_is_singing(self) -> None:
        windows = window_classifier.classify_windows(sine_pcm(220.0, 3.0), SAMPLE_RATE)

        self.assertTrue(windows)
        for window in windows:
            self.assertEqual(window["label"], "singing", window["reasons"])
            self.assertLessEqual(window["confidence"], 0.85)
            self.assertTrue(window["reasons"])

    # {
    #   "責務": "test_varied_pitch_bursts_are_not_singing: 高さが揺れるノイズ混じりの信号が歌唱にならないことを確認する",
    #   "処理": ["音声に近い合成信号を分類する", "歌唱と判定した窓が無いことを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_varied_pitch_bursts_are_not_singing(self) -> None:
        windows = window_classifier.classify_windows(speech_like_pcm(3.0), SAMPLE_RATE)

        self.assertTrue(windows)
        labels = {window["label"] for window in windows}
        self.assertNotIn("singing", labels)
        self.assertTrue(labels <= {"speech", "ambiguous"}, labels)

    # {
    #   "責務": "test_pure_silence_is_silence: 無音が歌唱にも音声にも数えられないことを確認する",
    #   "処理": ["3秒の0のサンプルを分類する", "全窓がsilenceで理由を持ち、割合の集計で曖昧が0であることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_pure_silence_is_silence(self) -> None:
        windows = window_classifier.classify_windows(
            array("h", [0] * (3 * SAMPLE_RATE)), SAMPLE_RATE
        )

        for window in windows:
            self.assertEqual(window["label"], "silence")
            self.assertTrue(any("無音閾値" in reason for reason in window["reasons"]))

        merged = window_classifier.merge_windows(windows)
        self.assertEqual(merged["ambiguous_fraction"], 0.0)
        self.assertEqual([segment["label"] for segment in merged["segments"]], ["silence"])

    # {
    #   "責務": "test_short_clip_is_ambiguous_with_reason: 1秒未満の入力が曖昧と理由付きで返ることを確認する",
    #   "処理": ["0.5秒の正弦波と空の入力を分類する", "曖昧になり理由に短さが含まれることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_short_clip_is_ambiguous_with_reason(self) -> None:
        for pcm in (sine_pcm(220.0, 0.5), array("h")):
            windows = window_classifier.classify_windows(pcm, SAMPLE_RATE)

            self.assertEqual(len(windows), 1)
            self.assertEqual(windows[0]["label"], "ambiguous")
            self.assertEqual(windows[0]["confidence"], 0.0)
            self.assertTrue(any("1.0秒未満" in reason for reason in windows[0]["reasons"]))

    # {
    #   "責務": "test_window_timing_uses_half_second_hop: 窓が1.0秒で0.5秒ずつ進み、末尾で止まることを確認する",
    #   "処理": ["3秒の信号を分類する", "開始・終了時刻の列を確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_window_timing_uses_half_second_hop(self) -> None:
        windows = window_classifier.classify_windows(sine_pcm(220.0, 3.0), SAMPLE_RATE)

        self.assertEqual([window["start_sec"] for window in windows], [0.0, 0.5, 1.0, 1.5, 2.0])
        self.assertEqual([window["end_sec"] for window in windows], [1.0, 1.5, 2.0, 2.5, 3.0])

    # {
    #   "責務": "test_conflicting_features_are_ambiguous: 安定ピッチでも音声的な変化が出ている場合は断定しないことを確認する",
    #   "処理": ["安定ピッチかつスペクトル変化・ZCR分散が大きい特徴を判定規則に渡す", "曖昧になることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_conflicting_features_are_ambiguous(self) -> None:
        features = {
            "rms": 3000.0,
            "voiced_ratio": 1.0,
            "pitch_stability": 1.0,
            "tonal_ratio": 0.9,
            "flux_mean": 0.5,
            "zcr_variance": 0.05,
            "voiced_count": 40,
        }

        label, confidence, reasons = window_classifier._decide(features)

        self.assertEqual(label, "ambiguous")
        self.assertLessEqual(confidence, 0.85)
        self.assertTrue(any("矛盾" in reason for reason in reasons))

    # {
    #   "責務": "test_merge_groups_consecutive_labels: 同じlabelの連続を区間にまとめ、曖昧の割合を求めることを確認する",
    #   "処理": ["labelの並びを持つ窓の辞書を作る", "区間数・時刻・割合・窓数を確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_merge_groups_consecutive_labels(self) -> None:
        labels = ["singing", "singing", "speech", "ambiguous", "ambiguous", "ambiguous"]
        windows = [
            {
                "start_sec": 0.5 * index,
                "end_sec": 0.5 * index + 1.0,
                "label": label,
                "confidence": 0.8,
                "reasons": ["テスト"],
            }
            for index, label in enumerate(labels)
        ]

        merged = window_classifier.merge_windows(windows)

        self.assertEqual(
            [(s["label"], s["window_count"]) for s in merged["segments"]],
            [("singing", 2), ("speech", 1), ("ambiguous", 3)],
        )
        self.assertEqual(merged["segments"][0]["start_sec"], 0.0)
        self.assertEqual(merged["segments"][0]["end_sec"], 1.5)
        self.assertEqual(merged["segments"][2]["end_sec"], 3.5)
        self.assertEqual(merged["ambiguous_fraction"], 0.5)
        self.assertEqual(merged["window_count"], 6)

    # {
    #   "責務": "test_merge_empty_input: 窓が無い場合に空の区間と割合0.0を返すことを確認する",
    #   "処理": ["空の一覧を集計する", "区間が空で割合が0.0であることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_merge_empty_input(self) -> None:
        merged = window_classifier.merge_windows([])

        self.assertEqual(merged["segments"], [])
        self.assertEqual(merged["ambiguous_fraction"], 0.0)

    # {
    #   "責務": "test_invalid_sample_rate_raises: 不正なサンプルレートでValueErrorになることを確認する",
    #   "処理": ["0、負数、8000未満、小数の値をそれぞれ渡す", "いずれもValueErrorになることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_invalid_sample_rate_raises(self) -> None:
        for sample_rate in (0, -16000, 4000, 16000.0):
            with self.subTest(sample_rate=sample_rate):
                with self.assertRaises(ValueError):
                    window_classifier.classify_windows(sine_pcm(220.0, 1.0), sample_rate)


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import array
import math
import random
import unittest

from your_singer_ml.candidate_routing import diagnose_audio, plan_candidates

RATE = 16000


# {
#   責務: [CandidateRoutingTests: 素材の種類による候補の分岐と、原音を必ず残すことを確認する。実素材ではなく合成音で検証する]
#   処理: [1: 会話寄り・音楽混入・無音・短い入力を分ける 2: 候補計画が原音を含むことを確認する]
# }
class CandidateRoutingTests(unittest.TestCase):
    # {
    #   責務: [speech_like: 無調な雑音と短い音の繰り返しで会話寄りの素材を作る]
    # }
    @staticmethod
    def speech_like(seconds: float = 3.0) -> array.array:
        generator = random.Random(11)
        values = []
        for index in range(int(RATE * seconds)):
            envelope = 0.5 + 0.5 * math.sin(2 * math.pi * 4 * index / RATE)
            values.append(int(3000 * envelope * generator.uniform(-1, 1)))
        return array.array("h", values)

    # {
    #   責務: [music_like: 倍音を含む持続的な音で伴奏付きの素材を作る]
    # }
    @staticmethod
    def music_like(seconds: float = 3.0) -> array.array:
        values = []
        for index in range(int(RATE * seconds)):
            t = index / RATE
            values.append(
                int(4000 * math.sin(2 * math.pi * 220 * t) + 1500 * math.sin(2 * math.pi * 440 * t))
            )
        return array.array("h", values)

    # {
    #   責務: [test_clear_speech_keeps_raw_and_light_cleaning_without_separation: 会話寄りは分離を掛けず原音と軽整音を残す]
    # }
    def test_clear_speech_keeps_raw_and_light_cleaning_without_separation(self):
        diagnosis = diagnose_audio(self.speech_like(), RATE)
        self.assertEqual("speech_like", diagnosis["kind"])
        plan = plan_candidates(diagnosis)
        self.assertEqual(["raw", "light_cleaned"], plan["candidates"])
        self.assertNotIn("separated", plan["candidates"])
        self.assertTrue(plan["original_kept"])

    # {
    #   責務: [test_music_mixture_adds_a_separated_candidate: 持続的な調性がある素材では原音と分離候補を両方残す]
    # }
    def test_music_mixture_adds_a_separated_candidate(self):
        diagnosis = diagnose_audio(self.music_like(), RATE)
        self.assertEqual("music_present", diagnosis["kind"])
        plan = plan_candidates(diagnosis)
        self.assertEqual(["raw", "separated"], plan["candidates"])

    # {
    #   責務: [test_zero_and_short_inputs_keep_only_the_original: 無音では分離を試さず原音だけ残す。短い入力は判定できないため安全側で分離を通す]
    # }
    def test_zero_and_short_inputs_keep_only_the_original(self):
        silent = diagnose_audio(array.array("h", [0] * RATE * 2), RATE)
        self.assertEqual("no_signal", silent["kind"])
        self.assertEqual(["raw"], plan_candidates(silent)["candidates"])

        # 短い入力は判定できないため、判定不能と同じく分離を通す(安全側)。
        short = diagnose_audio(array.array("h", [1000] * (RATE // 2)), RATE)
        self.assertEqual("too_short", short["kind"])
        self.assertEqual(["raw", "separated"], plan_candidates(short)["candidates"])

    # {
    #   責務: [test_invalid_rate_is_reported_not_guessed: サンプルレートが不正なら判定せず理由を返す]
    # }
    def test_invalid_rate_is_reported_not_guessed(self):
        diagnosis = diagnose_audio(array.array("h", [1000] * RATE), 0)
        self.assertEqual("too_short", diagnosis["kind"])
        self.assertTrue(diagnosis["reasons"])


if __name__ == "__main__":
    unittest.main()

from __future__ import annotations

import array
import math
import random
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

from your_singer_ml import preprocessing

RATE = 16000


# {
#   責務: [PreprocessingRoutingTests: 素材の判定に応じて分離を掛ける・掛けないを切り替えることを確認する。Demucs・ffmpegは呼び出しだけ検証する]
#   処理: [1: 会話寄りでは分離を呼ばない 2: 音楽混入と判定不能では分離を呼ぶ 3: 分離を省いた場合は分離パスを空にする]
# }
class PreprocessingRoutingTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.workspace = Path(self._tmp.name)

    def tearDown(self):
        self._tmp.cleanup()

    # {
    #   責務: [write_wav: PCM16モノラルのWAVを書く]
    #   引数: [name: ファイル名, samples: 音声, rate: サンプルレート]
    #   戻り値: [path: 書いたパス]
    # }
    def write_wav(self, name: str, samples: array.array, rate: int = RATE) -> Path:
        path = self.workspace / name
        with wave.open(str(path), "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(rate)
            wav.writeframes(samples.tobytes())
        return path

    # {
    #   責務: [speech: 無調な雑音で会話寄りの素材を作る]
    # }
    @staticmethod
    def speech(seconds: float = 3.0) -> array.array:
        generator = random.Random(11)
        return array.array(
            "h",
            [
                int(
                    3000
                    * (0.5 + 0.5 * math.sin(2 * math.pi * 4 * i / RATE))
                    * generator.uniform(-1, 1)
                )
                for i in range(int(RATE * seconds))
            ],
        )

    # {
    #   責務: [tones: 倍音を含む持続音で音楽混入の素材を作る]
    # }
    @staticmethod
    def tones(seconds: float = 3.0) -> array.array:
        return array.array(
            "h",
            [
                int(
                    4000 * math.sin(2 * math.pi * 220 * i / RATE)
                    + 1500 * math.sin(2 * math.pi * 440 * i / RATE)
                )
                for i in range(int(RATE * seconds))
            ],
        )

    # {
    #   責務: [run: 前処理を、重い外部処理をすべて差し替えて実行する。呼び出しの有無を返す]
    #   引数: [input_path: 原音]
    #   戻り値: [result: 前処理の結果, separate: 分離の呼び出し, clean: 整音の呼び出し]
    # }
    def execute(self, input_path: Path):
        with (
            mock.patch.object(preprocessing, "_separate_vocals") as separate,
            mock.patch.object(preprocessing, "_clean_audio") as clean,
            mock.patch.object(
                preprocessing.VoiceActivitySegmenter, "detect_and_export", return_value=[]
            ),
            mock.patch.object(
                preprocessing.AudioQualityAnalyzer, "analyze", return_value={"overall": 1.0}
            ),
        ):
            result = preprocessing.preprocess_audio(
                {
                    "source_id": "src_a",
                    "input_path": str(input_path),
                    "workspace_path": str(self.workspace),
                    "stage_version": "test",
                }
            )
        return result, separate, clean

    # {
    #   責務: [test_speech_skips_separation_and_cleans_the_original: 会話寄りは分離を呼ばず、原音に軽整音だけを掛ける]
    # }
    def test_speech_skips_separation_and_cleans_the_original(self):
        path = self.write_wav("speech.wav", self.speech())
        result, separate, clean = self.execute(path)
        separate.assert_not_called()
        clean.assert_called_once()
        self.assertEqual(path.resolve(), Path(clean.call_args.args[0]).resolve())
        self.assertIsNone(result["separated_audio_path"])
        self.assertEqual(["raw", "light_cleaned"], result["candidate_plan"]["candidates"])

    # {
    #   責務: [test_music_mixture_runs_separation: 音楽混入は分離を呼び、分離音を整音の入力にする]
    # }
    def test_music_mixture_runs_separation(self):
        path = self.write_wav("music.wav", self.tones())
        result, separate, clean = self.execute(path)
        separate.assert_called_once()
        self.assertEqual("music_present", result["diagnosis"]["kind"])
        self.assertIsNotNone(result["separated_audio_path"])

    # {
    #   責務: [test_undiagnosable_input_keeps_the_separation_path: 読めない入力は判定失敗として分離を通す(安全側)]
    # }
    def test_undiagnosable_input_keeps_the_separation_path(self):
        path = self.workspace / "broken.wav"
        path.write_bytes(b"not a wav")
        result, separate, _ = self.execute(path)
        separate.assert_called_once()
        self.assertEqual("unknown", result["diagnosis"]["kind"])

    # {
    #   責務: [test_silence_does_not_run_separation: 無音は分離を呼ばず原音だけを残す]
    # }
    def test_silence_does_not_run_separation(self):
        path = self.write_wav("silence.wav", array.array("h", [0] * RATE * 2))
        result, separate, _ = self.execute(path)
        separate.assert_not_called()
        self.assertEqual("no_signal", result["diagnosis"]["kind"])


if __name__ == "__main__":
    unittest.main()

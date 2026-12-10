import builtins
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from your_singer_ml import preprocessing


# 前処理のテストは分離モデルの取得（通信）をしない。
_NO_FETCH = patch("your_singer_ml.preprocessing.ensure_separation_weights", return_value={})


def setUpModule():
    _NO_FETCH.start()


def tearDownModule():
    _NO_FETCH.stop()


class VocalSeparationTests(unittest.TestCase):
    def test_missing_demucs_does_not_copy_mixed_audio_as_separated_vocals(self):
        source = Path("unused-mixed-audio.wav")
        output = Path("never-created-vocals.wav")
        original_import = builtins.__import__

        def import_without_demucs(name, *args, **kwargs):
            if name == "demucs":
                raise ImportError("demucs not installed")
            return original_import(name, *args, **kwargs)

        with patch("builtins.__import__", side_effect=import_without_demucs):
            with self.assertRaisesRegex(RuntimeError, "伴奏入り音声を分離済みとして扱わない"):
                preprocessing._separate_vocals(source, output)

        self.assertFalse(output.exists())


# {
#   "責務": "write_wav: 指定の標本を持つモノラルPCM16のWAVを作る",
#   "処理": ["1: 標本を書き込む"],
#   "引数": ["path: 保存先", "samples: 標本のbyte列"],
#   "戻り値": []
# }
def write_wav(path: Path, samples: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(48000)
        output.writeframes(samples)


# {
#   "責務": "PartialResultTests: 分離以降が失敗しても原音側の成果物と理由が残ることを確認する",
#   "フィールド": ["root: 一時の作業領域", "source: 入力音声"]
# }
class PartialResultTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "extracted" / "src_a.wav"
        write_wav(self.source, b"\x00\x10" * 480)

    # {
    #   "責務": "run_preprocess: 整音と分離を差し替えて前処理する",
    #   "処理": ["1: 整音は固定の音を書く", "2: 指定の分離を使う"],
    #   "引数": ["separate: 分離の代わり", "clean: 整音の代わり。省略時は固定の音を書く"],
    #   "戻り値": ["result: 前処理の結果"]
    # }
    def run_preprocess(self, separate, clean=None):
        def write_cleaned(_, output):
            write_wav(output, b"\x00\x08" * 480)

        payload = {
            "source_id": "src_a",
            "input_path": str(self.source),
            "workspace_path": str(self.root),
            "stage_version": "t",
        }

        def separate_with_info(source, output):
            # 分離器は実装上、分離の情報を辞書で返す。スタブも同じ形に合わせる。
            separate(source, output)
            return {
                "stage_version": "demucs-v4",
                "separation_model": {"model_id": "stub"},
                "fallback_reason": None,
            }

        with (
            patch.object(preprocessing, "_clean_audio", side_effect=clean or write_cleaned),
            patch.object(preprocessing, "_separate_vocals", side_effect=separate_with_info),
        ):
            return preprocessing.preprocess_audio(payload)

    def assert_not_projected(self, result):
        self.assertIsNone(result["separated_audio_path"])
        self.assertIsNone(result["cleaned_audio_path"])
        self.assertEqual([], result["segments"])

    def test_missing_model_keeps_raw_cleanup_and_reason(self):
        def fail(_, __):
            raise RuntimeError("モデルがありません")

        result = self.run_preprocess(fail)
        self.assert_not_projected(result)
        self.assertIn("モデルがありません", result["error_message"])
        self.assertEqual(["denoise_normalize_raw"], [x["stage"] for x in result["history"]])
        self.assertTrue((self.root / "cleaned_raw" / "src_a.wav").exists())
        self.assertFalse((self.root / "separated" / "src_a.wav").exists())

    def test_silent_separation_of_audible_input_is_not_used(self):
        result = self.run_preprocess(lambda _, output: write_wav(output, bytes(960)))
        self.assert_not_projected(result)
        self.assertIn("完全な無音", result["error_message"])
        self.assertIn("separation", [x["stage"] for x in result["history"]])

    def test_silent_input_is_not_judged_as_lost_voice(self):
        write_wav(self.source, bytes(960))
        with (
            patch.object(
                preprocessing.VoiceActivitySegmenter, "detect_and_export", return_value=[]
            ),
            patch.object(preprocessing.AudioQualityAnalyzer, "analyze", return_value={}),
        ):
            result = self.run_preprocess(lambda _, output: write_wav(output, bytes(960)))
        self.assertIsNone(result["error_message"])
        self.assertEqual("separated/src_a.wav", result["separated_audio_path"])

    def test_all_candidates_failing_keeps_every_reason(self):
        def fail_clean(_, __):
            raise ValueError("整音できません")

        def fail_separate(_, __):
            raise SystemExit(1)

        result = self.run_preprocess(fail_separate, fail_clean)
        self.assert_not_projected(result)
        self.assertEqual([], result["history"])
        self.assertIn("整音できません", result["error_message"])
        self.assertEqual("extracted/src_a.wav", result["raw_audio_path"])


if __name__ == "__main__":
    unittest.main()

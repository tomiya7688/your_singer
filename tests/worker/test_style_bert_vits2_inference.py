import math
import struct
import tempfile
import unittest
import wave
from pathlib import Path

from your_singer_ml import style_bert_vits2_inference as inference


# {
#   責務: [write_pcm: テスト用のモノラル16bit WAVを書く(実音声ではない合成波形)]
#   引数: [path: 出力先, samples: 16bitの標本列, rate: サンプリング周波数]
# }
def write_pcm(path: Path, samples, rate: int = 22050) -> None:
    with wave.open(str(path), "wb") as writer:
        writer.setnchannels(1)
        writer.setsampwidth(2)
        writer.setframerate(rate)
        writer.writeframes(struct.pack(f"<{len(samples)}h", *samples))


# {
#   責務: [InspectWavTests: 出力WAVの検査が破損・空・無音・長さ外れを不合格にすることを確認する]
#   処理: [1: 一時ディレクトリにWAVを作る 2: 検査結果の状態を確認する]
# }
class InspectWavTests(unittest.TestCase):
    # { 責務: [setUp: 一時ディレクトリを用意する] }
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)

    # { 責務: [tone: 指定秒数の正弦波の標本列を作る(テスト専用の合成信号)] }
    @staticmethod
    def tone(seconds: float, rate: int = 22050, amplitude: int = 8000):
        return [
            int(amplitude * math.sin(2 * math.pi * 220 * i / rate))
            for i in range(int(seconds * rate))
        ]

    # { 責務: [test_valid_tone_passes: 十分な長さと音量の信号は全項目合格にする] }
    def test_valid_tone_passes(self):
        path = self.root / "ok.wav"
        write_pcm(path, self.tone(1.0))
        result = inference.inspect_wav(path)
        self.assertTrue(result["passed"], result)
        self.assertTrue(all(result["checks"].values()))

    # { 責務: [test_broken_file_fails: WAVでない内容は復号不能として不合格にする] }
    def test_broken_file_fails(self):
        path = self.root / "broken.wav"
        path.write_bytes(b"not a riff file at all")
        result = inference.inspect_wav(path)
        self.assertFalse(result["passed"])
        self.assertFalse(result["checks"]["decodable"])

    # { 責務: [test_empty_wav_fails: 標本が0件のWAVは空として不合格にする] }
    def test_empty_wav_fails(self):
        path = self.root / "empty.wav"
        write_pcm(path, [])
        result = inference.inspect_wav(path)
        self.assertFalse(result["passed"])
        self.assertTrue(result["checks"]["decodable"])
        self.assertFalse(result["checks"]["nonempty"])

    # { 責務: [test_silent_wav_fails: 無音のWAVはほぼ無音として不合格にする] }
    def test_silent_wav_fails(self):
        path = self.root / "silent.wav"
        write_pcm(path, [0] * 22050)
        result = inference.inspect_wav(path)
        self.assertFalse(result["passed"])
        self.assertFalse(result["checks"]["not_silent"])

    # { 責務: [test_too_short_fails: 短すぎる出力は既定の短文例外の下限を満たさないため不合格にする] }
    def test_too_short_fails(self):
        path = self.root / "short.wav"
        write_pcm(path, self.tone(0.1))
        result = inference.inspect_wav(path)
        self.assertFalse(result["passed"])
        self.assertFalse(result["checks"]["duration"])


# {
#   責務: [RuntimeContractTests: 固定版runtimeと資源の欠落で実推論へ進まないことを確認する]
#   処理: [1: 一時的な空runtimeを作る 2: 欠落を例外として確認する]
# }
class RuntimeContractTests(unittest.TestCase):
    # { 責務: [test_missing_runtime_is_rejected: runtimeが無い場合は推論前に失敗する] }
    def test_missing_runtime_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(FileNotFoundError):
                inference.check_runtime(Path(directory), Path(directory), "talk")

    # { 責務: [test_wrong_version_is_rejected: 版が2.7.0以外なら拒否する] }
    def test_wrong_version_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "style_bert_vits2").mkdir()
            (root / "style_bert_vits2" / "constants.py").write_text('VERSION = "2.6.0"\n', encoding="utf-8")
            with self.assertRaises(RuntimeError):
                inference.check_runtime(root, root, "talk")

    # { 責務: [test_missing_model_is_rejected: 版は合う場合でもモデル・BERTが無ければ失敗する] }
    def test_missing_model_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "style_bert_vits2").mkdir()
            (root / "style_bert_vits2" / "constants.py").write_text('VERSION = "2.7.0"\n', encoding="utf-8")
            with self.assertRaises(FileNotFoundError):
                inference.check_runtime(root, root, "talk")


if __name__ == "__main__":
    unittest.main()

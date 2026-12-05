import random
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from your_singer_ml.vocal_separation import DemucsVocalSeparator


# {
#   "責務": "SeparationModelInfoTests: 分離モデルの版を同梱定義から読み、読めない場合は推測しないことを確認する",
#   "フィールド": []
# }
class SeparationModelInfoTests(unittest.TestCase):
    # {
    #   "責務": "info: 偽のDemucsパッケージを差し込んでモデル情報を取得する",
    #   "処理": ["1: 定義ファイルを作る", "2: moduleを差し替えて呼ぶ"],
    #   "引数": ["definition: モデル定義の内容", "files: 重み一覧の内容"],
    #   "戻り値": ["info: モデル情報"]
    # }
    def info(self, definition, files):
        with tempfile.TemporaryDirectory() as folder:
            remote = Path(folder) / "remote"
            remote.mkdir()
            (remote / "htdemucs.yaml").write_text(definition, encoding="utf-8")
            (remote / "files.txt").write_text(files, encoding="utf-8")
            fake = types.ModuleType("demucs")
            fake.__file__ = str(Path(folder) / "__init__.py")
            fake.__version__ = "4.0.1"
            with patch.dict(sys.modules, {"demucs": fake}):
                return DemucsVocalSeparator.model_info()

    def test_revision_names_the_package_and_weight_checksum(self):
        info = self.info("models: ['955717e8']", "root: a/\n955717e8-8726e21a.th\n")
        self.assertEqual(
            {"model_id": "htdemucs", "model_revision": "demucs-4.0.1:955717e8-8726e21a"}, info
        )

    def test_unknown_weights_leave_revision_empty(self):
        self.assertIsNone(self.info("models: ['955717e8']", "root: a/\n")["model_revision"])

    def test_missing_package_leaves_revision_empty(self):
        with patch.dict(sys.modules, {"demucs": None}):
            self.assertIsNone(DemucsVocalSeparator.model_info()["model_revision"])


# {
#   "責務": "SeparationSeedTests: 分離が同じ入力で同じ出力になり、呼び出し元の乱数を変えないことを確認する",
#   "フィールド": []
# }
class SeparationSeedTests(unittest.TestCase):
    # {
    #   "責務": "separate: 乱数を使う偽のDemucsで1回分離する",
    #   "処理": ["1: 乱数を書き出す偽moduleを作る", "2: 差し替えて分離する"],
    #   "引数": ["folder: 作業フォルダ", "name: 出力名"],
    #   "戻り値": ["output: 出力の内容"]
    # }
    def separate(self, folder, name):
        def main(arguments):
            target = Path(arguments[arguments.index("--out") + 1]) / "htdemucs" / "in"
            target.mkdir(parents=True)
            (target / "vocals.wav").write_text(str(random.random()), encoding="utf-8")

        demucs = types.ModuleType("demucs")
        demucs.audio = types.SimpleNamespace(ta=types.SimpleNamespace(save=None))
        demucs.separate = types.SimpleNamespace(main=main)
        output = Path(folder) / name
        with patch.dict(sys.modules, {"demucs": demucs}):
            DemucsVocalSeparator.separate_vocals(Path(folder) / "in.wav", output)
        return output.read_text(encoding="utf-8")

    def test_output_repeats_and_caller_random_state_is_kept(self):
        with tempfile.TemporaryDirectory() as folder:
            random.seed(12345)
            first = self.separate(folder, "a.wav")
            # 呼び出し元の状態を変えても出力が同じであることで、worker の種固定を確かめる。
            random.seed(999)
            self.assertEqual(first, self.separate(folder, "b.wav"))
        self.assertEqual(random.Random(999).random(), random.random())


if __name__ == "__main__":
    unittest.main()

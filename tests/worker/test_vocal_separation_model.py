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


if __name__ == "__main__":
    unittest.main()

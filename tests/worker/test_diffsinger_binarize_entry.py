import sys
import types
import unittest
from unittest.mock import patch

from your_singer_ml import diffsinger_binarize_entry as entry


# {
#   責務: [FakeBinarizationError: 公式の BinarizationError の代わりに使う例外]
# }
class FakeBinarizationError(Exception):
    pass


# {
#   責務: [FakeDictionary: 公式の音素辞書と同じく、index 1 から音素を返す辞書]
# }
class FakeDictionary:
    def __init__(self, phonemes):
        # 公式辞書は index 0 を使わないので、先頭にダミーを置いて 1 から対応させる。
        self.phonemes = ["<pad>", *phonemes]

    def __len__(self):
        return len(self.phonemes)

    def decode_one(self, index, scalar=False):
        return self.phonemes[index]


# {
#   責務: [FakeBaseBinarizer: 公式の check_coverage と同じく、辞書の全音素が学習データに現れないと失敗する]
# }
class FakeBaseBinarizer:
    def __init__(self, phonemes, ph_seqs):
        self.phoneme_dictionary = FakeDictionary(phonemes)
        self.items = {index: {"ph_seq": seq} for index, seq in enumerate(ph_seqs)}

    def check_coverage(self):
        occurred = {index for item in self.items.values() for index in item["ph_seq"]}
        required = set(range(1, len(self.phoneme_dictionary)))
        if required - occurred:
            raise FakeBinarizationError("phoneme coverage")


# {
#   責務: [DiffSingerBinarizeEntryTests: 公式binarizationの入口が、AP・SP の不足だけを許すことを確認する]
#   補足: [公式の本体は実行しない(辞書と検査だけの代替モジュール)。実素材での実行は未確認]
# }
class DiffSingerBinarizeEntryTests(unittest.TestCase):
    def setUp(self):
        basics = types.ModuleType("basics")
        module = types.ModuleType("basics.base_binarizer")
        module.BinarizationError = FakeBinarizationError
        module.BaseBinarizer = FakeBaseBinarizer
        basics.base_binarizer = module
        patcher = patch.dict(sys.modules, {"basics": basics, "basics.base_binarizer": module})
        patcher.start()
        self.addCleanup(patcher.stop)
        entry.allow_unobserved_special_phonemes()
        import basics.base_binarizer as base

        self.base = base

    def test_missing_only_ap_and_sp_is_allowed(self):
        # 辞書: a=1, i=2, AP=3, SP=4。学習データには a と i だけが現れる。
        binarizer = self.base.BaseBinarizer(["a", "i", "AP", "SP"], [[1, 2]])

        binarizer.check_coverage()

    def test_missing_only_sp_is_allowed(self):
        binarizer = self.base.BaseBinarizer(["a", "i", "AP", "SP"], [[1, 2, 3]])

        binarizer.check_coverage()

    def test_missing_other_phoneme_still_fails(self):
        binarizer = self.base.BaseBinarizer(["a", "i", "AP", "SP"], [[1, 3, 4]])

        with self.assertRaises(FakeBinarizationError):
            binarizer.check_coverage()

    def test_full_coverage_passes_through(self):
        binarizer = self.base.BaseBinarizer(["a", "i", "AP", "SP"], [[1, 2, 3, 4]])

        binarizer.check_coverage()


if __name__ == "__main__":
    unittest.main()

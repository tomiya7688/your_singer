"""モデルカタログのテスト（通信なし）。"""

import unittest

from your_singer_ml.model_catalog import CATALOG, get_entry, license_notice, list_models

IDS = [
    "vocoder-pc-nsf-hifigan-2025-02",
    "separation-mdx-kim-vocal-2",
    "separation-mdx-voc-ft",
    "separation-demucs-htdemucs",
]


class ModelCatalogTest(unittest.TestCase):
    def test_entries_are_available(self):
        self.assertEqual(len(CATALOG), 4)
        for entry_id in IDS:
            self.assertEqual(get_entry(entry_id).id, entry_id)

    def test_list_models_returns_all_entries(self):
        models = list_models({})["models"]
        self.assertEqual([m["id"] for m in models], IDS)
        self.assertEqual(models[0]["license_label"], "CC BY-NC-SA 4.0")
        self.assertEqual(set(models[0]), set(CATALOG[0].__dataclass_fields__))

    def test_unknown_id_raises(self):
        with self.assertRaises(KeyError):
            get_entry("unknown")

    def test_vocoder_notice_mentions_non_commercial(self):
        notice = license_notice(get_entry(IDS[0]))
        self.assertIn("非商用限定", notice)
        self.assertIn("帰属表示", notice)

    def test_mdx_notice_mentions_unstated(self):
        for entry_id in IDS[1:3]:
            notice = license_notice(get_entry(entry_id))
            self.assertIn("ライセンス未明示", notice)
            self.assertIn("ライセンス未明示", notice)
            self.assertNotIn("非商用限定", notice)

    def test_separation_notice_excludes_generated_outputs(self):
        for entry_id in IDS[1:]:
            notice = license_notice(get_entry(entry_id))
            self.assertIn("分離した音声や作成した音声モデル", notice)

    def test_demucs_notice_has_no_non_commercial(self):
        notice = license_notice(get_entry(IDS[3]))
        self.assertNotIn("非商用", notice)
        self.assertNotIn("ライセンス未明示", notice)


if __name__ == "__main__":
    unittest.main()

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from your_singer_ml import diffsinger_key_audit
from your_singer_ml.diffsinger_key_audit import compare_keys, write_key_audit


# {
#   責務: [WriteKeyAuditTest: write_key_audit が出力フォルダを作って key_audit.json を書くことを確かめる]
#   処理: [1: 存在しないフォルダを指定, 2: 鍵の読取を未実施扱いにして呼ぶ, 3: JSONが書かれたことを確かめる]
#   補足: [学習用Pythonは起動せず、read_checkpoint_keys を差し替える]
# }
class WriteKeyAuditTest(unittest.TestCase):
    def test_creates_missing_output_dir_and_writes_json(self):
        with tempfile.TemporaryDirectory() as tmp:
            output_dir = Path(tmp) / "not_yet" / "run"
            with mock.patch.object(
                diffsinger_key_audit, "read_checkpoint_keys", side_effect=[["a"], None]
            ):
                audit = write_key_audit(
                    "python", Path("init.ckpt"), Path("trained.ckpt"), output_dir, {}
                )
            written = json.loads((output_dir / "key_audit.json").read_text(encoding="utf-8"))
            self.assertEqual(written, audit)
            self.assertEqual(written["status"], "not_run")


class CompareKeysTest(unittest.TestCase):
    def test_reports_missing_and_unexpected(self):
        missing, unexpected = compare_keys({"a", "b", "x"}, {"a", "b", "c", "d"})
        self.assertEqual(missing, ["c", "d"])
        self.assertEqual(unexpected, ["x"])

    def test_identical_sets_have_no_difference(self):
        self.assertEqual(compare_keys(["a", "b"], ["b", "a"]), ([], []))

    def test_empty_initial_reports_all_missing(self):
        self.assertEqual(compare_keys([], ["b", "a"]), (["a", "b"], []))


if __name__ == "__main__":
    unittest.main()

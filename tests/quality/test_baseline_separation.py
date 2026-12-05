"""分離の Baseline の状態・失敗率・実行設定の試験(合成素材と偽の分離器を使う)。"""

import contextlib
import io
import json
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "quality"))

import baseline_separation
import build_synthetic_gold as builder


# {
#   "責務": "BaselineSeparationTests: 成功・失敗・未実行を区別して記録することを確認する",
#   "フィールド": ["root: 一時フォルダ", "path: 生成した manifest"]
# }
class BaselineSeparationTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.path = builder.build(self.root / "gold")

    def run_baseline(self, separator=shutil.copyfile):
        return baseline_separation.run_baseline(self.path, self.root / "out", separator)

    def test_copying_separator_is_ok_and_repeats_identically(self):
        first = self.run_baseline()
        self.assertEqual(first, self.run_baseline())
        self.assertEqual(
            {"ok": 3, "failed": 0, "not_run": 0, "digital_silence": 0, "failure_rate": 0.0},
            first["summary"],
        )
        result = first["items"][0]["separation"]
        self.assertEqual(first["items"][0]["input_sha256"], result["output_sha256"])
        self.assertEqual(0.0, result["duration_difference_seconds"])

    def test_random_separator_repeats_identically(self):
        def shifted(_, output):
            builder.write_wav(output, [random.random() / 2 for _ in range(80)])

        first = self.run_baseline(shifted)
        random.random()
        self.assertEqual(first, self.run_baseline(shifted))
        self.assertEqual(0, first["run"]["settings"]["shift_seed"])

    def test_failure_is_counted_and_keeps_only_the_error_type(self):
        def fail_first(source, output):
            if output.name == "item0000.wav":
                raise SystemExit(f"失敗 {source}")
            shutil.copyfile(source, output)

        baseline = self.run_baseline(fail_first)
        self.assertEqual(
            {"status": "failed", "error": "SystemExit"}, baseline["items"][0]["separation"]
        )
        self.assertAlmostEqual(1 / 3, baseline["summary"]["failure_rate"])
        self.assertNotIn(str(self.root.name), json.dumps(baseline))

    def test_old_output_is_not_reused_when_nothing_is_written(self):
        self.run_baseline()
        baseline = self.run_baseline(lambda _, __: None)
        self.assertEqual(3, baseline["summary"]["failed"])

    def test_output_over_evaluation_audio_is_rejected(self):
        manifest = json.loads(self.path.read_text(encoding="utf-8"))
        audio = manifest["items"][0]["audio"]
        (self.path.parent / audio["path"]).rename(self.path.parent / "item0000.wav")
        audio["path"] = "item0000.wav"
        self.path.write_text(json.dumps(manifest), encoding="utf-8")
        with self.assertRaises(ValueError):
            baseline_separation.run_baseline(self.path, self.path.parent, shutil.copyfile)
        self.assertTrue((self.path.parent / "item0000.wav").is_file())

    def test_separator_output_with_paths_is_not_shown(self):
        def noisy(source, output):
            print(source)
            print(source, file=sys.stderr)
            shutil.copyfile(source, output)

        shown = io.StringIO()
        with contextlib.redirect_stdout(shown), contextlib.redirect_stderr(shown):
            self.run_baseline(noisy)
        self.assertEqual("", shown.getvalue())

    def test_missing_model_is_not_run_and_has_no_failure_rate(self):
        with patch.object(baseline_separation, "_version", return_value=None):
            baseline = baseline_separation.run_baseline(self.path, self.root / "out")
        self.assertEqual(3, baseline["summary"]["not_run"])
        self.assertIsNone(baseline["summary"]["failure_rate"])
        self.assertEqual("model_missing", baseline["items"][0]["separation"]["reason"])

    def test_changed_audio_is_rejected(self):
        manifest = json.loads(self.path.read_text(encoding="utf-8"))
        builder.write_wav(self.path.parent / manifest["items"][0]["audio"]["path"], [0.0] * 80)
        with self.assertRaises(ValueError):
            self.run_baseline()
        shown = io.StringIO()
        with contextlib.redirect_stderr(shown):
            code = baseline_separation.main(
                [str(self.path), str(self.root / "b.json"), str(self.root / "out")]
            )
        self.assertEqual(2, code)
        self.assertNotIn(self.root.name, shown.getvalue())


if __name__ == "__main__":
    unittest.main()

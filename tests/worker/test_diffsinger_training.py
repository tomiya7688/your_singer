import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import call, mock_open, patch

from your_singer_ml import diffsinger_training


class DiffSingerTrainingTests(unittest.TestCase):
    def setUp(self):
        self.trainer_root = Path.cwd().resolve()
        self.trainer_python = self.trainer_root / "runtime" / "python.exe"
        self.entry = self.trainer_root / "source" / "scripts" / "train.py"
        self.config_path = Path(__file__).resolve()
        self.output_dir = (
            self.trainer_root.parent / f"{self.trainer_root.name}-diffsinger-test-output"
        )
        self.payload = {
            "trainer_root": str(self.trainer_root),
            "config_path": str(self.config_path),
            "exp_name": "test-job",
            "output_dir": str(self.output_dir),
        }

    def test_config_sha256_mismatch_is_rejected_and_match_returns_hash(self):
        import hashlib

        actual = hashlib.sha256(self.config_path.read_bytes()).hexdigest()
        self.assertEqual(actual, diffsinger_training.verify_config_sha256(self.config_path, actual))
        self.assertEqual(actual, diffsinger_training.verify_config_sha256(self.config_path, None))
        with self.assertRaisesRegex(ValueError, "SHA-256が計画と一致しません"):
            diffsinger_training.verify_config_sha256(self.config_path, "0" * 64)

    def test_missing_trainer_entry_fails_before_starting_a_process(self):
        with patch.object(Path, "is_file", new=lambda path: False):
            with patch("your_singer_ml.diffsinger_training.run_reclaiming") as run:
                with self.assertRaisesRegex(FileNotFoundError, "固定DiffSingerの学習入口"):
                    diffsinger_training.train_diffsinger(self.payload)
        run.assert_not_called()

    def test_missing_private_runtime_fails_before_starting_a_process(self):
        with patch.object(Path, "is_file", new=lambda path: path == self.entry):
            with patch("your_singer_ml.diffsinger_training.run_reclaiming") as run:
                with self.assertRaisesRegex(FileNotFoundError, "専用Python runtime"):
                    diffsinger_training.train_diffsinger(self.payload)
        run.assert_not_called()

    def test_output_inside_bundle_is_rejected_before_starting_a_process(self):
        payload = dict(self.payload, output_dir=str(self.trainer_root / "checkpoints"))
        with patch("your_singer_ml.diffsinger_training.run_reclaiming") as run:
            with self.assertRaisesRegex(ValueError, "bundleの外"):
                diffsinger_training.train_diffsinger(payload)
        run.assert_not_called()

    def test_job_name_cannot_escape_the_per_job_checkpoint_directory(self):
        payload = dict(self.payload, exp_name="../other-job")
        with patch("your_singer_ml.diffsinger_training.run_reclaiming") as run:
            with self.assertRaisesRegex(ValueError, "job名"):
                diffsinger_training.train_diffsinger(payload)
        run.assert_not_called()

    def test_success_uses_bundled_runtime_and_job_scoped_outputs(self):
        log_writer = mock_open()
        bundle_files = {self.entry, self.trainer_python, self.config_path}
        with patch.object(Path, "is_file", new=lambda path: path in bundle_files):
            with patch.object(Path, "mkdir") as mkdir:
                with patch.object(Path, "open", log_writer):
                    with patch(
                        "your_singer_ml.diffsinger_training.run_reclaiming",
                        return_value=SimpleNamespace(returncode=0),
                    ) as run:
                        result = diffsinger_training.train_diffsinger(self.payload)

        command = run.call_args.args[0]
        self.assertEqual(command[0], str(self.trainer_python))
        self.assertEqual(command[1], str(self.entry))
        self.assertEqual(run.call_args.kwargs["cwd"], self.output_dir)
        self.assertEqual(
            run.call_args.kwargs["env"]["TEMP"], str(self.output_dir / "runtime-state" / "temp")
        )
        self.assertEqual(result["exit_code"], 0)
        self.assertEqual(result["log_path"], str(self.output_dir / "trainer.log"))
        self.assertIn(call(parents=True, exist_ok=True), mkdir.call_args_list)
        log_writer.assert_any_call("a", encoding="utf-8")

    def test_nonzero_exit_fails_and_keeps_the_log_path(self):
        log_writer = mock_open()
        bundle_files = {self.entry, self.trainer_python, self.config_path}
        with patch.object(Path, "is_file", new=lambda path: path in bundle_files):
            with patch.object(Path, "mkdir"):
                with patch.object(Path, "open", log_writer):
                    with patch(
                        "your_singer_ml.diffsinger_training.run_reclaiming",
                        return_value=SimpleNamespace(returncode=7),
                    ):
                        with self.assertRaisesRegex(RuntimeError, "終了コード7") as error:
                            diffsinger_training.train_diffsinger(self.payload)

        self.assertIn(str(self.output_dir / "trainer.log"), str(error.exception))
        log_writer.assert_any_call("a", encoding="utf-8")


# {
#   責務: [DiffSingerFailureRecordTests: 取消・タイムアウトが失敗種別として残り、学習成功(result)を作らないことを確認する]
#   補足: [子プロセスは起動せず、_run_training を差し替えて例外の経路だけを見る]
# }
class DiffSingerFailureRecordTests(unittest.TestCase):
    # {
    #   責務: [test_cancel_and_timeout_are_recorded_without_a_success_result: 取消とタイムアウトがrun_failure.jsonに残り、例外を握りつぶさず再送出することを確認する]
    #   処理: [1: 例外ごとに一時出力先を用意する 2: _run_training を例外で失敗させる 3: 種別と再送出と result.json の不在を確認する]
    # }
    def test_cancel_and_timeout_are_recorded_without_a_success_result(self):
        import json
        import tempfile

        trainer_root = Path.cwd().resolve()
        entry = trainer_root / "source" / "scripts" / "train.py"
        config_path = Path(__file__).resolve()
        cases = ((KeyboardInterrupt(), "canceled"), (TimeoutError("停止"), "timeout"))
        for error, kind in cases:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                output_dir = Path(directory) / "job"
                payload = {"exp_name": "job", "output_dir": str(output_dir)}
                resolved = (
                    trainer_root,
                    trainer_root / "python",
                    entry,
                    config_path,
                    "job",
                    output_dir,
                )
                with patch.object(
                    diffsinger_training, "_resolve_training_paths", return_value=resolved
                ):
                    with patch.object(diffsinger_training, "_run_training", side_effect=error):
                        with self.assertRaises(type(error)):
                            diffsinger_training.train_diffsinger(payload)
                record = json.loads((output_dir / "run_failure.json").read_text(encoding="utf-8"))
                self.assertEqual(record["kind"], kind)
                self.assertFalse((output_dir / "result.json").exists())


class RecipeOverlayTests(unittest.TestCase):
    # {
    #   "責務": {"RecipeOverlayTests": "Recipeの設定overlayを、実configへ重ねる前に検証して書き出すことを確認する"},
    #   "補足": ["CPUのみ。Trainerは起動しない", "実音声・実学習の結果は対象外"]
    # }
    OVERLAY = "use_breathiness_embed: false\nuse_energy_embed: false\nuse_tension_embed: false\nuse_voicing_embed: false\n"

    def _sha(self, text: str) -> str:
        import hashlib

        return hashlib.sha256(text.encode("utf-8")).hexdigest()

    def test_overlay_is_written_with_base_config_and_verified_hash(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory) / "base.yaml"
            base.write_text("max_updates: 3\n", encoding="utf-8")
            output = Path(directory) / "job"
            output.mkdir()
            path, sha = diffsinger_training.write_recipe_overlay(
                base, self.OVERLAY, self._sha(self.OVERLAY), output
            )
            text = path.read_text(encoding="utf-8")
            self.assertEqual(sha, self._sha(self.OVERLAY))
            self.assertIn("base_config:", text)
            self.assertIn(json.dumps(str(base.resolve())), text)
            self.assertIn("use_voicing_embed: false", text)

    def test_hash_mismatch_or_missing_hash_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory) / "base.yaml"
            base.write_text("max_updates: 3\n", encoding="utf-8")
            for expected in ("0" * 64, None, ""):
                with self.subTest(expected=expected):
                    with self.assertRaisesRegex(ValueError, "SHA-256が計画と一致しません"):
                        diffsinger_training.write_recipe_overlay(
                            base, self.OVERLAY, expected, Path(directory)
                        )

    def test_unknown_key_true_teacher_and_malformed_lines_are_rejected(self):
        cases = {
            "未知キー": "use_unknown_embed: false\n",
            "教師なしのtrue": "use_energy_embed: true\n",
            "書式違い": "use_energy_embed = false\n",
            "重複": "use_energy_embed: false\nuse_energy_embed: false\n",
            "空": "",
        }
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory) / "base.yaml"
            base.write_text("max_updates: 3\n", encoding="utf-8")
            for name, overlay in cases.items():
                with self.subTest(case=name):
                    with self.assertRaises(ValueError):
                        diffsinger_training.write_recipe_overlay(
                            base, overlay, self._sha(overlay), Path(directory)
                        )

    def test_overlay_is_applied_before_training_and_hash_is_reported(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "job"
            payload = {
                "exp_name": "job",
                "output_dir": str(output),
                "config_overlay_yaml": self.OVERLAY,
                "expected_config_overlay_sha256": self._sha(self.OVERLAY),
            }
            resolved = (
                Path(directory),
                Path("python"),
                Path("train.py"),
                Path(__file__).resolve(),
                "job",
                output,
            )
            with patch.object(
                diffsinger_training, "_resolve_training_paths", return_value=resolved
            ):
                with patch.object(
                    diffsinger_training, "_run_training", return_value={"log_path": "x"}
                ) as run:
                    result = diffsinger_training.train_diffsinger(payload)
            used_config = run.call_args.args[4]
            self.assertEqual(used_config.name, "recipe-overlay.yaml")
            self.assertEqual(result["config_overlay_sha256"], self._sha(self.OVERLAY))

    def test_no_overlay_keeps_previous_behavior(self):
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "job"
            payload = {"exp_name": "job", "output_dir": str(output)}
            base = Path(__file__).resolve()
            resolved = (Path(directory), Path("python"), Path("train.py"), base, "job", output)
            with patch.object(
                diffsinger_training, "_resolve_training_paths", return_value=resolved
            ):
                with patch.object(
                    diffsinger_training, "_run_training", return_value={"log_path": "x"}
                ) as run:
                    result = diffsinger_training.train_diffsinger(payload)
            self.assertEqual(run.call_args.args[4], base)
            self.assertIsNone(result["config_overlay_sha256"])


if __name__ == "__main__":
    unittest.main()

import json
import tempfile
import unittest
from pathlib import Path

from your_singer_ml.run_report import (
    build_run_report,
    lock_revision,
    normalize_key_observation,
    sha256_file,
)


# {
#   責務: [RunReportTests: 実行記録が成果物の相対パスとsha256を残し、不正な成果物を拒否することを確認する]
# }
class RunReportTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.output = Path(self.temporary.name) / "trainer"
        (self.output / "model_assets").mkdir(parents=True)
        self.weights = self.output / "model_assets" / "m.safetensors"
        self.weights.write_bytes(b"weights")

    def test_report_records_relative_paths_hashes_and_requested_values(self):
        report = build_run_report(
            "job-1", "fine_tune", 7, 0, self.output, [("model_weights", self.weights)]
        )
        self.assertEqual(report["schema_version"], "2")
        self.assertEqual(report["resolved_mode"], "fine_tune")
        self.assertIsNone(report["observed_mode"])
        self.assertIsNone(report["initialization_observed"])
        self.assertEqual(
            report["artifacts"],
            [
                dict(
                    kind="model_weights",
                    path="model_assets/m.safetensors",
                    sha256=sha256_file(self.weights),
                )
            ],
        )
        saved = json.loads((self.output / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(saved, report)

    def test_missing_empty_and_outside_artifacts_are_rejected(self):
        with self.assertRaises(FileNotFoundError):
            build_run_report("j", None, None, 0, self.output, [("w", self.output / "none.bin")])
        empty = self.output / "empty.bin"
        empty.write_bytes(b"")
        with self.assertRaises(FileNotFoundError):
            build_run_report("j", None, None, 0, self.output, [("w", empty)])
        outside = Path(self.temporary.name) / "outside.bin"
        outside.write_bytes(b"x")
        with self.assertRaises(ValueError):
            build_run_report("j", None, None, 0, self.output, [("w", outside)])

    def test_observed_mode_is_recorded_separately_from_the_requested_mode(self):
        # 要求したモードと、Trainerが実際に使ったモードを別の項目で残す。
        report = build_run_report(
            "job-1",
            "fine_tune",
            7,
            0,
            self.output,
            [("model_weights", self.weights)],
            observed_mode="from_scratch",
        )
        self.assertEqual(report["resolved_mode"], "fine_tune")
        self.assertEqual(report["observed_mode"], "from_scratch")
        saved = json.loads((self.output / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["observed_mode"], "from_scratch")

    def test_unknown_observed_mode_is_rejected(self):
        with self.assertRaises(ValueError):
            build_run_report(
                "job-1",
                "fine_tune",
                7,
                0,
                self.output,
                [("model_weights", self.weights)],
                observed_mode="auto",
            )


# {
#   責務: [ResourceRevisionAndKeyObservationTests: 資源revision(lockのsha256)と初期重みの欠けた鍵・余剰の鍵の一覧を、CPUだけで記録することを確認する]
# }
class ResourceRevisionAndKeyObservationTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.output = self.root / "trainer"
        self.output.mkdir()
        self.weights = self.output / "m.bin"
        self.weights.write_bytes(b"weights")
        self.lock = self.root / "diffsinger-source.lock.json"
        self.lock.write_text('{"version": "2.5.1"}', encoding="utf-8")

    def build(self, **extra):
        return build_run_report(
            "job-1", "fine_tune", 7, 0, self.output, [("model_weights", self.weights)], **extra
        )

    def test_lock_revision_is_the_sha256_of_the_lock_file(self):
        # 資源revisionは commit hash ではなく lock ファイルの sha256 である(D-34)。
        revision = lock_revision(self.lock)
        self.assertEqual(
            revision, dict(lock="diffsinger-source.lock.json", sha256=sha256_file(self.lock))
        )
        report = self.build(resource_lock=self.lock)
        self.assertEqual(report["resource_revision"], revision)
        saved = json.loads((self.output / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["resource_revision"], revision)

    def test_changing_the_lock_file_changes_the_revision(self):
        before = lock_revision(self.lock)["sha256"]
        self.lock.write_text('{"version": "2.5.2"}', encoding="utf-8")
        self.assertNotEqual(lock_revision(self.lock)["sha256"], before)

    def test_missing_or_empty_lock_is_rejected_instead_of_recording_a_revision(self):
        with self.assertRaises(FileNotFoundError):
            lock_revision(self.root / "none.lock.json")
        empty = self.root / "empty.lock.json"
        empty.write_bytes(b"")
        with self.assertRaises(FileNotFoundError):
            self.build(resource_lock=empty)

    def test_revision_is_null_when_no_lock_is_given(self):
        report = self.build()
        self.assertIsNone(report["resource_revision"])

    def test_key_observation_lists_missing_and_unexpected_keys_separately(self):
        # 欠けた鍵と余剰の鍵を、合否だけでなく一覧と件数で残す(D-34)。
        report = self.build(
            key_observation=dict(
                missing_keys=["dec.b", "dec.a", "dec.a"],
                unexpected_keys=["old.w"],
            )
        )
        self.assertEqual(
            report["initial_weight_keys"],
            dict(
                missing_keys=["dec.a", "dec.b"],
                unexpected_keys=["old.w"],
                missing_count=2,
                unexpected_count=1,
            ),
        )

    def test_key_observation_is_null_when_not_observed(self):
        # 未観測のときは一致したと主張せず null にする。
        self.assertIsNone(self.build()["initial_weight_keys"])

    def test_empty_key_observation_is_recorded_as_observed_with_no_keys(self):
        report = self.build(key_observation=dict(missing_keys=[], unexpected_keys=[]))
        self.assertEqual(report["initial_weight_keys"]["missing_count"], 0)
        self.assertEqual(report["initial_weight_keys"]["unexpected_count"], 0)

    def test_malformed_key_observation_is_rejected(self):
        with self.assertRaises(ValueError):
            normalize_key_observation(dict(missing_keys=["a"]))
        with self.assertRaises(ValueError):
            normalize_key_observation(dict(missing_keys="a", unexpected_keys=[]))
        with self.assertRaises(ValueError):
            normalize_key_observation(dict(missing_keys=[1], unexpected_keys=[]))
        with self.assertRaises(ValueError):
            self.build(key_observation=dict(missing_keys=None, unexpected_keys=[]))
        self.assertFalse((self.output / "run_manifest.json").exists())


if __name__ == "__main__":
    unittest.main()

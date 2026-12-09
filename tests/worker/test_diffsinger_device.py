import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import yaml

from your_singer_ml import diffsinger_device


class DiffSingerDeviceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.python = self.tmp / "python"
        self.env = {"PATH": "/usr/bin"}

    def test_cpu_request_never_probes_cuda(self):
        with patch.object(diffsinger_device.subprocess, "run") as run:
            self.assertEqual(
                "cpu", diffsinger_device.resolve_accelerator("cpu", self.python, self.env)
            )
        run.assert_not_called()

    def test_auto_uses_gpu_only_when_cuda_reports_available(self):
        done = subprocess.CompletedProcess([], 0, stdout="1", stderr="")
        with patch.object(diffsinger_device.subprocess, "run", return_value=done):
            self.assertEqual(
                "gpu", diffsinger_device.resolve_accelerator("auto", self.python, self.env)
            )
        done = subprocess.CompletedProcess([], 0, stdout="0", stderr="")
        with patch.object(diffsinger_device.subprocess, "run", return_value=done):
            self.assertEqual(
                "cpu", diffsinger_device.resolve_accelerator("auto", self.python, self.env)
            )

    def test_auto_falls_back_to_cpu_when_the_probe_fails(self):
        with patch.object(diffsinger_device.subprocess, "run", side_effect=OSError("no python")):
            self.assertEqual(
                "cpu", diffsinger_device.resolve_accelerator("auto", self.python, self.env)
            )
        with patch.object(
            diffsinger_device.subprocess,
            "run",
            side_effect=subprocess.TimeoutExpired(cmd="x", timeout=1),
        ):
            self.assertEqual(
                "cpu", diffsinger_device.resolve_accelerator("auto", self.python, self.env)
            )

    def test_forced_gpu_fails_when_cuda_is_missing(self):
        done = subprocess.CompletedProcess([], 0, stdout="0", stderr="")
        with patch.object(diffsinger_device.subprocess, "run", return_value=done):
            with self.assertRaises(RuntimeError):
                diffsinger_device.resolve_accelerator("gpu", self.python, self.env)

    def test_unknown_accelerator_is_rejected(self):
        with self.assertRaises(ValueError):
            diffsinger_device.resolve_accelerator("tpu", self.python, self.env)

    def test_cpu_overlay_sets_cpu_and_full_precision_on_top_of_the_base_config(self):
        base = self.tmp / "base.yaml"
        base.write_text("hop_size: 512\n", encoding="utf-8")
        overlay = diffsinger_device.write_device_overlay(base, "cpu", self.tmp)
        data = yaml.safe_load(overlay.read_text(encoding="utf-8"))
        self.assertEqual([str(base.resolve())], data["base_config"])
        self.assertEqual("cpu", data["pl_trainer_accelerator"])
        self.assertEqual(1, data["pl_trainer_devices"])
        self.assertEqual("32-true", data["pl_trainer_precision"])

    def test_gpu_overlay_uses_mixed_precision(self):
        base = self.tmp / "base.yaml"
        base.write_text("hop_size: 512\n", encoding="utf-8")
        overlay = diffsinger_device.write_device_overlay(base, "gpu", self.tmp)
        data = yaml.safe_load(overlay.read_text(encoding="utf-8"))
        self.assertEqual("gpu", data["pl_trainer_accelerator"])
        self.assertEqual("16-mixed", data["pl_trainer_precision"])

    def test_unknown_overlay_accelerator_is_rejected(self):
        with self.assertRaises(ValueError):
            diffsinger_device.write_device_overlay(self.tmp / "base.yaml", "tpu", self.tmp)


if __name__ == "__main__":
    unittest.main()

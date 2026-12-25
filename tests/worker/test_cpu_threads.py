import unittest
from unittest import mock

from your_singer_ml import cpu_threads


class ResolveCpuThreadsTests(unittest.TestCase):
    def test_unspecified_uses_all_logical_cores(self):
        self.assertEqual(8, cpu_threads.resolve_cpu_threads(None, logical_cores=8))
        self.assertEqual(8, cpu_threads.resolve_cpu_threads("  ", logical_cores=8))

    def test_unspecified_defaults_to_os_cpu_count(self):
        with mock.patch.object(cpu_threads.os, "cpu_count", return_value=6):
            self.assertEqual(6, cpu_threads.resolve_cpu_threads(None))

    def test_specified_integer_and_digit_string_are_used(self):
        self.assertEqual(4, cpu_threads.resolve_cpu_threads(4, logical_cores=8))
        self.assertEqual(3, cpu_threads.resolve_cpu_threads(" 3 ", logical_cores=8))
        self.assertEqual(1, cpu_threads.resolve_cpu_threads(1, logical_cores=8))
        self.assertEqual(8, cpu_threads.resolve_cpu_threads(8, logical_cores=8))

    def test_zero_and_negative_are_rejected_with_reason(self):
        for value in (0, -2, "0"):
            with self.subTest(value=value):
                with self.assertRaisesRegex(ValueError, "1以上"):
                    cpu_threads.resolve_cpu_threads(value, logical_cores=8)

    def test_over_logical_cores_is_rejected_with_reason(self):
        with self.assertRaisesRegex(ValueError, "論理コア数\\(8\\)以下"):
            cpu_threads.resolve_cpu_threads(9, logical_cores=8)

    def test_non_numeric_values_are_rejected(self):
        for value in ("abc", "4.0", "-1", 2.5, True, [4]):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    cpu_threads.resolve_cpu_threads(value, logical_cores=8)


class ApplyCpuThreadsTests(unittest.TestCase):
    def test_sets_omp_and_mkl_without_mutating_input(self):
        source = {"PATH": "/usr/bin"}
        updated = cpu_threads.apply_cpu_threads(source, 4)
        self.assertEqual("4", updated["OMP_NUM_THREADS"])
        self.assertEqual("4", updated["MKL_NUM_THREADS"])
        self.assertEqual("/usr/bin", updated["PATH"])
        self.assertNotIn("OMP_NUM_THREADS", source)


if __name__ == "__main__":
    unittest.main()

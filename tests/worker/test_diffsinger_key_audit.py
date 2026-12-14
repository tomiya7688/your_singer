import unittest

from your_singer_ml.diffsinger_key_audit import compare_keys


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

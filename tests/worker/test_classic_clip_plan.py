import sys
import unittest
from pathlib import Path

WORKER = Path(__file__).resolve().parents[2] / "src/process/YourSinger.Process/processing/ml/worker"
sys.path.insert(0, str(WORKER))

from your_singer_ml.classic_clip_plan import plan_phone_clips


class ClassicClipPlanTests(unittest.TestCase):
    def test_sample_boundaries(self):
        clips = plan_phone_clips(
            ["a", "ka"], [0.0, 0.1], [0.1, 0.3], sample_rate=1000, frame_count=300
        )
        self.assertEqual([(c.start_sample, c.end_sample) for c in clips], [(0, 100), (100, 300)])
        self.assertEqual(clips[1].duration_ms, 200)

    def test_invalid_boundaries(self):
        for starts, ends in (
            ([0.0, 0.05], [0.1, 0.2]),
            ([0.0, 0.1], [0.1, float("nan")]),
            ([0.0, 0.1], [0.1, 0.4]),
        ):
            with self.subTest(starts=starts, ends=ends), self.assertRaises(ValueError):
                plan_phone_clips(["a", "ka"], starts, ends, sample_rate=1000, frame_count=300)

    def test_mismatched_lengths(self):
        with self.assertRaises(ValueError):
            plan_phone_clips(["a"], [], [0.1], sample_rate=1000, frame_count=300)

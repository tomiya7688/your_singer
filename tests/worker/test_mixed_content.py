from __future__ import annotations

import random
import unittest

from your_singer_ml.mixed_content import (
    detect_mixed_regions,
    multi_feature_candidates,
    reconcile_candidates,
)

HOP = 0.02


# {
#   "責務": "_sung: 保持音が続く人工F0列を作る",
#   "引数": ["seconds: 長さ(秒)", "notes: 音高(Hz)の並び"],
#   "戻り値": ["F0列"]
# }
def _sung(seconds, notes=(220.0, 247.0, 262.0)):
    n = int(seconds / HOP)
    per = max(1, n // len(notes))
    return [notes[min(i // per, len(notes) - 1)] for i in range(n)]


# {
#   "責務": "_spoken: 有声・無声が短く切り替わり音高が揺れる人工F0列を作る",
#   "引数": ["seconds: 長さ(秒)"],
#   "戻り値": ["F0列"]
# }
def _spoken(seconds):
    rng = random.Random(1)
    out = []
    for i in range(int(seconds / HOP)):
        out.append(None if (i // 3) % 2 else 110.0 * (1 + 0.3 * rng.random()))
    return out


def _w(labels):
    return [
        {"start_sec": i * 0.5, "end_sec": i * 0.5 + 1.0, "label": label, "confidence": 0.7}
        for i, label in enumerate(labels)
    ]


# {
#   "責務": "MixedContentTests: 混在検出と多特徴照合を合成特徴で確認する"
# }
class MixedContentTests(unittest.TestCase):
    def test_sung_top_is_singing(self):
        r = multi_feature_candidates(_sung(3.0), HOP)
        self.assertEqual(r["candidates"][0]["label"], "singing")
        self.assertEqual(r["candidates"][0]["score_kind"], "multi_feature_v1")

    def test_spoken_top_is_speech(self):
        r = multi_feature_candidates(_spoken(3.0), HOP)
        self.assertEqual(r["candidates"][0]["label"], "speech")

    def test_mc_then_singing_is_mixed(self):
        regions = detect_mixed_regions(_w(["speech", "speech", "singing", "singing"]))
        self.assertEqual(regions[0]["kind"], "mixed")
        self.assertEqual(regions[0]["transitions"], ["speech->singing"])
        out = reconcile_candidates(
            {"content_type": "singing", "confidence": 0.8},
            multi_feature_candidates(_sung(3.0), HOP),
            regions,
        )
        self.assertEqual(out["content_type"], "mixed")

    def test_short_singing_stays_ambiguous(self):
        regions = detect_mixed_regions(_w(["singing", "singing"]))
        self.assertEqual(regions[0]["kind"], "short_singing")
        out = reconcile_candidates(
            {"content_type": "singing", "confidence": 0.8},
            multi_feature_candidates(_sung(3.0), HOP),
            regions,
        )
        self.assertEqual(out["content_type"], "ambiguous")

    def test_rap_like_is_ambiguous(self):
        f0 = [100.0 + 40.0 * ((i * 7) % 5) / 4 if (i // 8) % 6 else None for i in range(150)]
        # 保持音が少なく音高が動くF0列。
        f0 = [100.0 * (2 ** (((i // 2) % 6) * 2 / 12)) for i in range(150)]
        r = multi_feature_candidates(f0, HOP)
        out = reconcile_candidates({"content_type": "speech", "confidence": 0.6}, r, [])
        self.assertEqual(out["content_type"], "ambiguous")

    def test_breathy_low_voicing_is_ambiguous(self):
        f0 = [200.0 if i % 10 == 0 else None for i in range(150)]
        out = reconcile_candidates(
            {"content_type": "speech", "confidence": 0.6},
            multi_feature_candidates(f0, HOP),
            [],
        )
        self.assertEqual(out["content_type"], "ambiguous")

    def test_window_boundary_silence_splits_regions(self):
        regions = detect_mixed_regions(
            _w(["speech", "silence", "singing", "singing", "singing", "singing"])
        )
        self.assertEqual([r["kind"] for r in regions], [])

    def test_override_wins_and_flags(self):
        out = reconcile_candidates(
            {"content_type": "speech", "confidence": 0.9}, None, [], "singing"
        )
        self.assertEqual(out["content_type"], "singing")
        self.assertTrue(out["user_overridden"])

    def test_model_unsupported_keeps_baseline(self):
        out = reconcile_candidates({"content_type": "speech", "confidence": 0.9}, None, [])
        self.assertEqual(out["content_type"], "speech")
        self.assertEqual(out["score_kind"], "rule_window_v1")

    def test_agreement_keeps_baseline(self):
        out = reconcile_candidates(
            {"content_type": "singing", "confidence": 0.8},
            multi_feature_candidates(_sung(4.0), HOP),
            [],
        )
        self.assertEqual(out["content_type"], "singing")

    def test_empty_and_bad_hop(self):
        self.assertEqual(multi_feature_candidates([], HOP)["candidates"], [])
        with self.assertRaises(ValueError):
            multi_feature_candidates([100.0], 0)


if __name__ == "__main__":
    unittest.main()


# {
#   "責務": "ClassifyContentConnectionTests: classify_contentが既存キーを保ち mixed_detection を追加することを確認する"
# }
class ClassifyContentConnectionTests(unittest.TestCase):
    def test_result_has_mixed_detection_and_old_keys(self):
        import math
        import tempfile
        import wave
        from pathlib import Path

        from your_singer_ml.content_classification import classify_content

        rate = 16000
        pcm = b"".join(
            int(8000 * math.sin(2 * math.pi * 220 * i / rate)).to_bytes(2, "little", signed=True)
            for i in range(rate * 2)
        )
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "a.wav"
            with wave.open(str(path), "wb") as w:
                w.setnchannels(1)
                w.setsampwidth(2)
                w.setframerate(rate)
                w.writeframes(pcm)
            out = classify_content(
                {"stage_version": "v", "segments": [{"segment_id": "s", "audio_path": str(path)}]}
            )
        item = out["classifications"][0]
        for key in (
            "content_type",
            "confidence",
            "speech_score",
            "singing_score",
            "user_overridden",
        ):
            self.assertIn(key, item)
        self.assertEqual(item["mixed_detection"]["schema_version"], 1)
        self.assertEqual(item["mixed_detection"]["status"], "ok")

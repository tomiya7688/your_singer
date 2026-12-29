"""audio_dedup モジュール(#286)の単体・定量試験。"""

from __future__ import annotations

import math
import random
import unittest

from pathlib import Path
import tempfile
import wave

from your_singer_ml.audio_dedup import (
    _fingerprint_wav_numpy,
    build_duplicate_graph,
    evaluate_dedup_predictions,
    fingerprint_samples,
    fingerprint_wav,
    match_fingerprints,
)


def _synth_melody(
    sample_rate: int,
    duration_sec: float,
    seed: int,
    gain: float = 0.5,
) -> list[float]:
    rng = random.Random(seed)
    total = int(sample_rate * duration_sec)
    samples: list[float] = []
    while len(samples) < total:
        length = min(
            rng.randrange(int(sample_rate * 0.08), int(sample_rate * 0.25)), total - len(samples)
        )
        hz = rng.choice((0.0, 146.8, 220.0, 293.7, 392.0, 523.3))
        amp = gain * rng.uniform(0.3, 1.0)
        samples.extend(
            0.0 if hz == 0.0 else amp * math.sin(2.0 * math.pi * hz * i / sample_rate)
            for i in range(length)
        )
    return samples


class AudioDedupTests(unittest.TestCase):
    def test_detects_gain_and_sample_rate_and_offset_duplicate(self) -> None:
        base_16k = _synth_melody(16000, 4.0, seed=101, gain=0.6)
        # 同じ音源を 44.1 kHz 相当へ線形補間し、音量も変更する
        target_len = int(round(len(base_16k) * 44100 / 16000))
        base_44k = []
        for idx in range(target_len):
            pos = idx * 16000 / 44100
            left = int(pos)
            right = min(left + 1, len(base_16k) - 1)
            frac = pos - left
            val = base_16k[left] * (1.0 - frac) + base_16k[right] * frac
            base_44k.append(val * 0.4)
        # 16k 音声の 0.5 秒〜3.5 秒を切り出す（offset_seconds ≈ +0.5）
        clip_16k = base_16k[int(16000 * 0.5) : int(16000 * 3.5)]

        fp_base = fingerprint_samples(base_16k, 16000)
        fp_44k = fingerprint_samples(base_44k, 44100)
        fp_clip = fingerprint_samples(clip_16k, 16000)

        same_res = match_fingerprints(fp_base, fp_44k)
        self.assertEqual(same_res.status, "duplicate")
        self.assertIsNotNone(same_res.score)
        self.assertGreaterEqual(same_res.score, 0.90)

        offset_res = match_fingerprints(fp_clip, fp_base)
        self.assertEqual(offset_res.status, "duplicate")
        self.assertIsNotNone(offset_res.offset_seconds)
        self.assertLessEqual(abs(offset_res.offset_seconds - 0.5), 0.10)

    def test_distinct_audio_and_unjudgeable_cases(self) -> None:
        fp_a = fingerprint_samples(_synth_melody(16000, 4.0, seed=1), 16000)
        fp_b = fingerprint_samples(_synth_melody(16000, 4.0, seed=2), 16000)
        fp_short = fingerprint_samples(_synth_melody(16000, 0.5, seed=1), 16000)
        fp_silence = fingerprint_samples([0.0] * (16000 * 4), 16000)

        self.assertEqual(match_fingerprints(fp_a, fp_b).status, "distinct")
        short_res = match_fingerprints(fp_short, fp_a)
        self.assertEqual(short_res.status, "unjudgeable")
        self.assertEqual(short_res.reason, "too_short")
        silence_res = match_fingerprints(fp_silence, fp_a)
        self.assertEqual(silence_res.status, "unjudgeable")
        self.assertEqual(silence_res.reason, "low_variance")

    def test_graph_groups_and_split_leak_metrics(self) -> None:
        base = _synth_melody(16000, 5.0, seed=77, gain=0.5)
        items = {
            "a": fingerprint_samples(base, 16000),
            "a_gain": fingerprint_samples([x * 0.4 for x in base], 16000),
            "a_clip": fingerprint_samples(base[int(16000 * 0.4) : int(16000 * 4.0)], 16000),
            "b": fingerprint_samples(_synth_melody(16000, 4.0, seed=88, gain=0.5), 16000),
        }
        graph = build_duplicate_graph(items)
        self.assertEqual(graph.item_to_group["a"], graph.item_to_group["a_gain"])
        self.assertEqual(graph.item_to_group["a"], graph.item_to_group["a_clip"])
        self.assertNotEqual(graph.item_to_group["a"], graph.item_to_group["b"])

        metrics = evaluate_dedup_predictions(
            true_duplicate_pairs=[("a", "a_gain"), ("a", "a_clip"), ("a_gain", "a_clip")],
            graph=graph,
            split_by_item={"a": "train", "a_gain": "train", "a_clip": "eval", "b": "eval"},
        )
        self.assertEqual(metrics["precision"], 1.0)
        self.assertEqual(metrics["recall"], 1.0)
        self.assertEqual(metrics["false_merge_count"], 0)
        self.assertEqual(metrics["split_leak_count"], 1)
        self.assertGreater(metrics["split_leak_rate"], 0.0)

    def test_numpy_fingerprint_matches_pure_python(self) -> None:
        samples = _synth_melody(16000, 1.5, seed=303, gain=0.6)
        with tempfile.TemporaryDirectory() as tmp:
            wav_path = Path(tmp) / "stereo.wav"
            with wave.open(str(wav_path), "wb") as handle:
                handle.setnchannels(2)
                handle.setsampwidth(2)
                handle.setframerate(16000)
                buf = bytearray()
                for x in samples:
                    v = max(-32768, min(32767, int(x * 32767)))
                    frame = v.to_bytes(2, "little", signed=True)
                    buf.extend(frame)
                    buf.extend(frame)
                handle.writeframes(bytes(buf))
            fast = _fingerprint_wav_numpy(wav_path)
            self.assertIsNotNone(fast)
            via_api = fingerprint_wav(wav_path)
            self.assertEqual(fast, via_api)
            # 純 Python のステレオ平均結果と一致することを確認
            expected = fingerprint_samples([int(x * 32767) / 32768.0 for x in samples], 16000)
            self.assertEqual(len(fast.frames), len(expected.frames))
            for (fe, fz), (ee, ez) in zip(fast.frames, expected.frames):
                self.assertAlmostEqual(fe, ee, places=5)
                self.assertAlmostEqual(fz, ez, places=5)


if __name__ == "__main__":
    unittest.main()

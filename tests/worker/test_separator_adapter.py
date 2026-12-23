import hashlib
import os
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

from your_singer_ml import mdx_separation, preprocessing
from your_singer_ml.separation_weights import WEIGHTS_ENV
from your_singer_ml.separator_adapter import (
    DEFAULT_SEPARATOR,
    SEPARATOR_ENV,
    STATUS_BUDGET_LIMITED,
    STATUS_FAILED,
    STATUS_OK,
    DemucsAdapter,
    MdxAdapter,
    VocalSeparatorAdapter,
    adapter_for,
    run_candidate,
    selected_adapter_name,
    separate_candidates,
    validate_vocal_wav,
)

SAMPLE_RATE = 44100


def _write_wav(path: Path, seconds: float, *, value: int = 1000, channels: int = 2) -> None:
    """テスト用に、一定値のPCM16 WAVを書く。

    責務: 形式・長さ・値が決まった候補音声を作る
    引数: [path: 保存先, seconds: 長さ(秒), value: 各サンプルの値, channels: チャンネル数]
    副作用: [pathへWAVを書く]
    """
    frames = int(SAMPLE_RATE * seconds)
    sample = value.to_bytes(2, "little", signed=True)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(channels)
        handle.setsampwidth(2)
        handle.setframerate(SAMPLE_RATE)
        handle.writeframes(sample * (frames * channels))


class FakeAdapter(VocalSeparatorAdapter):
    """テスト用の分離器。CPUで決まった内容のWAVを書く。

    責務: 共通の分離契約（preflight・run・model_info）を模擬する
    フィールド:
        method: 候補名
        seconds: 書く音声の長さ
        value: 書くサンプル値（0なら無音）
        error: 指定があれば run で送出する例外
        calls: run が呼ばれた回数
    """

    def __init__(
        self, method, *, seconds=2.0, value=1000, error=None, required_vram_mb=0, reason=None
    ):
        self.method = method
        self.seconds = seconds
        self.value = value
        self.error = error
        self.required_vram_mb = required_vram_mb
        self.reason = reason
        self.calls = 0

    def preflight(self):
        return self.reason

    def model_info(self):
        return {"model_id": f"fake:{self.method}", "model_revision": "fake-rev", "sha256": None}

    def run(self, source_path, output_path):
        self.calls += 1
        if self.error is not None:
            raise self.error
        _write_wav(output_path, self.seconds, value=self.value)


# {
#   責務: [SeparatorAdapterTest: 分離候補の共通契約（成功・失敗・予算・時刻・無音・選択）を確かめる]
#   処理: [偽の分離器と実WAVで、候補の保存・失敗時の既存出力・既定の選択を確かめる]
# }
class SeparatorAdapterTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.source = self.root / "source.wav"
        _write_wav(self.source, 2.0, value=500)
        self.out = self.root / "candidates"
        self.out.mkdir()

    def tearDown(self):
        self._tmp.cleanup()

    def test_successful_candidate_is_hashed_and_kept(self):
        outcome = run_candidate(FakeAdapter("fake-a"), self.source, self.out, source_seconds=2.0)
        self.assertEqual(outcome.status, STATUS_OK)
        self.assertEqual(outcome.method, "fake-a")
        self.assertEqual(outcome.time_offset_sec, 0.0)
        self.assertEqual(outcome.sample_rate, SAMPLE_RATE)
        self.assertTrue(Path(outcome.output_path).exists())
        expected = hashlib.sha256(Path(outcome.output_path).read_bytes()).hexdigest()
        self.assertEqual(outcome.sha256, expected)
        self.assertEqual(outcome.model_id, "fake:fake-a")
        self.assertIsNone(outcome.reason)

    def test_two_methods_are_both_kept_as_separate_candidates(self):
        outcomes = separate_candidates(
            self.source,
            self.out,
            [FakeAdapter("fake-a", value=1000), FakeAdapter("fake-b", value=2000)],
            source_seconds=2.0,
        )
        self.assertEqual([o.status for o in outcomes], [STATUS_OK, STATUS_OK])
        self.assertNotEqual(outcomes[0].sha256, outcomes[1].sha256)
        self.assertNotEqual(outcomes[0].output_path, outcomes[1].output_path)
        self.assertTrue(all(Path(o.output_path).exists() for o in outcomes))

    def test_one_failure_does_not_stop_other_candidates(self):
        outcomes = separate_candidates(
            self.source,
            self.out,
            [FakeAdapter("fake-a", error=RuntimeError("boom")), FakeAdapter("fake-b")],
            source_seconds=2.0,
        )
        self.assertEqual(outcomes[0].status, STATUS_FAILED)
        self.assertIn("boom", outcomes[0].reason)
        self.assertIsNone(outcomes[0].output_path)
        self.assertEqual(outcomes[1].status, STATUS_OK)
        # 失敗した候補の一時ファイルは残さない。
        leftovers = [p.name for p in self.out.iterdir() if p.name.startswith(".")]
        self.assertEqual(leftovers, [])

    def test_failure_keeps_existing_candidate_file(self):
        existing = self.out / "vocal-fake-a.wav"
        _write_wav(existing, 2.0, value=7)
        before = existing.read_bytes()
        outcome = run_candidate(
            FakeAdapter("fake-a", error=RuntimeError("boom")),
            self.source,
            self.out,
            source_seconds=2.0,
        )
        self.assertEqual(outcome.status, STATUS_FAILED)
        self.assertEqual(existing.read_bytes(), before)

    def test_failure_never_touches_source(self):
        before = self.source.read_bytes()
        run_candidate(FakeAdapter("fake-a", error=RuntimeError("boom")), self.source, self.out)
        self.assertEqual(self.source.read_bytes(), before)

    def test_missing_model_fails_safely_without_running(self):
        adapter = FakeAdapter("fake-a", reason="分離の重みがありません: fake")
        outcome = run_candidate(adapter, self.source, self.out, source_seconds=2.0)
        self.assertEqual(outcome.status, STATUS_FAILED)
        self.assertIn("重みがありません", outcome.reason)
        self.assertEqual(adapter.calls, 0)
        self.assertIsNone(outcome.output_path)
        self.assertEqual(list(self.out.iterdir()), [])

    def test_insufficient_vram_is_budget_limited_without_running(self):
        adapter = FakeAdapter("fake-a", required_vram_mb=6144)
        outcome = run_candidate(
            adapter, self.source, self.out, available_vram_mb=4096, source_seconds=2.0
        )
        self.assertEqual(outcome.status, STATUS_BUDGET_LIMITED)
        self.assertEqual(adapter.calls, 0)
        self.assertIsNone(outcome.output_path)

    def test_cpu_run_ignores_vram_requirement_of_zero(self):
        outcome = run_candidate(
            FakeAdapter("fake-a"), self.source, self.out, available_vram_mb=None, source_seconds=2.0
        )
        self.assertEqual(outcome.status, STATUS_OK)

    def test_silent_output_is_failed_as_missing_voice(self):
        outcome = run_candidate(
            FakeAdapter("fake-a", value=0), self.source, self.out, source_seconds=2.0
        )
        self.assertEqual(outcome.status, STATUS_FAILED)
        self.assertIn("無音", outcome.reason)
        self.assertIsNone(outcome.output_path)

    def test_length_mismatch_is_failed_as_time_misalignment(self):
        outcome = run_candidate(
            FakeAdapter("fake-a", seconds=1.0), self.source, self.out, source_seconds=2.0
        )
        self.assertEqual(outcome.status, STATUS_FAILED)
        self.assertIn("長さ", outcome.reason)

    def test_length_within_tolerance_is_ok(self):
        adapter = FakeAdapter("fake-a", seconds=2.0)
        outcome = run_candidate(adapter, self.source, self.out, source_seconds=2.02)
        self.assertEqual(outcome.status, STATUS_OK)

    def test_validate_rejects_wrong_sample_rate(self):
        path = self.root / "rate.wav"
        with wave.open(str(path), "wb") as handle:
            handle.setnchannels(2)
            handle.setsampwidth(2)
            handle.setframerate(16000)
            handle.writeframes(b"\x01\x00" * 16000 * 2)
        self.assertIn("サンプルレート", validate_vocal_wav(path, expected_seconds=None))

    def test_validate_rejects_non_wav_file(self):
        path = self.root / "broken.wav"
        path.write_bytes(b"not a wav")
        self.assertIsNotNone(validate_vocal_wav(path, expected_seconds=None))

    def test_selection_defaults_to_mdx_kim_and_follows_env(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(SEPARATOR_ENV, None)
            self.assertEqual(selected_adapter_name(), "mdx-kim")
        with mock.patch.dict(os.environ, {SEPARATOR_ENV: "demucs"}):
            self.assertEqual(selected_adapter_name(), "demucs")

    def test_selection_constants_match_existing_pipeline(self):
        self.assertEqual(SEPARATOR_ENV, preprocessing.SEPARATOR_ENV)
        self.assertEqual(DEFAULT_SEPARATOR, preprocessing.DEFAULT_SEPARATOR)

    def test_adapter_for_known_names_and_rejects_unknown(self):
        self.assertIsInstance(adapter_for("demucs"), DemucsAdapter)
        mdx = adapter_for("mdx-voc")
        self.assertIsInstance(mdx, MdxAdapter)
        self.assertEqual(mdx.method, "mdx-voc")
        with self.assertRaises(ValueError):
            adapter_for("unknown")

    def test_mdx_preflight_reports_missing_weights(self):
        with tempfile.TemporaryDirectory() as weights:
            with mock.patch.dict(os.environ, {WEIGHTS_ENV: weights}):
                reason = MdxAdapter("mdx-kim").preflight()
        self.assertIsNotNone(reason)
        self.assertIn("重みがありません", reason)

    def test_mdx_preflight_rejects_hash_mismatch(self):
        with tempfile.TemporaryDirectory() as weights:
            Path(weights, mdx_separation.MDX_MODEL_FILES["mdx-kim"]).write_bytes(b"wrong")
            with mock.patch.dict(os.environ, {WEIGHTS_ENV: weights}):
                reason = MdxAdapter("mdx-kim").preflight()
        self.assertIsNotNone(reason)
        self.assertIn("SHA-256", reason)

    def test_mdx_missing_weights_is_failed_and_source_kept(self):
        before = self.source.read_bytes()
        with tempfile.TemporaryDirectory() as weights:
            with mock.patch.dict(os.environ, {WEIGHTS_ENV: weights}):
                outcome = run_candidate(
                    MdxAdapter("mdx-kim"), self.source, self.out, source_seconds=2.0
                )
        self.assertEqual(outcome.status, STATUS_FAILED)
        self.assertIsNone(outcome.output_path)
        self.assertEqual(self.source.read_bytes(), before)
        self.assertEqual(list(self.out.iterdir()), [])


if __name__ == "__main__":
    unittest.main()

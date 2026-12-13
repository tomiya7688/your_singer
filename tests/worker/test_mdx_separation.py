import os
import shutil
import tempfile
import unittest
import wave
from pathlib import Path
from unittest import mock

import numpy as np

from your_singer_ml import mdx_separation, preprocessing
from your_singer_ml.mdx_separation import (
    MdxVocalSeparator,
    _istft_channel,
    _stft_channel,
    separate_array,
    separate_wav_streaming,
    weights_path_for,
)


class IdentitySession:
    """入力をそのまま返すテスト用セッション。STFTの往復だけを確かめる。"""

    class _Input:
        name = "input"

    def get_inputs(self):
        return [self._Input()]

    def run(self, _outputs, feed):
        return [feed["input"]]


# {
#   責務: [MdxSeparationTest: MDX-Netの信号処理・区間連結・分離器の選択を確かめる]
#   処理: [恒等セッションで往復と連結を確かめ、分離器の選択を環境変数で確かめる]
# }
class MdxSeparationTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.root = Path(self._tmp.name)
        self.rng = np.random.default_rng(0)

    def tearDown(self):
        self._tmp.cleanup()

    def test_stft_round_trip_is_exact(self):
        x = self.rng.standard_normal(44100 * 2)
        spec = _stft_channel(x)
        y = _istft_channel(spec, len(x))
        self.assertLess(np.max(np.abs(x - y)), 1e-9)

    def test_segmented_matches_single_pass(self):
        mix = self.rng.standard_normal((2, 44100 * 5)) * 0.1
        session = IdentitySession()
        whole = mdx_separation._separate_chunks(session, "input", mix)
        segmented = separate_array(session, "input", mix, seg_sec=2, ov_sec=1)
        self.assertEqual(segmented.shape, mix.shape)
        error = np.max(np.abs(segmented - whole)) / np.max(np.abs(whole))
        self.assertLess(error, 1e-3)

    def test_unknown_model_is_rejected(self):
        with self.assertRaises(ValueError):
            weights_path_for("unknown")
        with self.assertRaises(ValueError):
            MdxVocalSeparator.model_info("unknown")

    def test_model_info_carries_revision_and_sha256(self):
        info = MdxVocalSeparator.model_info("mdx-kim")
        self.assertIn("Kim_Vocal_2.onnx", info["model_id"])
        self.assertEqual(len(info["sha256"]), 64)
        self.assertTrue(info["model_revision"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpegが無い環境では読み書きを確かめない")
    def test_separate_vocals_writes_pcm16_stereo_44k(self):
        source = self.root / "source.wav"
        samples = (self.rng.standard_normal((44100 * 3, 2)) * 1000).astype("<i2")
        with wave.open(str(source), "wb") as handle:
            handle.setnchannels(2)
            handle.setsampwidth(2)
            handle.setframerate(44100)
            handle.writeframes(samples.tobytes())
        output = self.root / "out" / "vocals.wav"
        with mock.patch.object(
            mdx_separation, "_session", return_value=(IdentitySession(), "input")
        ):
            MdxVocalSeparator.separate_vocals(source, output, "mdx-kim")
        with wave.open(str(output), "rb") as handle:
            self.assertEqual(handle.getnchannels(), 2)
            self.assertEqual(handle.getsampwidth(), 2)
            self.assertEqual(handle.getframerate(), 44100)
            self.assertAlmostEqual(handle.getnframes(), 44100 * 3, delta=2)

    def test_selection_defaults_to_demucs(self):
        output = self.root / "vocals.wav"
        with (
            mock.patch.dict(os.environ, {}, clear=False),
            mock.patch.object(preprocessing.DemucsVocalSeparator, "separate_vocals") as demucs,
            mock.patch.object(
                preprocessing.DemucsVocalSeparator,
                "model_info",
                return_value={"model_id": "demucs"},
            ),
        ):
            os.environ[preprocessing.SEPARATOR_ENV] = "demucs"
            info = preprocessing._separate_vocals(self.root / "in.wav", output)
        demucs.assert_called_once()
        self.assertEqual(info["stage_version"], "demucs-v4")
        self.assertIsNone(info["fallback_reason"])

    def test_default_selects_mdx_kim(self):
        # 環境変数が無い時の既定はMDX-Net Kim_Vocal_2。重みが無ければ理由つきでDemucsへ戻す。
        output = self.root / "vocals.wav"
        env = {"YOURSINGER_SEPARATION_WEIGHTS": str(self.root / "empty")}
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(preprocessing.DemucsVocalSeparator, "separate_vocals"),
            mock.patch.object(
                preprocessing.DemucsVocalSeparator,
                "model_info",
                return_value={"model_id": "demucs"},
            ),
        ):
            os.environ.pop(preprocessing.SEPARATOR_ENV, None)
            info = preprocessing._separate_vocals(self.root / "in.wav", output)
        self.assertEqual(preprocessing.DEFAULT_SEPARATOR, "mdx-kim")
        self.assertIn(preprocessing.MDX_MODEL_FILES["mdx-kim"], info["fallback_reason"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpegが必要です")
    def test_streaming_matches_full_length_path(self):
        # 逐次処理の結果は、全長を一度に扱う方式（separate_array）と同じでなければならない。
        # 区間の数が複数になり、端数も含む長さで確かめる（5.3秒、区間2秒・重なり1秒）。
        frames = int(44100 * 5.3)
        mix = self.rng.standard_normal((2, frames)) * 0.1
        source = self.root / "mix.wav"
        pcm = np.clip(mix.T, -1, 1)
        with wave.open(str(source), "wb") as handle:
            handle.setnchannels(2)
            handle.setsampwidth(2)
            handle.setframerate(44100)
            handle.writeframes((pcm * 32767).astype("<i2").tobytes())
        decoded = mdx_separation._read_stereo_44k(source).astype(np.float64)
        expected = separate_array(IdentitySession(), "input", decoded, seg_sec=2, ov_sec=1)
        output = self.root / "vocals.wav"
        separate_wav_streaming(IdentitySession(), "input", source, output, seg_sec=2, ov_sec=1)
        with wave.open(str(output), "rb") as handle:
            self.assertEqual(handle.getnchannels(), 2)
            self.assertEqual(handle.getframerate(), 44100)
            streamed = np.frombuffer(handle.readframes(handle.getnframes()), dtype="<i2")
        streamed = streamed.reshape(-1, 2).T.astype(np.float64) / 32767
        self.assertEqual(streamed.shape, expected.shape)
        # int16への丸めによる誤差（1LSB ≒ 3e-5）だけを許す。
        self.assertLess(np.max(np.abs(streamed - np.clip(expected, -1, 1))), 2 / 32767 + 1e-6)

    def test_missing_mdx_weight_falls_back_with_reason(self):
        output = self.root / "vocals.wav"
        env = {
            preprocessing.SEPARATOR_ENV: "mdx-kim",
            "YOURSINGER_SEPARATION_WEIGHTS": str(self.root / "empty"),
        }
        with (
            mock.patch.dict(os.environ, env),
            mock.patch.object(preprocessing.DemucsVocalSeparator, "separate_vocals") as demucs,
            mock.patch.object(
                preprocessing.DemucsVocalSeparator,
                "model_info",
                return_value={"model_id": "demucs"},
            ),
        ):
            info = preprocessing._separate_vocals(self.root / "in.wav", output)
        demucs.assert_called_once()
        self.assertIn("Kim_Vocal_2.onnx", info["fallback_reason"])

    def test_unknown_separator_name_is_an_error(self):
        with mock.patch.dict(os.environ, {preprocessing.SEPARATOR_ENV: "bogus"}):
            with self.assertRaises(ValueError):
                preprocessing._separate_vocals(self.root / "in.wav", self.root / "out.wav")


if __name__ == "__main__":
    unittest.main()

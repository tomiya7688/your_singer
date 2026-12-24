import array
import io
import unittest
import wave
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import patch

from your_singer_ml import audio_quality


# {
#   責務: [AudioQualityInputTests: 圧縮音声を含む品質解析入力を検証する]
#   処理: [1: WAV以外の入力がFFmpeg変換を経て統計化されることを確認する]
# }
class AudioQualityInputTests(unittest.TestCase):
    # {
    #   責務: [test_mp3_input_is_decoded_to_pcm16_without_temporary_files: MP3入力の変換経路を検証する]
    #   処理: [1: MP3を直接開けない状況を作る 2: FFmpeg標準出力のPCM16 WAVが集計されることを確認する]
    #   戻り値: []
    # }
    def test_mp3_input_is_decoded_to_pcm16_without_temporary_files(self):
        # FFmpegが返す短いPCM16 WAVをメモリ上に作る。
        decoded_audio = io.BytesIO()
        with wave.open(decoded_audio, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(48000)
            wav.writeframes(array.array("h", [1000] * 480).tobytes())

        # 入力側のwave.openは失敗し、変換結果側は成功する状態を再現する。
        open_decoded_audio = wave.open(io.BytesIO(decoded_audio.getvalue()), "rb")
        ffmpeg_result = CompletedProcess(
            args=[], returncode=0, stdout=decoded_audio.getvalue(), stderr=b""
        )
        with (
            patch(
                "your_singer_ml.audio_quality.wave.open",
                side_effect=[wave.Error("not a WAV file"), open_decoded_audio],
            ),
            patch(
                "your_singer_ml.audio_quality.subprocess.run",
                return_value=ffmpeg_result,
            ) as run_ffmpeg,
        ):
            stats = audio_quality.AudioQualityAnalyzer._read_wave_stats(Path("private-input.mp3"))

        self.assertAlmostEqual(stats.duration_sec, 0.01)
        self.assertGreater(stats.rms, 0.0)
        self.assertIn("pipe:1", run_ffmpeg.call_args.args[0])
        self.assertEqual(run_ffmpeg.call_args.kwargs["stdout"], audio_quality.subprocess.PIPE)


if __name__ == "__main__":
    unittest.main()


# {
#   責務: [AudioQualityEnergyRatioTests: 分離後のRMS比を伴奏残存と区別して保存することを合成WAVで確認する]
#   処理: [1: 原音と分離音をPCM16の合成WAVで作る 2: 旧キーを保ったまま残留エネルギー比が別キーに出ることを確認する]
# }
class AudioQualityEnergyRatioTests(unittest.TestCase):
    # {
    #   責務: [test_separated_energy_ratio_is_kept_apart_from_music_residual: 分離音のエネルギー比が伴奏残存として出力されないことを確認する]
    #   処理: [1: 原音の半分の振幅の分離音を作る 2: separated_energy_ratio と旧キー music_leak が同じ値になり、music_residual が無いことを確認する]
    #   戻り値: []
    # }
    def test_separated_energy_ratio_is_kept_apart_from_music_residual(self):
        import tempfile

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            raw = root / "raw.wav"
            separated = root / "separated.wav"
            cleaned = root / "cleaned.wav"
            _write_pcm16_wav(raw, 1000)
            _write_pcm16_wav(separated, 500)
            _write_pcm16_wav(cleaned, 500)
            quality = audio_quality.AudioQualityAnalyzer.analyze(raw, separated, cleaned)

        self.assertAlmostEqual(quality["separated_energy_ratio"], 0.5, places=3)
        self.assertEqual(quality["music_leak"], quality["separated_energy_ratio"])
        self.assertNotIn("music_residual", quality)

    # {
    #   責務: [test_candidate_metrics_leave_music_residual_unmeasured: RMS比から伴奏残存の指標を作らないことを確認する]
    #   処理: [1: 分離音のある品質値を候補指標へ変換する 2: music_residual が未測定(None)で、RMS比が別の score_kind で残ることを確認する]
    #   戻り値: []
    # }
    def test_candidate_metrics_leave_music_residual_unmeasured(self):
        quality = {"music_leak": 0.5, "separated_energy_ratio": 0.5, "overall": 0.7}
        metrics, score_kinds = audio_quality.to_candidate_metrics(quality)
        self.assertIsNone(metrics["music_residual"])
        self.assertIsNone(metrics["artifact"])
        self.assertEqual(metrics["separated_energy_ratio"], 0.5)
        self.assertEqual(score_kinds["separated_energy_ratio"], "separated_rms_ratio")
        self.assertNotIn("music_residual", score_kinds)

    # {
    #   責務: [test_candidate_metrics_without_separation_keep_ratio_unmeasured: 分離を測っていない時はRMS比を0扱いしないことを確認する]
    #   処理: [1: separated_energy_ratio の無い品質値を変換する 2: RMS比が None で残ることを確認する]
    #   戻り値: []
    # }
    def test_candidate_metrics_without_separation_keep_ratio_unmeasured(self):
        metrics, _ = audio_quality.to_candidate_metrics({"music_leak": 0.0, "overall": 0.9})
        self.assertIsNone(metrics["separated_energy_ratio"])


# {
#   責務: [_write_pcm16_wav: 一定振幅のモノラルPCM16 WAVを合成して書く]
#   引数: [path: 保存先, amplitude: 振幅]
#   副作用: [pathへWAVを書き込む]
# }
def _write_pcm16_wav(path: Path, amplitude: int) -> None:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(16000)
        wav.writeframes(array.array("h", [amplitude] * 16000).tobytes())

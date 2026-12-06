import io
import math
import unittest
import wave

import numpy as np

from your_singer_ml import singing_render_check


# {
#   責務: [SingingRenderCheckTests: 歌唱推論の出力WAVを目標F0と照合する測定を、合成音声で検証する]
#   処理: [1: 目標F0どおりの合成音で合格させる 2: ずれた目標・無音・破損入力で不合格にする 3: 測れない項目を合格扱いしない]
#   補足: [実モデルの出力は使わない。OSSの実モデルが入手できないため、合成音で測定器の正しさだけを確認する]
# }
class SingingRenderCheckTests(unittest.TestCase):
    SAMPLE_RATE = 22050
    HOP_SEC = 0.01

    # {
    #   責務: [_tone_wav: 目標F0の時系列に沿う倍音付きの合成WAVを作る]
    #   引数: [f0_hz: フレームごとの目標F0（0は無音）, amplitude: 振幅]
    #   戻り値: [PCM16 WAVのバイト列]
    # }
    def _tone_wav(self, f0_hz, amplitude=0.4):
        samples_per_frame = round(self.SAMPLE_RATE * self.HOP_SEC)
        phase = 0.0
        out = np.zeros(len(f0_hz) * samples_per_frame)
        for index, freq in enumerate(f0_hz):
            start = index * samples_per_frame
            for n in range(samples_per_frame):
                if freq > 0:
                    phase += 2 * math.pi * freq / self.SAMPLE_RATE
                    out[start + n] = amplitude * (math.sin(phase) + 0.5 * math.sin(2 * phase))
                else:
                    phase = 0.0
        pcm = np.clip(out * 32767, -32768, 32767).astype("<i2")
        buffer = io.BytesIO()
        with wave.open(buffer, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(self.SAMPLE_RATE)
            wav.writeframes(pcm.tobytes())
        return buffer.getvalue()

    # {
    #   責務: [_write: バイト列を一時ファイルへ書き、そのパスを返す]
    #   引数: [directory: 一時フォルダ, name: ファイル名, data: 内容]
    #   戻り値: [書いたファイルの絶対パス]
    # }
    def _write(self, directory, name, data):
        path = directory / name
        path.write_bytes(data)
        return str(path)

    # {
    #   責務: [test_matching_target_f0_passes: 目標どおりのF0で追従と非無音の両方が合格になることを確認する]
    #   処理: [1: 220Hzの合成音を作る 2: 同じ目標F0で測る 3: 合格と誤差の小ささを確認する]
    # }
    def test_matching_target_f0_passes(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            target = [220.0] * 200
            path = self._write(Path(tmp), "render.wav", self._tone_wav(target))
            result = singing_render_check.measure_render(path, target, self.HOP_SEC)
        self.assertTrue(result.valid)
        self.assertEqual(result.reasons, [])
        self.assertTrue(result.f0_tracking_passed)
        self.assertGreaterEqual(result.voiced_match_ratio, 0.9)
        self.assertLess(result.median_cent_error, 10.0)
        self.assertTrue(result.nonsilent_passed)

    # {
    #   責務: [test_semitone_offset_fails_tracking: 1半音ずれた目標に対して追従不合格になることを確認する]
    #   処理: [1: 220Hzの音を、目標を233Hz（約100cent上）にして測る 2: 追従不合格と理由を確認する]
    # }
    def test_semitone_offset_fails_tracking(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            rendered = [220.0] * 200
            wrong_target = [233.08] * 200
            path = self._write(Path(tmp), "render.wav", self._tone_wav(rendered))
            result = singing_render_check.measure_render(path, wrong_target, self.HOP_SEC)
        self.assertTrue(result.valid)
        self.assertFalse(result.f0_tracking_passed)
        self.assertIn("f0_tracking_failed", result.reasons)

    # {
    #   責務: [test_silent_render_fails_nonsilence: 無音の出力が非無音の判定で不合格になることを確認する]
    #   処理: [1: 無音WAVを作る 2: 非無音が不合格で、追従も測定できない扱いになることを確認する]
    # }
    def test_silent_render_fails_nonsilence(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            target = [220.0] * 200
            path = self._write(Path(tmp), "silent.wav", self._tone_wav([0.0] * 200))
            result = singing_render_check.measure_render(path, target, self.HOP_SEC)
        self.assertTrue(result.valid)
        self.assertFalse(result.nonsilent_passed)
        self.assertIn("mostly_silent", result.reasons)
        self.assertFalse(result.f0_tracking_passed)

    # {
    #   責務: [test_non_wav_input_is_invalid: WAVでないファイルを不正音声として扱うことを確認する]
    #   処理: [1: 文字列のファイルを作る 2: 無効と理由を確認し、測定値を合格扱いにしないことを見る]
    # }
    def test_non_wav_input_is_invalid(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            path = self._write(Path(tmp), "broken.wav", b"not a wave file")
            result = singing_render_check.measure_render(path, [220.0] * 10, self.HOP_SEC)
        self.assertFalse(result.valid)
        self.assertIn("invalid_wav", result.reasons)
        self.assertFalse(result.f0_tracking_passed)
        self.assertFalse(result.nonsilent_passed)

    # {
    #   責務: [test_sample_rate_mismatch_is_reported: 期待サンプルレートと違う出力を理由つきで不合格にすることを確認する]
    #   処理: [1: 22050Hzの音を44100Hzの期待で測る 2: 形式の理由が付くことを確認する]
    # }
    def test_sample_rate_mismatch_is_reported(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            target = [220.0] * 200
            path = self._write(Path(tmp), "render.wav", self._tone_wav(target))
            result = singing_render_check.measure_render(
                path, target, self.HOP_SEC, expected_sample_rate=44100
            )
        self.assertIn("sample_rate_mismatch", result.reasons)
        self.assertFalse(result.f0_tracking_passed)

    # {
    #   責務: [test_unvoiced_target_is_not_scored: 目標が無声のフレームを追従の分母に入れないことを確認する]
    #   処理: [1: 目標の後半を無声にする 2: 測定対象フレーム数が前半だけになることを確認する]
    # }
    def test_unvoiced_target_is_not_scored(self):
        import tempfile
        from pathlib import Path

        with tempfile.TemporaryDirectory() as tmp:
            target = [220.0] * 100 + [0.0] * 100
            path = self._write(Path(tmp), "render.wav", self._tone_wav([220.0] * 100 + [0.0] * 100))
            result = singing_render_check.measure_render(path, target, self.HOP_SEC)
        self.assertEqual(result.scored_frames, 100)
        self.assertTrue(result.f0_tracking_passed)


if __name__ == "__main__":
    unittest.main()

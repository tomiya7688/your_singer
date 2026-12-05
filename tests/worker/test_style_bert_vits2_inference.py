import json
import subprocess
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from your_singer_ml import style_bert_vits2_inference as inference
from your_singer_ml import style_bert_vits2_inference_entry as entry


# {
#   責務: [FakeTts: 指定の文だけ失敗する偽の推論器(実モデルではない)]
#   フィールド: [failing: 失敗させる文]
# }
class FakeTts:
    # { 責務: [__init__: 失敗させる文を保持する] }
    def __init__(self, failing: str):
        self.failing = failing

    # { 責務: [infer: 短い固定波形を返す] 引数: [text: 文] 戻り値: [rate と波形] }
    def infer(self, text: str, **_):
        import numpy as np

        if text == self.failing:
            raise RuntimeError("synthesis failed")
        return 22050, np.arange(0, 2205, dtype=np.int16)


# {
#   責務: [StyleBertVits2InferenceTests: 読み上げ検証の起動契約と失敗境界を確認する(推論は偽物)]
# }
class StyleBertVits2InferenceTests(unittest.TestCase):
    # { 責務: [setUp: 合成の重みと空の同梱資源を用意する] }
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name).resolve()
        self.trainer, self.model, self.output = root / "bundle", root / "model", root / "run"
        self.model.mkdir()
        self.weights = self.model / "m_e1_s1.safetensors"
        self.weights.write_bytes(b"synthetic")
        self.payload = dict(
            trainer_root=str(self.trainer),
            model_dir=str(self.model),
            weights_path=str(self.weights),
            output_dir=str(self.output),
            sentences=[dict(id="short", text="はい。")],
        )

    # { 責務: [_with_runtime: runtimeの形だけを置き、固定版の照合を差し替える] }
    def _with_runtime(self):
        for relative in ("runtime/python.exe", "style_bert_vits2/constants.py"):
            path = self.trainer / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"synthetic")
        (self.trainer / inference.BERT_DIRECTORY).mkdir(parents=True)
        (self.trainer / inference.PYWORLD_DIRECTORY).mkdir(parents=True)
        check = patch.object(inference.StyleBertVits2Bundle, "validate")
        check.start()
        self.addCleanup(check.stop)

    def test_missing_runtime_is_unavailable_and_creates_nothing(self):
        result = inference.verify_talk_model(self.payload)

        self.assertEqual("runtime_unavailable", result["status"])
        self.assertFalse(self.output.exists())

    def test_runtime_without_pyworld_is_unavailable(self):
        self._with_runtime()
        (self.trainer / inference.PYWORLD_DIRECTORY).rmdir()

        result = inference.verify_talk_model(self.payload)

        self.assertEqual("runtime_unavailable", result["status"])
        self.assertIn("pyworld", result["reason"])

    def test_nonzero_exit_is_failure(self):
        self._with_runtime()
        with patch.object(
            inference, "run_reclaiming", return_value=subprocess.CompletedProcess([], 1)
        ):
            result = inference.verify_talk_model(self.payload)

        self.assertEqual("inference_failed", result["status"])
        self.assertTrue(Path(result["log_path"]).is_file())

    def test_timeout_is_failure(self):
        self._with_runtime()
        with patch.object(inference, "run_reclaiming", side_effect=TimeoutError("timeout")):
            result = inference.verify_talk_model(self.payload)

        self.assertEqual("inference_failed", result["status"])

    def test_report_is_returned_with_isolated_environment(self):
        self._with_runtime()
        seen = {}

        def run(command, **arguments):
            seen.update(arguments, command=command)
            (self.output / "report.json").write_text(
                json.dumps(dict(device="cpu", sentences=[])), encoding="utf-8"
            )
            return subprocess.CompletedProcess(command, 0)

        with patch.object(inference, "run_reclaiming", side_effect=run):
            result = inference.verify_talk_model(self.payload)

        self.assertEqual("completed", result["status"])
        self.assertEqual("1", seen["env"]["HF_HUB_OFFLINE"])
        self.assertTrue(seen["env"]["TEMP"].startswith(str(self.output)))
        self.assertTrue(seen["command"][1].endswith("style_bert_vits2_inference_entry.py"))

    def test_unsafe_sentence_id_and_outside_weights_are_rejected(self):
        for change in (
            dict(sentences=[dict(id="../x", text="a")]),
            dict(sentences=[]),
            dict(weights_path=str(self.model.parent / "other.safetensors")),
        ):
            with self.assertRaises(ValueError):
                inference.verify_talk_model(dict(self.payload, **change))

    def test_each_sentence_records_its_own_result(self):
        self.output.mkdir()
        results = entry.synthesize_all(
            FakeTts("だめ"),
            0,
            [dict(id="a", text="はい"), dict(id="b", text="だめ")],
            self.output,
        )

        self.assertIsNone(results[0]["error"])
        self.assertIsNone(results[1]["file"])
        with wave.open(str(self.output / "a.wav")) as stream:
            self.assertEqual(2205, stream.getnframes())

    def test_non_finite_or_empty_audio_is_not_saved(self):
        import numpy as np

        self.output.mkdir()
        for audio in (np.array([], dtype=np.int16), np.array([np.nan], dtype=np.float32)):
            with self.assertRaises(ValueError):
                entry.write_sample(self.output / "x.wav", 22050, audio)
        self.assertFalse((self.output / "x.wav").exists())

    def test_checkpoint_missing_inference_weights_is_rejected(self):
        expected = ["dec.conv_post.weight", "enc_q.pre.weight"]

        entry.require_complete_weights(expected, ["dec.conv_post.weight", "iteration"])
        with self.assertRaisesRegex(RuntimeError, "dec.conv_post.weight"):
            entry.require_complete_weights(expected, ["enc_q.pre.weight"])

    def test_speaker_is_never_guessed(self):
        self.assertEqual(3, entry.select_speaker({"a": 3}, None))
        with self.assertRaises(ValueError):
            entry.select_speaker({"a": 0, "b": 1}, None)
        with self.assertRaises(ValueError):
            entry.select_speaker({"a": 0}, "b")


if __name__ == "__main__":
    unittest.main()

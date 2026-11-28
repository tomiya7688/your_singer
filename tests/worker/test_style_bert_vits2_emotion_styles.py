import tempfile
import unittest
from pathlib import Path

from your_singer_ml import style_bert_vits2_training
from your_singer_ml.style_bert_vits2_session import StyleBertVits2TrainingSession


# {
#   責務: [StyleBertVits2EmotionStylesTests: 感情別スタイルの指定の検証と、未実装時に無言で無視せず止めることを確認する]
#   処理: [1: 指定の形を検査する 2: 指定付きの学習要求が工程を始める前に失敗することを確認する]
# }
class StyleBertVits2EmotionStylesTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        root = Path(self.temporary.name)
        (root / "job").mkdir()
        (root / "bundle").mkdir()
        self.root = root

    def payload(self, emotion_styles):
        return dict(
            trainer_root=str(self.root / "bundle"),
            dataset_dir=str(self.root / "job"),
            output_dir=str(self.root / "job" / "trainer"),
            model_name="model",
            emotion_styles=emotion_styles,
        )

    def test_absent_or_empty_means_no_emotion_styles(self):
        self.assertEqual(StyleBertVits2TrainingSession(self.payload(None)).emotion_styles, [])
        self.assertEqual(StyleBertVits2TrainingSession(self.payload([])).emotion_styles, [])

    def test_valid_specification_is_kept(self):
        spec = [dict(name="嬉しい", audio_paths=["a.wav"])]
        self.assertEqual(StyleBertVits2TrainingSession(self.payload(spec)).emotion_styles, spec)

    def test_bad_specifications_are_rejected(self):
        bad_values = [
            "x",
            [dict(name="", audio_paths=["a.wav"])],
            [dict(name="嬉しい", audio_paths=[])],
            [dict(name="嬉しい", audio_paths=[""])],
            [
                dict(name="嬉しい", audio_paths=["a.wav"]),
                dict(name="嬉しい", audio_paths=["b.wav"]),
            ],
        ]
        for value in bad_values:
            with self.assertRaises(ValueError):
                StyleBertVits2TrainingSession(self.payload(value))

    def test_training_with_emotion_styles_stops_before_any_stage(self):
        spec = [dict(name="嬉しい", audio_paths=["a.wav"])]
        with self.assertRaises(RuntimeError) as caught:
            style_bert_vits2_training.train_style_bert_vits2(self.payload(spec))
        self.assertIn("実装されていません", str(caught.exception))
        self.assertFalse((self.root / "job" / "trainer").exists())


if __name__ == "__main__":
    unittest.main()

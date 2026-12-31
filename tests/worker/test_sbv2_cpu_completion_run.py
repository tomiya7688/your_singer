import sys
import unittest
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / "tools" / "dev"))

import sbv2_cpu_completion_run as run  # noqa: E402


# {
#   責務: [CompletionRunHelperTests: CPU完走スクリプトの純粋な変換(選択・esd.list・設定・工程引数)を確認する]
#   処理: [1: 入力を固定する 2: 出力の形と失敗境界を確認する]
#   補足: [音声の変換・学習・推論は実行しない(実行結果は別途 artifacts/ の記録で確認する)]
# }
class CompletionRunHelperTests(unittest.TestCase):
    # { 責務: [test_select_indices_is_reproducible_and_filters_by_length: 同じシードは同じ部分集合になり、短すぎる・長すぎる文は除かれる] }
    def test_select_indices_is_reproducible_and_filters_by_length(self):
        texts = [
            "短い",
            "これは十分に長い日本語の文章です。",
            "ちょうどよい長さの文です。",
            "あ" * 40,
            "明日は晴れるでしょう。",
        ]
        first = run.select_indices(texts, 2, 109)
        second = run.select_indices(texts, 2, 109)
        self.assertEqual(first, second)
        self.assertEqual(first, sorted(first))
        self.assertTrue(set(first) <= {1, 2, 4})
        self.assertNotIn(0, first)
        self.assertNotIn(3, first)

    # { 責務: [test_select_indices_returns_all_when_count_exceeds_candidates: 件数が候補数を超える場合は候補を全て返す] }
    def test_select_indices_returns_all_when_count_exceeds_candidates(self):
        texts = ["明日は晴れるでしょう。", "今日は雨が降るでしょう。"]
        self.assertEqual(run.select_indices(texts, 10, 1), [0, 1])

    # { 責務: [test_esd_line_has_the_official_column_order: 公式前処理が読む 音声|話者|言語|文 の順になる] }
    def test_esd_line_has_the_official_column_order(self):
        self.assertEqual(
            run.esd_line("utt000.wav", "spk", "こんにちは。"), "utt000.wav|spk|JP|こんにちは。"
        )

    # { 責務: [test_esd_line_rejects_separator_and_newline: 区切り文字や改行を含む文で行が壊れないよう拒否する] }
    def test_esd_line_rejects_separator_and_newline(self):
        with self.assertRaises(ValueError):
            run.esd_line("a.wav", "spk", "A|B")
        with self.assertRaises(ValueError):
            run.esd_line("a.wav", "spk", "A\nB")

    # { 責務: [test_with_epochs_changes_only_train_epochs: 学習エポックだけを変え、他の設定は変えない] }
    def test_with_epochs_changes_only_train_epochs(self):
        config = {"train": {"epochs": 100, "batch_size": 2}, "model": {"x": 1}}
        updated = run.with_epochs(config, 10)
        self.assertEqual(updated["train"], {"epochs": 10, "batch_size": 2})
        self.assertEqual(updated["model"], {"x": 1})

    # { 責務: [test_with_epochs_rejects_non_positive: 0以下のエポック数を拒否する] }
    def test_with_epochs_rejects_non_positive(self):
        with self.assertRaises(ValueError):
            run.with_epochs({"train": {}}, 0)

    # { 責務: [test_stage_arguments_match_the_worker_session: 工程引数がワーカーの既定(44.1kHz・単一話者の既定・読み誤りで停止)と一致する] }
    def test_stage_arguments_match_the_worker_session(self):
        arguments = run.stage_arguments(Path("/d"), Path("/a"))
        self.assertIn("44100", arguments["resample.py"])
        self.assertEqual(
            arguments["preprocess_text.py"][-3:], ["--yomi_error", "raise", "--correct_path"]
        )
        self.assertEqual(arguments["train_ms.py"][-1], str(Path("/a")))
        self.assertEqual(
            set(arguments),
            {"resample.py", "preprocess_text.py", "bert_gen.py", "style_gen.py", "train_ms.py"},
        )


if __name__ == "__main__":
    unittest.main()

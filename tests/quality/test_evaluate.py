"""評価スクリプトの状態・指標・重複排除・設定 hash の試験(合成素材だけを使う)。"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "quality"))

import build_synthetic_gold as builder
import evaluate
import gold_audio
import metrics

try:
    import numpy
except ImportError:
    numpy = None

FIRST = builder.RECIPE[0][0]


# {
#   "責務": "EvaluateTests: 正解なし・未実行・失敗を区別し、指標と集計が正しいことを確認する",
#   "フィールド": ["folder: 一時フォルダ", "path: 生成した manifest", "manifest: 読み込んだ manifest"]
# }
class EvaluateTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = builder.build(Path(self.folder.name))
        self.manifest = json.loads(self.path.read_text(encoding="utf-8"))

    # {
    #   "責務": "report: manifest を保存し、指定の item の予測で評価する",
    #   "処理": ["保存する", "評価する"],
    #   "引数": ["items: item_id から予測への辞書", "run: 実行設定"],
    #   "戻り値": ["report: 評価の報告"]
    # }
    def report(self, items=None, run=None):
        self.path.write_text(json.dumps(self.manifest), encoding="utf-8")
        predictions = {"schema_version": "1", "run": run or {"model": "a"}, "items": items or {}}
        return evaluate.evaluate(self.path, predictions)

    # {
    #   "責務": "perfect: 正解点と同じ値を持つ予測を作る",
    #   "処理": ["正解の F0 をそのまま予測にする"],
    #   "引数": ["scale: 周波数へ掛ける倍率"],
    #   "戻り値": ["output: 先頭 item の予測"]
    # }
    def perfect(self, scale=1):
        truth = self.manifest["items"][0]["annotations"]["f0"]["value"]
        frames = [
            {**x, "hz": x["hz"] * scale if x["voiced"] else None, "voiced": x["voiced"]}
            for x in truth
        ]
        return {"f0": {"status": "ok", "frames": frames}}

    def test_perfect_prediction_scores_one_and_other_states_are_separate(self):
        report = self.report({FIRST: self.perfect()})
        tasks = report["items"][0]["tasks"]
        self.assertEqual("measured", tasks["f0"]["status"])
        self.assertEqual("missing", tasks["cer"]["status"])
        self.assertEqual("missing", tasks["der"]["status"])
        self.assertEqual("not_run", report["items"][1]["tasks"]["f0"]["status"])
        rates = report["splits"]["gold"]["f0"]["rates"]
        self.assertEqual(1.0, rates["raw_pitch_accuracy"])
        self.assertEqual(0.0, rates["octave_error"])
        self.assertIsNone(report["splits"]["validation"]["f0"]["failure_rate"])

    def test_octave_error_is_counted_and_not_correct(self):
        rates = self.report({FIRST: self.perfect(2)})["splits"]["gold"]["f0"]["rates"]
        self.assertEqual(0.0, rates["raw_pitch_accuracy"])
        self.assertEqual(1.0, rates["octave_error"])
        self.assertEqual(1.0, rates["gross_pitch_error"])

    def test_failed_run_is_kept_as_failure_rate(self):
        report = self.report({FIRST: {"f0": {"status": "failed"}}})
        self.assertEqual(1.0, report["splits"]["gold"]["f0"]["failure_rate"])
        self.assertNotIn("rates", report["splits"]["gold"]["f0"])

    def test_prediction_outside_time_tolerance_is_uncovered(self):
        counts = metrics.f0_counts(
            [{"time": 1.0, "voiced": True, "hz": 220}],
            [{"time": 1.02, "voiced": True, "hz": 220}],
        )
        self.assertEqual((1, 0), (counts["uncovered"], counts["pitch_correct"]))

    def test_character_error_rate_ignores_punctuation_and_width(self):
        self.assertEqual(
            {"errors": 0, "characters": 3}, metrics.character_counts("ＡＢＣ。", "a b c")
        )
        self.assertEqual(
            {"errors": 1, "characters": 5}, metrics.character_counts("こんにちは", "こんにちわ")
        )
        self.manifest["items"][0]["annotations"]["transcript"] = {
            "status": "annotated",
            "source": "synthetic_truth",
            "value": "あいう",
        }
        report = self.report({FIRST: {"transcript": {"status": "ok", "text": "あい"}}})
        self.assertAlmostEqual(1 / 3, report["splits"]["gold"]["cer"]["rates"]["cer"])
        self.assertNotIn("あい", json.dumps(report, ensure_ascii=False))

    def test_derivative_is_scored_but_not_pooled(self):
        copy = json.loads(json.dumps(self.manifest["items"][0]))
        path = Path(self.folder.name) / "copy.wav"
        samples, _ = builder.synthesize(builder.RECIPE[0][1])
        builder.write_wav(path, [x / 2 for x in samples])
        copy["item_id"] = "copy"
        copy["audio"].update(
            path=path.name,
            sha256=gold_audio.sha256_of(path),
            derivation="reencoded",
            derived_from=FIRST,
        )
        self.manifest["items"].append(copy)
        report = self.report({FIRST: self.perfect(), "copy": self.perfect(2)})
        self.assertFalse(report["items"][-1]["pooled"])
        self.assertEqual(1.0, report["splits"]["gold"]["f0"]["rates"]["raw_pitch_accuracy"])

    def test_derivative_listed_first_does_not_drop_the_original(self):
        copy = json.loads(json.dumps(self.manifest["items"][0]))
        copy["item_id"] = "copy"
        copy["audio"].update(derivation="reencoded", derived_from=FIRST)
        self.manifest["items"].insert(0, copy)
        items = self.report()["items"]
        self.assertEqual([False, True], [x["pooled"] for x in items[:2]])

    def test_config_hash_ignores_key_order_and_changes_with_values(self):
        first = self.report(run={"a": 1, "b": 2})["config_hash"]
        self.assertEqual(first, self.report(run={"b": 2, "a": 1})["config_hash"])
        self.assertNotEqual(first, self.report(run={"a": 1, "b": 3})["config_hash"])

    def test_invalid_inputs_are_rejected(self):
        broken = {"f0": {"status": "ok", "frames": [{"time": 1}]}}
        endless = self.perfect(float("inf"))
        for items in ({"unknown": {}}, {FIRST: broken}, {FIRST: {"f0": "ok"}}, {FIRST: endless}):
            with self.assertRaises(ValueError):
                self.report(items)
        output = io.StringIO()
        with contextlib.redirect_stderr(output):
            self.assertEqual(2, evaluate.main([str(self.path), str(self.path) + ".missing"]))

    @unittest.skipIf(numpy is None, "numpy がありません")
    def test_current_f0_baseline_runs_and_repeats_identically(self):
        import baseline_f0

        first = baseline_f0.run_baseline(self.path)
        self.assertEqual(first, baseline_f0.run_baseline(self.path))
        report = evaluate.evaluate(self.path, first)
        self.assertEqual("measured", report["items"][0]["tasks"]["f0"]["status"])
        self.assertIn("transcription", report["run"]["stages_not_run"])

    @unittest.skipIf(numpy is None, "numpy がありません")
    def test_baseline_keeps_going_after_a_broken_wav(self):
        import baseline_f0

        (self.path.parent / self.manifest["items"][0]["audio"]["path"]).write_bytes(b"x" * 64)
        outputs = baseline_f0.run_baseline(self.path)["items"]
        self.assertEqual("failed", outputs[FIRST]["f0"]["status"])
        self.assertEqual("ok", outputs[self.manifest["items"][1]["item_id"]]["f0"]["status"])

    def test_boundary_counts_and_rates_measure_errors_and_invalid_intervals(self):
        import metrics

        gold = [{"start": 0.0, "end": 0.5, "label": "a"}, {"start": 0.5, "end": 1.0, "label": "k"}]
        pred = [
            {"start": 0.01, "end": 0.51, "label": "a"},
            {"start": 0.6, "end": 0.55, "label": "k"},
        ]
        counts = metrics.boundary_counts(gold, pred)
        self.assertEqual(2, counts["matched"])
        self.assertEqual(1, counts["invalid_intervals"])
        self.assertEqual(2, counts["boundary_points"])
        self.assertEqual(2, counts["within_20ms"])
        rates = metrics.boundary_rates(counts)
        self.assertAlmostEqual(10.0, rates["mean_abs_error_ms"], places=4)
        self.assertAlmostEqual(1.0, rates["within_20ms_rate"], places=4)
        self.assertAlmostEqual(0.5, rates["invalid_rate"], places=4)

    def test_diarization_counts_and_rate_handles_label_permutation_and_confusion(self):
        import metrics

        gold = [
            {"start": 0.0, "end": 1.0, "speaker": "A"},
            {"start": 1.0, "end": 2.0, "speaker": "B"},
        ]
        # ラベルが逆転していても1対1対応すれば DER は 0.0
        pred_ok = [
            {"start": 0.0, "end": 1.0, "speaker": "spk1"},
            {"start": 1.0, "end": 2.0, "speaker": "spk0"},
        ]
        counts_ok = metrics.diarization_counts(gold, pred_ok)
        self.assertAlmostEqual(0.0, metrics.diarization_rate(counts_ok)["der"], places=4)

        # 後半の半分が欠落していれば DER = 0.25
        pred_miss = [
            {"start": 0.0, "end": 1.0, "speaker": "spk1"},
            {"start": 1.0, "end": 1.5, "speaker": "spk0"},
        ]
        counts_miss = metrics.diarization_counts(gold, pred_miss)
        self.assertAlmostEqual(0.25, metrics.diarization_rate(counts_miss)["der"], places=4)


if __name__ == "__main__":
    unittest.main()

"""Baseline runner の試験(公開の合成素材と、注入した偽の現行モジュールだけを使う)。"""

import copy
import json
import sys
import tempfile
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools" / "quality"))

import baseline
import build_synthetic_gold as builder

WORKER = ROOT / "src" / "process" / "YourSinger.Process" / "processing" / "ml" / "worker"


# {
#   "責務": "fake_pipeline: 与えた F0 系列を返す偽の現行モジュールを作る",
#   "処理": ["_extract_frame_features の戻り値を固定する"],
#   "引数": ["frames: (時刻秒, 有声, Hz か None) の並び"],
#   "戻り値": ["module: _extract_frame_features を持つ偽のモジュール"]
# }
def fake_pipeline(frames):
    def extract(samples, rate):
        f0 = [{"time_sec": t, "value": hz or 0.0, "confidence": 1.0} for t, _, hz in frames]
        voicing = [{"time_sec": t, "value": 1.0 if v else 0.0} for t, v, _ in frames]
        return f0, [], voicing

    return types.SimpleNamespace(_extract_frame_features=extract)


# {
#   "責務": "BaselineTests: 時刻の対応・欠損・重複・未実行・数値・実行設定 hash を確認する",
#   "フィールド": ["folder: 一時フォルダ", "manifest_path: 生成した合成 manifest", "manifest: 読み込んだ manifest"]
# }
class BaselineTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.manifest_path = builder.build(Path(self.folder.name))
        self.manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))

    # {
    #   "責務": "truth_point: 有声の正解点を1つ作る",
    #   "処理": ["時刻・有声・Hz を持つ辞書を返す"],
    #   "引数": ["time: 時刻秒", "voiced: 有声か None", "hz: Hz か None"],
    #   "戻り値": ["point: 正解の点"]
    # }
    @staticmethod
    def truth_point(time, voiced, hz):
        return {"time": time, "voiced": voiced, "hz": hz}

    # {
    #   "責務": "test_timebase: 許容差内のフレームだけを対応させ、外れは no_frame にする",
    #   "処理": ["10 ms 以内の最も近いフレームを選ぶ", "許容差より遠い点は数えない"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_timebase_matches_nearest_frame_within_tolerance(self):
        frames = [(0.00, True, 440.0), (0.01, True, 440.0), (0.02, False, None)]
        truth = [
            self.truth_point(0.006, True, 440.0),
            self.truth_point(0.5, True, 440.0),
        ]
        counts = baseline.compare_f0(truth, frames)
        self.assertEqual(counts["matched"], 1)
        self.assertEqual(counts["no_frame"], 1)

    # {
    #   "責務": "test_label_missing_is_counted_not_inferred: 有声が不明の正解は欠損として数え、推定しない",
    #   "処理": ["voiced が None の点を label_missing にする", "一致の件数に入れない"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_label_missing_is_counted_not_inferred(self):
        frames = [(0.0, True, 440.0)]
        truth = [self.truth_point(0.0, None, None), self.truth_point(0.0, True, None)]
        counts = baseline.compare_f0(truth, frames)
        self.assertEqual(counts["label_missing"], 2)
        self.assertEqual(counts["matched"], 0)
        metrics = baseline._rates(counts)
        self.assertIsNone(metrics["voicing_accuracy"])

    # {
    #   "責務": "test_unknown_f0_annotation_is_missing: F0 の正解が無い item は測らず missing にする",
    #   "処理": ["status を unknown にした item を評価する", "f0 を missing として記録する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_unknown_f0_annotation_is_missing(self):
        items = copy.deepcopy(self.manifest["items"])
        items[0]["annotations"]["f0"] = {"status": "unknown", "source": None, "value": None}
        results, _ = baseline.evaluate_items(items, self.manifest_path.parent, None, None)
        self.assertEqual(results[items[0]["item_id"]]["f0"]["status"], "missing")

    # {
    #   "責務": "test_duplicate_audio_counted_once: 同じ音声は1回だけ評価し、重複を記録する",
    #   "処理": ["同じ sha256 の2件を渡す", "2件目は duplicate_of を持ち、件数は1件分だけになる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_duplicate_audio_counted_once(self):
        items = copy.deepcopy(self.manifest["items"][:1])
        twin = copy.deepcopy(items[0])
        twin["item_id"] = "twin_copy"
        items.append(twin)
        frames = [
            (p["time"], p["voiced"] is True, p["hz"])
            for p in items[0]["annotations"]["f0"]["value"]
        ]
        results, totals = baseline.evaluate_items(
            items, self.manifest_path.parent, fake_pipeline(frames), None
        )
        self.assertEqual(results["twin_copy"]["duplicate_of"], items[0]["item_id"])
        self.assertEqual(totals["all"]["points"], len(frames))

    # {
    #   "責務": "test_missing_model_is_not_run: 現行モジュールが読めないとき、落とさず not_run にする",
    #   "処理": ["存在しない worker フォルダを指定する", "記録の f0 が not_run で理由を持つことを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_missing_model_is_not_run(self):
        module, error = baseline.load_pipeline(Path(self.folder.name) / "no-such-worker")
        self.assertIsNone(module)
        self.assertIsNotNone(error)
        record, code = baseline.build_record(
            self.manifest_path, True, Path(self.folder.name) / "no-such-worker"
        )
        self.assertEqual(code, 0)
        first = next(iter(record["items"].values()))
        self.assertEqual(first["f0"]["status"], "not_run")

    # {
    #   "責務": "test_numeric_metrics_and_zero_denominator: 完全一致と倍音誤りの数値、分母0の None を確認する",
    #   "処理": ["完全一致で誤りが0になる", "1オクターブ違いで音高誤りが1になる", "有声が無い集計は率を None にする"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_numeric_metrics_and_zero_denominator(self):
        truth = [self.truth_point(0.0, True, 440.0), self.truth_point(0.01, True, 330.0)]
        exact = baseline.compare_f0(truth, [(0.0, True, 440.0), (0.01, True, 330.0)])
        self.assertEqual(baseline._rates(exact)["mean_abs_cents_error"], 0.0)
        self.assertEqual(baseline._rates(exact)["gross_pitch_error_rate"], 0.0)
        octave = baseline.compare_f0(truth, [(0.0, True, 220.0), (0.01, True, 165.0)])
        self.assertEqual(baseline._rates(octave)["gross_pitch_error_rate"], 1.0)
        self.assertAlmostEqual(baseline._rates(octave)["mean_abs_cents_error"], 1200.0, places=3)
        silent = baseline.compare_f0([self.truth_point(0.0, False, None)], [(0.0, False, None)])
        self.assertIsNone(baseline._rates(silent)["voiced_recall"])
        self.assertEqual(baseline._rates(silent)["voicing_accuracy"], 1.0)

    # {
    #   "責務": "test_not_run_sections_are_recorded: CER・DER・境界が未実行として残ることを確認する",
    #   "処理": ["実行した記録の transcript_cer などが not_run で理由を持つ"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_not_run_sections_are_recorded(self):
        record, _ = baseline.build_record(self.manifest_path, True, WORKER)
        for name in ("transcript_cer", "speaker_der", "boundaries"):
            self.assertEqual(record["metrics"][name]["status"], "not_run")
            self.assertTrue(record["metrics"][name]["reason"])

    # {
    #   "責務": "test_config_hash_is_stable_and_sensitive: 同じ設定は同じ hash、閾値の変更は別の hash にする",
    #   "処理": ["同じ入力を2回 hash する", "許容差を変えると hash が変わる"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_config_hash_is_stable_and_sensitive(self):
        config = {"pipeline": baseline.F0_PARAMETERS, "thresholds": {"cents": 50.0}}
        self.assertEqual(baseline.config_hash(config), baseline.config_hash(copy.deepcopy(config)))
        changed = {"pipeline": baseline.F0_PARAMETERS, "thresholds": {"cents": 25.0}}
        self.assertNotEqual(baseline.config_hash(config), baseline.config_hash(changed))

    # {
    #   "責務": "test_real_pipeline_run_is_reproducible: 現行モジュールで2回測った結果が一致する",
    #   "処理": ["同じ合成 manifest を2回測る", "items と metrics が一致することを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_real_pipeline_run_is_reproducible(self):
        first, code = baseline.build_record(self.manifest_path, True, WORKER)
        second, _ = baseline.build_record(self.manifest_path, True, WORKER)
        self.assertEqual(code, 0)
        self.assertEqual(first["items"], second["items"])
        self.assertEqual(first["metrics"], second["metrics"])
        self.assertEqual(first["config_sha256"], second["config_sha256"])

    # {
    #   "責務": "test_failed_manifest_is_not_measured: 検証に失敗した集合は測定せず、metrics を null にする",
    #   "処理": ["item_id を重複させて検証を失敗させる", "metrics が None で終了コードが 1 であることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_failed_manifest_is_not_measured(self):
        broken = copy.deepcopy(self.manifest)
        broken["items"].append(copy.deepcopy(broken["items"][0]))
        path = Path(self.folder.name) / "broken.json"
        path.write_text(json.dumps(broken), encoding="utf-8")
        record, code = baseline.build_record(path, True, WORKER)
        self.assertEqual(code, 1)
        self.assertIsNone(record["metrics"])


if __name__ == "__main__":
    unittest.main()

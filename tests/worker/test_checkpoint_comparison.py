import copy
import json
import math
import tempfile
import unittest
from pathlib import Path

from your_singer_ml import checkpoint_comparison as cc

EXPECTED_KEY = dict(
    eval_set_id="cvja-test-heldout-v1",
    metric_set_version=cc.METRIC_SET_VERSION,
    target="sbv2-cvja-cpu-subset",
)


# {
#   責務: [measures: 合格する文ごとの測定値を作る(テスト用の合成値)]
#   引数: [distance: 参照との距離, overrides: 個別に変える測定値]
#   戻り値: [測定値の辞書]
# }
def measures(distance: float = 0.5, **overrides) -> dict:
    values = dict(
        decodable=True,
        nonfinite_samples=0,
        duration_s=3.0,
        rms_dbfs=-20.0,
        clip_rate=0.0,
        mel_dtw_distance=distance,
        duration_ratio=1.0,
    )
    values.update(overrides)
    return values


# {
#   責務: [candidate: 候補の辞書を作る(既定は比較条件が一致し、文を2つ持つ)]
#   引数: [name: 候補名, distance: 文ごとの距離, **extra: 追加する項目]
#   戻り値: [候補の辞書]
# }
def candidate(name: str, distance: float | None = 0.5, utterance_measures=None, **extra) -> dict:
    if utterance_measures is None:
        utterance_measures = [measures(distance), measures(distance)]
    base = dict(
        name=name,
        key=dict(EXPECTED_KEY),
        load_error=None,
        utterances=[
            dict(index=i, text=f"文{i}", error=None, measures=m)
            for i, m in enumerate(utterance_measures)
        ],
    )
    base.update(extra)
    return base


# {
#   責務: [MetricSetTests: 指標の固定値・ゲート・未計測の扱いを確認する]
#   処理: [1: 合格・不合格の文を判定する 2: 欠損を not_run にし0扱いしないことを確認する]
# }
class GateAndStatusTests(unittest.TestCase):
    # { 責務: [test_passing_candidate_scores_mean_distance: 合格候補の score が文の距離の平均になる] }
    def test_passing_candidate_scores_mean_distance(self):
        result = cc.evaluate_candidate(
            candidate("a", utterance_measures=[measures(0.4), measures(0.6)]), EXPECTED_KEY
        )
        self.assertEqual(result["status"], "eligible")
        self.assertAlmostEqual(result["score"], 0.5)
        self.assertEqual(result["utterance_count"], 2)

    # { 責務: [test_each_gate_rejects: 各ゲートの不合格が rejected になり理由が残る] }
    def test_each_gate_rejects(self):
        cases = {
            "decodable": measures(decodable=False),
            "nan": measures(nonfinite_samples=3),
            "too_long": measures(duration_s=31.0),
            "too_short": measures(duration_s=0.2),
            "silent": measures(rms_dbfs=-60.0),
            "too_loud": measures(rms_dbfs=-3.0),
            "clipping": measures(clip_rate=0.01),
        }
        for label, bad in cases.items():
            with self.subTest(label=label):
                result = cc.evaluate_candidate(
                    candidate("a", utterance_measures=[measures(), bad]), EXPECTED_KEY
                )
                self.assertEqual(result["status"], "rejected")
                self.assertIsNone(result["score"])
                self.assertTrue(result["reasons"])

    # { 責務: [test_missing_metric_is_not_run_not_zero: 距離が欠損なら not_run になり 0 や満点にしない] }
    def test_missing_metric_is_not_run_not_zero(self):
        missing_distance = measures()
        missing_distance["mel_dtw_distance"] = None
        result = cc.evaluate_candidate(
            candidate("a", utterance_measures=[measures(0.1), missing_distance]), EXPECTED_KEY
        )
        self.assertEqual(result["status"], "not_run")
        self.assertIsNone(result["score"])

    # { 責務: [test_absent_gate_field_is_not_run: ゲートの値が無いキーも合格扱いにせず not_run にする] }
    def test_absent_gate_field_is_not_run(self):
        partial = measures()
        del partial["clip_rate"]
        result = cc.evaluate_candidate(candidate("a", utterance_measures=[partial]), EXPECTED_KEY)
        self.assertEqual(result["status"], "not_run")

    # { 責務: [test_no_utterances_is_not_run: 評価文が0件なら not_run にする] }
    def test_no_utterances_is_not_run(self):
        result = cc.evaluate_candidate(candidate("a", utterance_measures=[]), EXPECTED_KEY)
        self.assertEqual(result["status"], "not_run")

    # { 責務: [test_rejection_beats_missing: 不合格の証拠があれば未計測があっても rejected を優先する] }
    def test_rejection_beats_missing(self):
        missing = measures()
        missing["mel_dtw_distance"] = None
        result = cc.evaluate_candidate(
            candidate("a", utterance_measures=[measures(clip_rate=0.5), missing]), EXPECTED_KEY
        )
        self.assertEqual(result["status"], "rejected")

    # { 責務: [test_nan_clip_rate_is_rejected: NaN の測定値は合格にせず、ゲートで不合格にする] }
    def test_nan_clip_rate_is_rejected(self):
        result = cc.evaluate_candidate(
            candidate("a", utterance_measures=[measures(clip_rate=float("nan"))]), EXPECTED_KEY
        )
        self.assertEqual(result["status"], "rejected")


# {
#   責務: [RankingRuleTests: rule-v1 の選定・保留・同点・3候補(1破損)・比較条件の不一致を確認する]
# }
class RankingRuleTests(unittest.TestCase):
    # { 責務: [test_three_candidates_one_broken_selects_best: 3候補・1破損で、破損を理由付きで外して最良を選ぶ] }
    def test_three_candidates_one_broken_selects_best(self):
        broken = candidate("c", load_error="ファイルが壊れています", utterances=[])
        record = cc.rank_candidates(
            [candidate("a", 0.6), candidate("b", 0.9), broken], EXPECTED_KEY
        )
        self.assertEqual(record["selected"], "a")
        self.assertEqual(record["decision"], "selected")
        self.assertEqual(record["ranking"], ["a", "b"])
        rejected = {item["name"]: item for item in record["rejected"]}
        self.assertEqual(rejected["c"]["status"], "broken")
        self.assertTrue(rejected["c"]["reasons"])

    # { 責務: [test_tie_holds_auto_best: 差が許容以内の同点は自動 best を保留し、候補を残す] }
    def test_tie_holds_auto_best(self):
        record = cc.rank_candidates([candidate("a", 0.5), candidate("b", 0.505)], EXPECTED_KEY)
        self.assertIsNone(record["selected"])
        self.assertEqual(record["decision"], "held_tie")
        self.assertEqual(record["ranking"], ["a", "b"])

    # { 責務: [test_tie_boundary_is_inclusive: 差がちょうど許容値なら同点として保留する] }
    def test_tie_boundary_is_inclusive(self):
        record = cc.rank_candidates([candidate("a", 0.5), candidate("b", 0.51)], EXPECTED_KEY)
        self.assertEqual(record["decision"], "held_tie")
        self.assertEqual(record["gap"], 0.01)

    # { 責務: [test_gap_above_tolerance_selects: 許容を超える差なら1位を選ぶ] }
    def test_gap_above_tolerance_selects(self):
        record = cc.rank_candidates([candidate("a", 0.5), candidate("b", 0.52)], EXPECTED_KEY)
        self.assertEqual(record["selected"], "a")
        self.assertEqual(record["decision"], "selected")

    # { 責務: [test_all_not_run_holds: 全候補が測定不能なら何も選ばず保留する] }
    def test_all_not_run_holds(self):
        record = cc.rank_candidates([candidate("a", None), candidate("b", None)], EXPECTED_KEY)
        self.assertIsNone(record["selected"])
        self.assertEqual(record["decision"], "held_not_run")
        self.assertEqual({item["name"] for item in record["not_run"]}, {"a", "b"})

    # { 責務: [test_not_run_blocks_auto_best_even_with_measured_candidate: 1件でも未計測があれば、測れた候補があっても自動 best を保留する] }
    def test_not_run_blocks_auto_best_even_with_measured_candidate(self):
        record = cc.rank_candidates([candidate("a", 0.2), candidate("b", None)], EXPECTED_KEY)
        self.assertIsNone(record["selected"])
        self.assertEqual(record["decision"], "held_not_run")
        self.assertEqual(record["ranking"], ["a"])

    # { 責務: [test_all_rejected_holds_without_selection: 合格0件なら選定せず理由を残す] }
    def test_all_rejected_holds_without_selection(self):
        bad = [measures(clip_rate=0.5)] * 2
        record = cc.rank_candidates(
            [candidate("a", utterance_measures=bad), candidate("b", utterance_measures=bad)],
            EXPECTED_KEY,
        )
        self.assertIsNone(record["selected"])
        self.assertEqual(record["decision"], "held_no_eligible")
        self.assertEqual(len(record["rejected"]), 2)

    # { 責務: [test_single_eligible_is_selected_with_reason: 合格1件は選び、比較対象が1件だと根拠に残す] }
    def test_single_eligible_is_selected_with_reason(self):
        bad = [measures(clip_rate=0.5)] * 2
        record = cc.rank_candidates(
            [candidate("a", 0.7), candidate("b", utterance_measures=bad)], EXPECTED_KEY
        )
        self.assertEqual(record["selected"], "a")
        self.assertEqual(record["decision"], "selected_single")
        self.assertIn("1件", record["decision_reason"])

    # { 責務: [test_different_target_is_incomparable: 異なるターゲットの候補は比べず、理由を残す] }
    def test_different_target_is_incomparable(self):
        other = candidate("x", 0.1)
        other["key"]["target"] = "other-target"
        record = cc.rank_candidates([candidate("a", 0.6), other], EXPECTED_KEY)
        self.assertEqual(record["selected"], "a")
        rejected = {item["name"]: item for item in record["rejected"]}
        self.assertEqual(rejected["x"]["status"], "incomparable")
        self.assertIn("target", rejected["x"]["reasons"][0])

    # { 責務: [test_metric_version_change_is_incomparable: 比較方法の版が違う候補は比べない] }
    def test_metric_version_change_is_incomparable(self):
        old = candidate("old", 0.1)
        old["key"]["metric_set_version"] = "checkpoint-compare-v0"
        record = cc.rank_candidates([candidate("a", 0.6), old], EXPECTED_KEY)
        self.assertEqual(record["selected"], "a")
        self.assertEqual(
            {item["name"]: item["status"] for item in record["rejected"]}["old"], "incomparable"
        )

    # { 責務: [test_order_independent: 候補の入力順が変わっても結果は同じになる] }
    def test_order_independent(self):
        items = [candidate("a", 0.6), candidate("b", 0.9), candidate("c", 0.3)]
        forward = cc.rank_candidates(items, EXPECTED_KEY)
        backward = cc.rank_candidates(list(reversed(items)), EXPECTED_KEY)
        self.assertEqual(forward["selected"], backward["selected"])
        self.assertEqual(forward["ranking"], backward["ranking"])

    # { 責務: [test_input_not_mutated: 判定が入力の候補を書き換えない] }
    def test_input_not_mutated(self):
        items = [candidate("a", 0.6), candidate("b", 0.9)]
        snapshot = copy.deepcopy(items)
        cc.rank_candidates(items, EXPECTED_KEY)
        self.assertEqual(items, snapshot)


# {
#   責務: [RecordTests: 比較結果の保存が上書きせず、指標と規則の版を残すことを確認する]
# }
class RecordTests(unittest.TestCase):
    # { 責務: [setUp: 一時ディレクトリを用意する] }
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()
        self.addCleanup(self._dir.cleanup)
        self.root = Path(self._dir.name)

    # { 責務: [test_record_keeps_versions_and_rejections: 結果に版・候補・不適格の理由が残る] }
    def test_record_keeps_versions_and_rejections(self):
        record = cc.rank_candidates(
            [candidate("a", 0.6), candidate("b", load_error="壊れ", utterances=[])], EXPECTED_KEY
        )
        path = self.root / "comparison.json"
        cc.write_record(path, record)
        loaded = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(loaded["metric_set_version"], cc.METRIC_SET_VERSION)
        self.assertEqual(loaded["rule_version"], cc.RULE_VERSION)
        self.assertEqual(loaded["rejected"][0]["name"], "b")

    # { 責務: [test_write_refuses_overwrite: 既存の比較結果は上書きしない] }
    def test_write_refuses_overwrite(self):
        path = self.root / "comparison.json"
        cc.write_record(path, {"a": 1})
        with self.assertRaises(FileExistsError):
            cc.write_record(path, {"a": 2})
        self.assertEqual(json.loads(path.read_text(encoding="utf-8")), {"a": 1})


# {
#   責務: [DistanceTests: log-mel と DTW の距離が同一音で0、違う音で正の値になることを合成信号で確認する]
# }
class DistanceTests(unittest.TestCase):
    # { 責務: [tone: 合成の正弦波(実音声ではない)を作る] }
    @staticmethod
    def tone(freq: float, seconds: float = 1.0, rate: int = cc.MEL_SAMPLE_RATE, amp: float = 0.3):
        import numpy as np

        t = np.arange(int(seconds * rate)) / rate
        return amp * np.sin(2 * math.pi * freq * t)

    # { 責務: [test_identical_signal_distance_is_zero: 同じ信号の距離は0になる] }
    def test_identical_signal_distance_is_zero(self):
        signal = self.tone(220.0)
        self.assertAlmostEqual(cc.log_mel_distance(signal, signal), 0.0, places=9)

    # { 責務: [test_gain_difference_is_normalized_away: 音量だけ違う同じ信号は距離0になる] }
    def test_gain_difference_is_normalized_away(self):
        signal = self.tone(220.0)
        self.assertAlmostEqual(cc.log_mel_distance(signal, signal * 0.1), 0.0, places=6)

    # { 責務: [test_different_tone_distance_is_positive: 違う音の距離は正の値になる] }
    def test_different_tone_distance_is_positive(self):
        distance = cc.log_mel_distance(self.tone(220.0), self.tone(1760.0))
        self.assertGreater(distance, 0.5)

    # { 責務: [test_time_shift_is_mostly_aligned: 時間がずれた同じ信号はDTWで整列され、違う音より小さい距離になる] }
    def test_time_shift_is_mostly_aligned(self):
        import numpy as np

        base = self.tone(220.0, seconds=1.0)
        shifted = np.concatenate([np.zeros(1600), base])
        shifted_distance = cc.log_mel_distance(base, shifted)
        other_distance = cc.log_mel_distance(base, self.tone(1760.0, seconds=1.0))
        self.assertLess(shifted_distance, other_distance)

    # { 責務: [test_short_signal_is_rejected: 窓長より短い信号は ValueError にする] }
    def test_short_signal_is_rejected(self):
        import numpy as np

        with self.assertRaises(ValueError):
            cc.log_mel(np.zeros(10))

    # { 責務: [test_dtw_rejects_empty: 空のフレーム列は ValueError にする] }
    def test_dtw_rejects_empty(self):
        import numpy as np

        with self.assertRaises(ValueError):
            cc.dtw_normalized_distance(np.zeros((0, 3)), np.zeros((2, 3)))


# {
#   責務: [PersistenceTests: 選定の根拠に checkpoint hash・入力文が残り、ユーザー選択が自動推薦と分けて残ることを確認する]
# }
class PersistenceTests(unittest.TestCase):
    # { 責務: [test_result_keeps_checkpoint_hash_and_input_texts: 候補の判定結果に checkpoint の情報と入力文が残る] }
    def test_result_keeps_checkpoint_hash_and_input_texts(self):
        item = candidate("a", 0.6)
        item["checkpoint"] = dict(file="model.safetensors", sha256_before="ab" * 32)
        record = cc.rank_candidates([item], EXPECTED_KEY)
        result = record["candidates"][0]
        self.assertEqual(result["checkpoint"]["sha256_before"], "ab" * 32)
        self.assertEqual(result["utterance_texts"], ["文0", "文1"])

    # { 責務: [test_user_selection_is_recorded_apart_from_auto: ユーザー選択が自動推薦と別に理由付きで残り、入力の記録は変えない] }
    def test_user_selection_is_recorded_apart_from_auto(self):
        record = cc.rank_candidates([candidate("a", 0.5), candidate("b", 0.505)], EXPECTED_KEY)
        self.assertEqual(record["decision"], "held_tie")
        chosen = cc.apply_user_selection(record, "b", reason="聴いて判断しました")
        self.assertEqual(chosen["user_selection"]["name"], "b")
        self.assertEqual(chosen["user_selection"]["reason"], "聴いて判断しました")
        self.assertIsNone(chosen["user_selection"]["auto_recommendation"])
        self.assertIsNone(chosen["selected"])
        self.assertEqual(chosen["decision"], "held_tie")

    # { 責務: [test_user_selection_keeps_auto_recommendation: 自動推薦があるとき、ユーザー選択はそれと並べて残す] }
    def test_user_selection_keeps_auto_recommendation(self):
        record = cc.rank_candidates([candidate("a", 0.6), candidate("b", 0.9)], EXPECTED_KEY)
        chosen = cc.apply_user_selection(record, "b", reason="差は小さいが別の理由で選びました")
        self.assertEqual(chosen["selected"], "a")
        self.assertEqual(chosen["user_selection"]["auto_recommendation"], "a")
        self.assertEqual(chosen["user_selection"]["name"], "b")

    # { 責務: [test_user_cannot_select_ineligible: 不適格や未計測の候補はユーザー選択でも選べない] }
    def test_user_cannot_select_ineligible(self):
        broken = candidate("c", load_error="壊れ", utterances=[])
        record = cc.rank_candidates([candidate("a", 0.6), broken], EXPECTED_KEY)
        with self.assertRaises(ValueError):
            cc.apply_user_selection(record, "c", reason="試聴")
        with self.assertRaises(ValueError):
            cc.apply_user_selection(record, "missing", reason="試聴")

    # { 責務: [test_user_selection_does_not_mutate_input: ユーザー選択は入力の記録を書き換えず、新しい記録を返す] }
    def test_user_selection_does_not_mutate_input(self):
        record = cc.rank_candidates([candidate("a", 0.6), candidate("b", 0.9)], EXPECTED_KEY)
        snapshot = copy.deepcopy(record)
        cc.apply_user_selection(record, "b", reason="試聴")
        self.assertEqual(record, snapshot)


if __name__ == "__main__":
    unittest.main()

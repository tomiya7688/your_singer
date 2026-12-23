from __future__ import annotations

import unittest

from your_singer_ml.candidate_selection import (
    SELECTION_RULE_VERSION,
    select_for_source,
    select_for_task,
)

# 校正済みとして扱う指標の集合。実素材の校正は未実施のため、テストで明示的に与える。
CALIBRATED = frozenset({"music_residual", "artifact", "speaker_preservation"})


def candidate(candidate_id: str, status: str = "valid", **metrics) -> dict:
    # テスト用の候補。指標はすべて合成値で、実素材の値ではない。
    return {"candidate_id": candidate_id, "status": status, "metrics": metrics}


# {
#   責務: [CandidateSelectionTests: 用途別の候補選択が不適格候補を採用せず、理由を残すことを合成データで確認する]
#   処理: [1: raw勝ち・sep勝ち・音声消失・未校正・低GPUなどを個別に確認する 2: 結果が候補の並び順に依存しないことを確認する]
# }
class CandidateSelectionTests(unittest.TestCase):
    # {
    #   責務: [raw_candidate: 原音候補の合成指標を作る。音楽残存が多く声の歪みは少ない]
    # }
    @staticmethod
    def raw_candidate() -> dict:
        return candidate(
            "raw-0",
            speech_preservation=0.90,
            speaker_preservation=0.90,
            music_residual=0.50,
            artifact=0.10,
        )

    # {
    #   責務: [sep_candidate: 分離候補の合成指標を作る。音楽残存は少ないが声の歪みが増える]
    # }
    @staticmethod
    def sep_candidate() -> dict:
        return candidate(
            "sep-A",
            speech_preservation=0.70,
            speaker_preservation=0.60,
            music_residual=0.10,
            artifact=0.40,
        )

    # {
    #   責務: [test_raw_wins_when_separation_distorts_voice: 声の歪みが大きい分離候補より原音が採用されることを確認する]
    #   処理: [1: 音響学習用途で原音と分離候補を比べる 2: 原音が採用され、比較の余地ありの理由が残らないことを確認する]
    # }
    def test_raw_wins_when_separation_distorts_voice(self):
        result = select_for_task(
            "acoustic_training", [self.raw_candidate(), self.sep_candidate()], CALIBRATED
        )
        self.assertEqual(result["candidate_id"], "raw-0")
        self.assertEqual(result["decision"], "supported")
        self.assertEqual(result["alternative_candidate_ids"], ["sep-A"])

    # {
    #   責務: [test_separated_wins_when_music_residual_dominates: 伴奏残存が多い原音より分離候補が採用されることを確認する]
    #   処理: [1: 話者用途で、原音の音楽残存を大きくした候補を作る 2: 分離候補が採用されることを確認する]
    # }
    def test_separated_wins_when_music_residual_dominates(self):
        raw = candidate(
            "raw-0",
            speech_preservation=0.95,
            speaker_preservation=0.50,
            music_residual=0.95,
            artifact=0.05,
        )
        sep = candidate(
            "sep-A",
            speech_preservation=0.90,
            speaker_preservation=0.85,
            music_residual=0.05,
            artifact=0.20,
        )
        result = select_for_task("speaker", [raw, sep], CALIBRATED)
        self.assertEqual(result["candidate_id"], "sep-A")
        self.assertEqual(result["decision"], "supported")

    # {
    #   責務: [test_speech_loss_candidate_is_never_selected: 声が消えた候補は指標が高くても採用されないことを確認する]
    #   処理: [1: 音声消失の候補に高い伴奏除去指標を与える 2: invalid:speech_loss として除外されることを確認する]
    # }
    def test_speech_loss_candidate_is_never_selected(self):
        lost = candidate(
            "sep-B",
            speech_preservation=0.10,
            speaker_preservation=1.00,
            music_residual=0.00,
            artifact=0.00,
        )
        result = select_for_task("asr", [self.raw_candidate(), lost], CALIBRATED)
        self.assertNotEqual(result["candidate_id"], "sep-B")
        self.assertEqual(result["excluded"]["sep-B"], "invalid:speech_loss")

    # {
    #   責務: [test_invalid_candidate_is_never_selected: 検証で無効になった候補を、指標が良くても採用しないことを確認する]
    #   処理: [1: status invalid の候補に最高の指標を与える 2: 採用先に選ばれず理由 invalid が残ることを確認する]
    # }
    def test_invalid_candidate_is_never_selected(self):
        broken = candidate(
            "sep-C",
            status="invalid",
            speech_preservation=1.0,
            speaker_preservation=1.0,
            music_residual=0.0,
            artifact=0.0,
        )
        broken["invalid_reason"] = "hash_mismatch"
        result = select_for_task("f0", [self.raw_candidate(), broken], CALIBRATED)
        self.assertEqual(result["candidate_id"], "raw-0")
        self.assertEqual(result["excluded"]["sep-C"], "invalid:hash_mismatch")

    # {
    #   責務: [test_uncalibrated_metric_makes_decision_unknown: 未校正の伴奏残存だけで自動採用しないことを確認する]
    #   処理: [1: 校正集合を空にして音響学習用途を選ぶ 2: unknownとuncalibrated理由が残ることを確認する]
    # }
    def test_uncalibrated_metric_makes_decision_unknown(self):
        result = select_for_task(
            "acoustic_training", [self.raw_candidate(), self.sep_candidate()], frozenset()
        )
        self.assertEqual(result["decision"], "unknown")
        self.assertIsNone(result["candidate_id"])
        self.assertIn("no_comparable_candidate", result["reasons"])
        self.assertEqual(result["excluded"]["raw-0"], "uncalibrated:speaker_preservation")

    # {
    #   責務: [test_missing_measurement_is_unknown_not_zero: 測定欠損を0扱いせず、比較不能として扱うことを確認する]
    #   処理: [1: 話者指標を欠く候補を作る 2: unmeasured理由で除外されることを確認する]
    # }
    def test_missing_measurement_is_unknown_not_zero(self):
        missing = candidate("sep-D", speech_preservation=0.95, music_residual=0.0, artifact=0.0)
        result = select_for_task("speaker", [missing], CALIBRATED)
        self.assertEqual(result["decision"], "unknown")
        self.assertEqual(result["excluded"]["sep-D"], "unmeasured:speaker_preservation")

    # {
    #   責務: [test_out_of_range_and_bool_values_are_unknown: 0から1の外や真偽値を指標として受け入れないことを確認する]
    #   処理: [1: 範囲外の値とboolを与える 2: どちらもunknownの理由になることを確認する]
    # }
    def test_out_of_range_and_bool_values_are_unknown(self):
        bad_range = candidate("sep-E", speech_preservation=1.5, speaker_preservation=0.5)
        bad_bool = candidate("sep-F", speech_preservation=True, speaker_preservation=0.5)
        result = select_for_task("speaker", [bad_range, bad_bool], CALIBRATED)
        self.assertEqual(result["decision"], "unknown")
        self.assertEqual(result["excluded"]["sep-E"], "out_of_range:speech_preservation")
        self.assertEqual(result["excluded"]["sep-F"], "out_of_range:speech_preservation")

    # {
    #   責務: [test_budget_limited_candidate_keeps_decision_pending: 低GPUで実行していない候補があると、確定扱いせず理由を残すことを確認する]
    #   処理: [1: not_run の候補を含めて選ぶ 2: needs_comparison と budget_limited が残ることを確認する]
    # }
    def test_budget_limited_candidate_keeps_decision_pending(self):
        not_run = candidate("sep-G", status="not_run")
        result = select_for_task("f0", [self.raw_candidate(), not_run], CALIBRATED)
        self.assertEqual(result["candidate_id"], "raw-0")
        self.assertEqual(result["decision"], "needs_comparison")
        self.assertIn("budget_limited", result["reasons"])
        self.assertIn("unmeasured_candidates_remain", result["reasons"])

    # {
    #   責務: [test_small_margin_needs_comparison: 上位2候補の差が小さいとき、確定せず第2候補を残すことを確認する]
    #   処理: [1: ほぼ同点の2候補を作る 2: needs_comparison と second_best が残ることを確認する]
    # }
    def test_small_margin_needs_comparison(self):
        first = candidate(
            "sep-H", speech_preservation=0.80, speaker_preservation=0.80, music_residual=0.0
        )
        second = candidate(
            "sep-I", speech_preservation=0.80, speaker_preservation=0.79, music_residual=0.0
        )
        result = select_for_task("speaker", [first, second], CALIBRATED)
        self.assertEqual(result["decision"], "needs_comparison")
        self.assertIn("score_margin_small", result["reasons"])
        self.assertEqual(result["second_best_candidate_id"], "sep-I")

    # {
    #   責務: [test_primary_metric_disagreement_needs_comparison: 総合点で勝っても主指標で大きく負ける場合は比較待ちにすることを確認する]
    #   処理: [1: 総合は高いが話者主指標が低い候補と、その逆の候補を作る 2: primary_metric_disagreement が残ることを確認する]
    # }
    def test_primary_metric_disagreement_needs_comparison(self):
        overall_best = candidate(
            "sep-J",
            speech_preservation=1.0,
            speaker_preservation=0.40,
            music_residual=0.0,
            artifact=0.0,
        )
        speaker_best = candidate(
            "sep-K",
            speech_preservation=0.50,
            speaker_preservation=0.75,
            music_residual=1.0,
            artifact=1.0,
        )
        result = select_for_task("speaker", [overall_best, speaker_best], CALIBRATED)
        self.assertEqual(result["decision"], "needs_comparison")
        self.assertIn("primary_metric_disagreement", result["reasons"])

    # {
    #   責務: [test_result_is_independent_of_candidate_order: 候補の保存順が変わっても結果が同じことを確認する]
    #   処理: [1: 同じ候補集合を逆順で選ぶ 2: 採用候補・判定・理由が一致することを確認する]
    # }
    def test_result_is_independent_of_candidate_order(self):
        candidates = [self.raw_candidate(), self.sep_candidate()]
        forward = select_for_task("acoustic_training", candidates, CALIBRATED)
        backward = select_for_task("acoustic_training", list(reversed(candidates)), CALIBRATED)
        self.assertEqual(forward, backward)

    # {
    #   責務: [test_each_task_may_pick_a_different_candidate: 用途ごとに採用候補が異なってよいことを確認する]
    #   処理: [1: 話者とF0で得意な候補が違う集合を作る 2: 用途別に別の候補が採用されることを確認する]
    # }
    def test_each_task_may_pick_a_different_candidate(self):
        speaker_strong = candidate(
            "sep-L",
            speech_preservation=0.60,
            speaker_preservation=0.95,
            music_residual=0.2,
            artifact=0.6,
        )
        f0_strong = candidate(
            "raw-1",
            speech_preservation=0.95,
            speaker_preservation=0.40,
            music_residual=0.9,
            artifact=0.0,
        )
        candidates = [speaker_strong, f0_strong]
        speaker = select_for_task("speaker", candidates, CALIBRATED)
        f0 = select_for_task("f0", candidates, CALIBRATED)
        self.assertEqual(speaker["candidate_id"], "sep-L")
        self.assertEqual(f0["candidate_id"], "raw-1")

    # {
    #   責務: [test_unknown_task_is_rejected: 定義されていない用途を黙って既定扱いしないことを確認する]
    #   処理: [1: 未定義の用途で選ぶ 2: ValueErrorになることを確認する]
    # }
    def test_unknown_task_is_rejected(self):
        with self.assertRaises(ValueError):
            select_for_task("unknown_task", [self.raw_candidate()], CALIBRATED)

    # {
    #   責務: [test_source_selection_keeps_per_task_decisions: 元素材ごとに用途別の判定を保存することを確認する]
    #   処理: [1: 元素材の候補を用途別に選ぶ 2: 元素材IDと規則版、全用途の判定が入ることを確認する]
    # }
    def test_source_selection_keeps_per_task_decisions(self):
        result = select_for_source(
            "src_a",
            [self.raw_candidate(), self.sep_candidate()],
            CALIBRATED,
            tasks=("asr", "acoustic_training"),
        )
        self.assertEqual(result["source_id"], "src_a")
        self.assertEqual(result["rule_version"], SELECTION_RULE_VERSION)
        self.assertEqual(set(result["task_decisions"]), {"asr", "acoustic_training"})
        self.assertEqual(result["task_decisions"]["acoustic_training"]["candidate_id"], "raw-0")

    # {
    #   責務: [test_all_invalid_returns_unknown_with_reasons: 採用できる候補が無いとき、確定せず理由を残すことを確認する]
    #   処理: [1: 全候補を無効にする 2: unknownと no_comparable_candidate が残ることを確認する]
    # }
    def test_all_invalid_returns_unknown_with_reasons(self):
        broken = candidate("raw-0", status="invalid", speech_preservation=1.0)
        broken["invalid_reason"] = "unreadable_wav"
        result = select_for_task("asr", [broken], CALIBRATED)
        self.assertEqual(result["decision"], "unknown")
        self.assertIsNone(result["candidate_id"])
        self.assertIsNone(result["second_best_candidate_id"])
        self.assertEqual(result["reasons"], ["no_comparable_candidate"])
        self.assertEqual(result["excluded"]["raw-0"], "invalid:unreadable_wav")


# {
#   責務: [CandidateVerdictTests: 候補ごとの採用・要確認・代替・除外と理由コード、閾値の分離を合成データで確認する]
#   処理: [1: 勝者・代替・除外・比較待ちの候補別判定を確認する 2: 閾値の上書きと不正値の拒否を確認する 3: 既存キーが残ることを確認する]
# }
class CandidateVerdictTests(unittest.TestCase):
    # {
    #   責務: [test_each_candidate_gets_verdict_and_reason_codes: 候補ごとに判定と理由コードが付くことを確認する]
    #   処理: [1: 勝者・次点・声の消失候補を含む用途判定を作る 2: adopt・alternative・exclude と理由コードを確認する]
    #   戻り値: []
    # }
    def test_each_candidate_gets_verdict_and_reason_codes(self):
        raw = candidate("raw-0", speech_preservation=0.9, music_residual=0.5, artifact=0.1)
        sep = candidate("sep-A", speech_preservation=0.6, music_residual=0.1, artifact=0.4)
        lost = candidate("sep-B", speech_preservation=0.2, music_residual=0.0, artifact=0.0)
        result = select_for_task("asr", [raw, sep, lost], CALIBRATED)
        verdicts = result["candidate_verdicts"]
        self.assertEqual(verdicts["raw-0"]["verdict"], "adopt")
        self.assertEqual(verdicts["raw-0"]["reason_codes"], ["highest_score"])
        self.assertEqual(verdicts["sep-A"]["verdict"], "alternative")
        self.assertEqual(verdicts["sep-B"]["verdict"], "exclude")
        self.assertEqual(verdicts["sep-B"]["reason_codes"], ["invalid:speech_loss"])
        self.assertEqual(list(verdicts), ["raw-0", "sep-A", "sep-B"])

    # {
    #   責務: [test_unmeasured_candidate_is_excluded_not_adopted: 測定欠損の候補が0扱いで採用されないことを確認する]
    #   処理: [1: 伴奏残存を欠損にした候補を作る 2: exclude と unmeasured の理由コードを確認する]
    #   戻り値: []
    # }
    def test_unmeasured_candidate_is_excluded_not_adopted(self):
        measured = candidate("raw-0", speech_preservation=0.9, music_residual=0.5, artifact=0.1)
        missing = candidate("sep-A", speech_preservation=0.95, artifact=0.0, music_residual=None)
        result = select_for_task("asr", [measured, missing], CALIBRATED)
        self.assertEqual(
            result["candidate_verdicts"]["sep-A"],
            {
                "verdict": "exclude",
                "reason_codes": ["unmeasured:music_residual"],
            },
        )
        self.assertEqual(result["candidate_verdicts"]["raw-0"]["verdict"], "review")
        self.assertIn(
            "unmeasured_candidates_remain", result["candidate_verdicts"]["raw-0"]["reason_codes"]
        )

    # {
    #   責務: [test_pending_comparison_marks_valid_candidates_as_review: 比較待ちでは有効候補が要確認になることを確認する]
    #   処理: [1: 僅差の2候補を作る 2: 両方が review になり理由が残ることを確認する]
    #   戻り値: []
    # }
    def test_pending_comparison_marks_valid_candidates_as_review(self):
        first = candidate("raw-0", speech_preservation=0.9, music_residual=0.5, artifact=0.1)
        second = candidate("sep-A", speech_preservation=0.9, music_residual=0.5, artifact=0.12)
        result = select_for_task("f0", [first, second], CALIBRATED)
        self.assertEqual(result["decision"], "needs_comparison")
        for cid in ("raw-0", "sep-A"):
            self.assertEqual(result["candidate_verdicts"][cid]["verdict"], "review")
            self.assertIn("score_margin_small", result["candidate_verdicts"][cid]["reason_codes"])

    # {
    #   責務: [test_unknown_decision_excludes_every_candidate: 比較可能な候補が無い場合に全候補が除外になることを確認する]
    #   処理: [1: 無効な候補だけを用意する 2: 全候補が exclude になり採用候補が無いことを確認する]
    #   戻り値: []
    # }
    def test_unknown_decision_excludes_every_candidate(self):
        broken = candidate("raw-0", status="invalid", speech_preservation=1.0)
        broken["invalid_reason"] = "unreadable_wav"
        result = select_for_task("asr", [broken], CALIBRATED)
        self.assertEqual(result["decision"], "unknown")
        self.assertEqual(
            result["candidate_verdicts"],
            {"raw-0": {"verdict": "exclude", "reason_codes": ["invalid:unreadable_wav"]}},
        )

    # {
    #   責務: [test_thresholds_are_injectable_and_recorded: 閾値を上書きでき、使った値が結果に残ることを確認する]
    #   処理: [1: 声の下限を既定より低く上書きする 2: 候補が採用可能になり thresholds に値が残ることを確認する 3: 既定値の結果は変わらないことを確認する]
    #   戻り値: []
    # }
    def test_thresholds_are_injectable_and_recorded(self):
        weak = candidate("raw-0", speech_preservation=0.4, music_residual=0.1, artifact=0.1)
        default = select_for_task("f0", [weak], CALIBRATED)
        self.assertEqual(default["decision"], "unknown")
        relaxed = select_for_task("f0", [weak], CALIBRATED, {"speech_loss_floor": 0.3})
        self.assertEqual(relaxed["decision"], "supported")
        self.assertEqual(relaxed["thresholds"]["speech_loss_floor"], 0.3)
        self.assertEqual(relaxed["thresholds"]["score_margin"], 0.05)
        self.assertEqual(relaxed["rule_version"], SELECTION_RULE_VERSION)

    # {
    #   責務: [test_invalid_threshold_values_are_rejected: 未知の閾値・負の値・真偽値を拒否することを確認する]
    #   処理: [1: 未知のキー、負の値、bool を与える 2: ValueError になることを確認する]
    #   戻り値: []
    # }
    def test_invalid_threshold_values_are_rejected(self):
        raw = candidate("raw-0", speech_preservation=0.9, music_residual=0.1, artifact=0.1)
        for bad in ({"unknown": 0.1}, {"score_margin": -0.1}, {"primary_gap": True}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                select_for_task("asr", [raw], CALIBRATED, bad)

    # {
    #   責務: [test_source_selection_passes_thresholds_and_verdicts: 元素材単位の選択でも閾値と候補判定が各用途に渡ることを確認する]
    #   処理: [1: 閾値を上書きして元素材単位で選ぶ 2: 各用途の thresholds と candidate_verdicts が含まれることを確認する]
    #   戻り値: []
    # }
    def test_source_selection_passes_thresholds_and_verdicts(self):
        raw = candidate("raw-0", speech_preservation=0.9, music_residual=0.1, artifact=0.1)
        result = select_for_source(
            "source-1", [raw], CALIBRATED, ("asr", "f0"), {"primary_gap": 0.2}
        )
        for task in ("asr", "f0"):
            decision = result["task_decisions"][task]
            self.assertEqual(decision["thresholds"]["primary_gap"], 0.2)
            self.assertEqual(decision["candidate_verdicts"]["raw-0"]["verdict"], "adopt")

    # {
    #   責務: [test_mixed_score_kinds_for_a_metric_are_not_compared: 同じ指標の score_kind が候補間で違えば比較せず unknown にする]
    #   処理: [1: 2候補で speech_preservation の種類を変える 2: unknown と理由コードを確認する 3: 全候補が invalid:score_kind_mismatch で除外されることを確認する]
    # }
    def test_mixed_score_kinds_for_a_metric_are_not_compared(self):
        first = candidate("raw-0", speech_preservation=0.9, music_residual=0.1, artifact=0.1)
        first["score_kinds"] = {"speech_preservation": "asr_logprob_sigmoid"}
        second = candidate("sep-1", speech_preservation=0.5, music_residual=0.1, artifact=0.1)
        second["score_kinds"] = {"speech_preservation": "f0_periodicity"}
        result = select_for_task("asr", [first, second], CALIBRATED)
        self.assertEqual(result["decision"], "unknown")
        self.assertIsNone(result["candidate_id"])
        self.assertIn("score_kind_mismatch", result["reasons"])
        for cid in ("raw-0", "sep-1"):
            verdict = result["candidate_verdicts"][cid]
            self.assertEqual(verdict["verdict"], "exclude")
            self.assertEqual(
                verdict["reason_codes"], ["invalid:score_kind_mismatch:speech_preservation"]
            )

    # {
    #   責務: [test_same_score_kind_is_compared_normally: 同じ score_kind の候補は従来どおり比較する]
    #   処理: [1: 全候補で同じ種類を付ける 2: 採用が従来どおり決まり、混在の理由が出ないことを確認する]
    # }
    def test_same_score_kind_is_compared_normally(self):
        first = candidate("raw-0", speech_preservation=0.9, music_residual=0.1, artifact=0.1)
        second = candidate("sep-1", speech_preservation=0.5, music_residual=0.1, artifact=0.1)
        for item in (first, second):
            item["score_kinds"] = {"speech_preservation": "asr_logprob_sigmoid"}
        result = select_for_task("asr", [first, second], CALIBRATED)
        self.assertEqual(result["candidate_id"], "raw-0")
        self.assertNotIn("score_kind_mismatch", result["reasons"])

    # {
    #   責務: [test_missing_score_kind_keeps_existing_behavior: score_kinds を持たない既存の入力は従来どおり判定する]
    #   処理: [1: score_kinds を付けない候補で判定する 2: 理由に混在が出ないことを確認する]
    # }
    def test_missing_score_kind_keeps_existing_behavior(self):
        result = select_for_task("asr", [candidate("raw-0", speech_preservation=0.9)], CALIBRATED)
        self.assertNotIn("score_kind_mismatch", result["reasons"])


# {
#   責務: [CandidateRevisionAndFallbackTests: モデル版の不一致の除外と、元音に戻す規則を合成データで確認する]
#   処理: [1: 同じ指標でモデル版が違う候補を比較せず unknown にする 2: 元音が比較可能な時だけ fallback_candidate_id に入ることを確認する]
# }
class CandidateRevisionAndFallbackTests(unittest.TestCase):
    # {
    #   責務: [test_model_revision_mismatch_is_not_compared: 同じ指標でモデル版が違えば比較せず unknown にすることを確認する]
    #   処理: [1: 2候補で speech_preservation のモデル版を変える 2: unknown と model_revision_mismatch の理由・除外理由を確認する]
    # }
    def test_model_revision_mismatch_is_not_compared(self):
        first = candidate("raw-0", speech_preservation=0.9, music_residual=0.1, artifact=0.1)
        first["model_revisions"] = {"speech_preservation": "asr-rev-1"}
        second = candidate("sep-1", speech_preservation=0.5, music_residual=0.1, artifact=0.1)
        second["model_revisions"] = {"speech_preservation": "asr-rev-2"}
        result = select_for_task("asr", [first, second], CALIBRATED)
        self.assertEqual(result["decision"], "unknown")
        self.assertIsNone(result["candidate_id"])
        self.assertIn("model_revision_mismatch", result["reasons"])
        self.assertEqual(
            result["excluded"]["raw-0"], "invalid:model_revision_mismatch:speech_preservation"
        )

    # {
    #   責務: [test_same_model_revision_is_compared_normally: モデル版が揃っていれば従来どおり比較することを確認する]
    #   処理: [1: 全候補に同じモデル版を付ける 2: 採用が決まり、モデル版の理由が出ないことを確認する]
    # }
    def test_same_model_revision_is_compared_normally(self):
        first = candidate("raw-0", speech_preservation=0.9, music_residual=0.1, artifact=0.1)
        second = candidate("sep-1", speech_preservation=0.5, music_residual=0.1, artifact=0.1)
        for item in (first, second):
            item["model_revisions"] = {"speech_preservation": "asr-rev-1"}
        result = select_for_task("asr", [first, second], CALIBRATED)
        self.assertEqual(result["candidate_id"], "raw-0")
        self.assertNotIn("model_revision_mismatch", result["reasons"])

    # {
    #   責務: [test_fallback_is_original_when_original_is_comparable: 元音が比較可能なら fallback_candidate_id が元音になることを確認する]
    #   処理: [1: 元音に is_original を付け、判定が比較待ちになる入力を作る 2: fallback_candidate_id が元音IDになることを確認する]
    # }
    def test_fallback_is_original_when_original_is_comparable(self):
        original = candidate("raw-0", speech_preservation=0.9, music_residual=0.5, artifact=0.1)
        original["is_original"] = True
        other = candidate("sep-A", speech_preservation=0.9, music_residual=0.5, artifact=0.12)
        result = select_for_task("f0", [original, other], CALIBRATED)
        self.assertEqual(result["decision"], "needs_comparison")
        self.assertEqual(result["fallback_candidate_id"], "raw-0")

    # {
    #   責務: [test_fallback_is_none_when_original_cannot_be_compared: 元音が比較不能なら fallback を作らないことを確認する]
    #   処理: [1: 元音を無効にした入力を作る 2: unknown で fallback_candidate_id が None になることを確認する]
    # }
    def test_fallback_is_none_when_original_cannot_be_compared(self):
        original = candidate("raw-0", status="invalid", speech_preservation=0.9)
        original["invalid_reason"] = "unreadable_wav"
        original["is_original"] = True
        result = select_for_task("asr", [original], CALIBRATED)
        self.assertEqual(result["decision"], "unknown")
        self.assertIsNone(result["fallback_candidate_id"])


if __name__ == "__main__":
    unittest.main()

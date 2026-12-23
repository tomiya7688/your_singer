"""採用ゲートの試験(合成の報告だけを使い、実素材・実モデルは使わない)。"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "quality"))

import release_gate

SPLITS = ("gold", "validation", "holdout")
POLICY = {
    "min_measured": 5,
    "splits": ["gold", "validation"],
    "margins": {"gross_pitch_error": 0.01, "raw_pitch_accuracy": 0.01, "cer": 0.01},
    "candidate_enabled": True,
}


# {
#   "責務": "task_entry: 指標群1つ分の集計を evaluate.py の形で作る",
#   "処理": ["実測と失敗から failure_rate を作る", "rates を渡された値のまま入れる"],
#   "引数": ["measured: 実測数", "failed: 失敗数", "rates: 指標名から割合の辞書"],
#   "戻り値": ["entry: statuses・failure_rate・rates を持つ辞書"]
# }
def task_entry(measured: int, failed: int = 0, rates: dict | None = None) -> dict:
    attempted = measured + failed
    return {
        "statuses": {"measured": measured, "failed": failed, "missing": 0, "not_run": 0},
        "failure_rate": failed / attempted if attempted else None,
        "counts": {},
        "rates": rates or {},
    }


# {
#   "責務": "report: 3分割すべてを持つ合成の評価報告を作る",
#   "処理": ["識別子を固定する", "分割ごとに f0・cer・der を作る"],
#   "引数": ["f0_rates: 分割名から F0 の割合の辞書", "cer: CER の割合", "measured: 実測数", "failed: 失敗数"],
#   "戻り値": ["report: evaluate.py と同じ形の辞書"]
# }
def report(f0_rates: dict, cer: float = 0.10, measured: int = 10, failed: int = 0) -> dict:
    splits = {}
    for split in SPLITS:
        splits[split] = {
            "f0": task_entry(measured, failed, f0_rates[split]),
            "cer": task_entry(measured, failed, {"cer": cer}),
            "der": task_entry(0),
        }
    return {
        "metric_version": "1",
        "set_id": "synthetic-set",
        "set_version": "1",
        "manifest_sha256": "a" * 64,
        "splits": splits,
    }


# {
#   "責務": "base_rates: 基準の F0 割合を作る",
#   "処理": ["同じ値を3分割に入れる"],
#   "引数": ["gross: 粗い音高誤りの割合"],
#   "戻り値": ["rates: 分割名から F0 割合の辞書"]
# }
def base_rates(gross: float) -> dict:
    row = {"gross_pitch_error": gross, "raw_pitch_accuracy": 0.90}
    return {split: dict(row) for split in SPLITS}


# {
#   "責務": "ReleaseGateTests: 採用・基準維持・判断保留・退行・未検証・入力の不正を確認する",
#   "フィールド": ["baseline: 基準の報告", "candidate: 改善した候補の報告"]
# }
class ReleaseGateTests(unittest.TestCase):
    def setUp(self):
        self.baseline = report(base_rates(0.10))
        self.improved = report(base_rates(0.05), cer=0.05)

    # {
    #   "責務": "test_adopts_when_improved_and_enabled: 全条件を満たし有効化済みなら候補経路を選ぶ",
    #   "処理": ["判定する", "採用と候補経路を確認する", "未確認の領域が残ることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_adopts_when_improved_and_enabled(self):
        result = release_gate.decide(self.baseline, self.improved, POLICY)
        self.assertEqual(result["decision"], "adopt")
        self.assertEqual(result["route"], "candidate")
        self.assertIsNone(result["rollback_to"])
        self.assertIn("speaker_der_jer", result["unmeasured_areas"])

    # {
    #   "責務": "test_adoption_without_enable_keeps_baseline: 改善があっても有効化が無ければ基準を使う",
    #   "処理": ["candidate_enabled を外して判定する", "経路が基準のままか確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_adoption_without_enable_keeps_baseline(self):
        policy = dict(POLICY, candidate_enabled=False)
        result = release_gate.decide(self.baseline, self.improved, policy)
        self.assertEqual(result["decision"], "adopt")
        self.assertEqual(result["route"], "baseline")
        self.assertEqual(result["rollback_to"], "baseline")

    # {
    #   "責務": "test_regression_rolls_back: 粗い音高誤りが増えたら基準へ戻す",
    #   "処理": ["悪化した候補を判定する", "退行と基準経路を確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_regression_rolls_back(self):
        worse = report(base_rates(0.20), cer=0.05)
        result = release_gate.decide(self.baseline, worse, POLICY)
        self.assertEqual(result["decision"], "keep_baseline")
        self.assertEqual(result["route"], "baseline")
        states = {c["state"] for c in result["cells"] if c["metric"] == "gross_pitch_error"}
        self.assertEqual(states, {"regression"})

    # {
    #   "責務": "test_failure_increase_is_regression: 候補の失敗率が増えたら退行にする",
    #   "処理": ["失敗を含む候補を判定する", "退行になることを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_failure_increase_is_regression(self):
        failing = report(base_rates(0.05), cer=0.05, measured=8, failed=2)
        result = release_gate.decide(self.baseline, failing, POLICY)
        self.assertEqual(result["decision"], "keep_baseline")
        self.assertTrue(any("失敗率" in c.get("reason", "") for c in result["cells"]))

    # {
    #   "責務": "test_insufficient_measurement_is_inconclusive: 実測数が足りない項目は改善と言わない",
    #   "処理": ["実測数の少ない候補を判定する", "判断保留で基準を使うことを確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_insufficient_measurement_is_inconclusive(self):
        few = report(base_rates(0.05), cer=0.05, measured=3)
        result = release_gate.decide(self.baseline, few, POLICY)
        self.assertEqual(result["decision"], "inconclusive")
        self.assertEqual(result["route"], "baseline")
        self.assertIn("unverified", {c["state"] for c in result["cells"]})

    # {
    #   "責務": "test_no_improvement_keeps_baseline: 差が許容差内なら改善とせず基準を維持する",
    #   "処理": ["同じ結果の候補を判定する", "維持と理由を確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_no_improvement_keeps_baseline(self):
        same = report(base_rates(0.10), cer=0.10)
        result = release_gate.decide(self.baseline, same, POLICY)
        self.assertEqual(result["decision"], "keep_baseline")
        self.assertEqual(result["route"], "baseline")

    # {
    #   "責務": "test_mismatched_gold_is_rejected: 評価データが違う報告の比較を拒否する",
    #   "処理": ["manifest_sha256 を変えて判定する", "ValueError を確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_mismatched_gold_is_rejected(self):
        other = dict(self.improved, manifest_sha256="b" * 64)
        with self.assertRaises(ValueError):
            release_gate.decide(self.baseline, other, POLICY)

    # {
    #   "責務": "test_invalid_policy_is_rejected: 既定値を補わず、不正な policy を拒否する",
    #   "処理": ["最少数0・未知の指標・負の許容差・真偽値の最少数を試す", "すべて ValueError を確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_invalid_policy_is_rejected(self):
        bad = [
            dict(POLICY, min_measured=0),
            dict(POLICY, min_measured=True),
            dict(POLICY, margins={"der": 0.01}),
            dict(POLICY, margins={"cer": -0.01}),
            dict(POLICY, splits=["unknown"]),
            {"splits": ["gold"], "margins": {"cer": 0.0}},
        ]
        for policy in bad:
            with self.subTest(policy=policy):
                with self.assertRaises(ValueError):
                    release_gate.decide(self.baseline, self.improved, policy)

    # {
    #   "責務": "test_main_reports_exit_codes: CLI が判定結果と不正入力の終了コードを返す",
    #   "処理": ["正しい入力で0を確認する", "壊れたJSONで2を確認する"],
    #   "引数": [],
    #   "戻り値": []
    # }
    def test_main_reports_exit_codes(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            paths = []
            for name, data in (
                ("base", self.baseline),
                ("cand", self.improved),
                ("policy", POLICY),
            ):
                path = root / f"{name}.json"
                path.write_text(json.dumps(data), encoding="utf-8")
                paths.append(str(path))
            with contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(release_gate.main(paths), 0)
            self.assertEqual(json.loads(out.getvalue())["decision"], "adopt")
            broken = root / "broken.json"
            broken.write_text("{", encoding="utf-8")
            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(release_gate.main([str(broken), paths[1], paths[2]]), 2)


if __name__ == "__main__":
    unittest.main()

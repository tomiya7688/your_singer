"""正解付き評価データの検証ツールの試験(合成素材だけを使う)。"""

import contextlib
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "quality"))

import build_synthetic_gold as builder
import gold_audio
import gold_set


# {
#   "責務": "GoldSetTests: 形式・音声の照合・分割の漏れ・近似重複・層の件数の扱いを確認する",
#   "フィールド": ["folder: 一時フォルダ", "path: 生成した manifest", "manifest: 読み込んだ manifest"]
# }
class GoldSetTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = builder.build(Path(self.folder.name))
        self.manifest = json.loads(self.path.read_text(encoding="utf-8"))

    # {
    #   "責務": "report: 現在の manifest を保存して検証する",
    #   "処理": ["保存する", "検証する"],
    #   "引数": ["options: validate へ渡す指定"],
    #   "戻り値": ["report: 検証の報告"]
    # }
    def report(self, **options):
        self.path.write_text(json.dumps(self.manifest), encoding="utf-8")
        return gold_set.validate(self.path, **options)

    # {
    #   "責務": "add_copy: 先頭の素材を加工した別の素材を追加する",
    #   "処理": ["加工して保存する", "指定の分割の item を追加する"],
    #   "引数": ["split: 分割", "derived: 派生元を記録するか", "gain: 音量の倍率", "rate: 保存する標本化周波数"],
    #   "戻り値": ["item: 追加した item"]
    # }
    def add_copy(self, split, derived=False, gain=0.5, rate=builder.RATE):
        samples, _ = builder.synthesize(builder.RECIPE[0][1])
        step = builder.RATE // rate
        path = Path(self.folder.name) / "copy.wav"
        builder.write_wav(path, [x * gain for x in samples[::step]], rate)
        item = json.loads(json.dumps(self.manifest["items"][0]))
        item.update(item_id="copy", source_id="other", session_id="other", split=split)
        item["audio"].update(path=path.name, sha256=gold_audio.sha256_of(path))
        if derived:
            item["audio"].update(derivation="denoised", derived_from="tone_speech_a")
        self.manifest["items"].append(item)
        return item

    # {
    #   "責務": "assert_problem: 指定の文を含む問題が報告されることを確認する",
    #   "処理": ["検証して問題の一覧を調べる"],
    #   "引数": ["text: 含まれるべき文", "options: validate へ渡す指定"],
    #   "戻り値": []
    # }
    def assert_problem(self, text, **options):
        problems = self.report(**options)["problems"]
        self.assertTrue(any(text in x for x in problems), problems)

    def test_synthetic_set_passes_and_is_reproducible(self):
        report = self.report(public_only=True)
        self.assertEqual([], report["problems"])
        self.assertEqual(3, len(report["groups"]))
        self.assertEqual("insufficient_evidence", report["strata"]["overlap"]["status"])
        other = Path(self.folder.name) / "again"
        again = json.loads(builder.build(other).read_text(encoding="utf-8"))
        self.assertEqual(
            [x["audio"]["sha256"] for x in self.manifest["items"][:3]],
            [x["audio"]["sha256"] for x in again["items"]],
        )

    def test_derivative_in_another_split_is_a_leak(self):
        self.add_copy("holdout", derived=True)
        self.assert_problem("複数の分割")

    def test_near_duplicate_without_lineage_is_detected_across_gain_and_rate(self):
        self.add_copy("validation", gain=0.4, rate=4000)
        self.assert_problem("複数の分割")

    def test_lossy_copy_with_unaligned_offset_is_detected(self):
        samples, _ = builder.synthesize(builder.RECIPE[0][1])
        # 低域通過、粗い量子化、フレーム境界に合わない 23 ms の遅れで、非可逆の再符号化を模す。
        smooth = [sum(samples[max(0, i - 2) : i + 1]) / 3 for i in range(len(samples))]
        delayed = [0.0] * round(builder.RATE * 0.023) + [round(x * 127) / 127 for x in smooth]
        item = self.add_copy("validation")
        path = Path(self.folder.name) / item["audio"]["path"]
        builder.write_wav(path, delayed)
        item["audio"].update(
            sha256=gold_audio.sha256_of(path), duration_seconds=len(delayed) / builder.RATE
        )
        self.assert_problem("複数の分割")

    def test_same_split_duplicate_is_one_group_without_problem(self):
        self.add_copy("gold")
        report = self.report()
        self.assertEqual([], report["problems"])
        self.assertIn(["copy", "tone_speech_a"], report["groups"])

    def test_shared_phrase_group_cannot_cross_splits(self):
        for item in self.manifest["items"][:2]:
            item["phrase_group"] = "song_1_phrase_1"
        self.assert_problem("複数の分割")

    def test_zero_hz_for_unvoiced_point_is_rejected(self):
        self.manifest["items"][0]["annotations"]["f0"]["value"][0].update(voiced=False, hz=0)
        self.assert_problem("0 を書きません")

    def test_estimate_cannot_be_ground_truth(self):
        self.manifest["items"][0]["annotations"]["f0"]["source"] = "estimated"
        self.assert_problem("推定結果は正解にできません")

    def test_boundary_beyond_duration_is_rejected(self):
        self.manifest["items"][0]["annotations"]["boundaries"]["value"][-1]["end"] = 99
        self.assert_problem("範囲外")

    def test_changed_audio_is_rejected(self):
        path = Path(self.folder.name) / "tone_speech_a.wav"
        path.write_bytes(path.read_bytes() + b"\0\0")
        self.assert_problem("hash")

    def test_missing_field_and_unknown_field_are_rejected(self):
        del self.manifest["items"][0]["speaker_id"]
        self.manifest["items"][1]["guess"] = 1
        self.assert_problem("speaker_id")
        self.assert_problem("未知の項目")

    def test_private_item_is_rejected_from_public_set_without_leaking_its_path(self):
        self.manifest["items"][0]["visibility"] = "private"
        report = self.report(public_only=True)
        self.assertTrue(any("非公開" in x for x in report["problems"]))
        self.assertFalse(any(".wav" in x for x in report["problems"]))

    def test_exit_code_reflects_the_result(self):
        self.assertEqual(0, self.exit_code(self.path))
        self.manifest["schema_version"] = "9"
        self.path.write_text(json.dumps(self.manifest), encoding="utf-8")
        self.assertEqual(1, self.exit_code(self.path))
        self.assertEqual(2, self.exit_code(Path(f"{self.path}.missing")))

    # {
    #   "責務": "exit_code: 出力を捨ててコマンドの終了コードを得る",
    #   "処理": ["標準出力と標準エラーを退避して main を呼ぶ"],
    #   "引数": ["path: manifest のパス"],
    #   "戻り値": ["code: 終了コード"]
    # }
    def exit_code(self, path):
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            return gold_set.main([str(path)])

    def test_unjudgeable_pair_across_splits_is_not_a_pass(self):
        self.add_copy("holdout", gain=0.0)
        report = self.report()
        self.assertEqual("insufficient_evidence", report["status"])
        self.assertEqual(3, self.exit_code(self.path))

    def test_invalid_policy_and_unknown_top_level_field_are_rejected(self):
        self.manifest.update(policy={"minimum_per_stratum": 0}, note="x")
        self.assert_problem("minimum_per_stratum")
        self.assert_problem("未知の項目 note")

    def test_committed_public_manifest_matches_the_regenerated_set(self):
        fixture = Path(__file__).resolve().parents[1] / "fixtures" / "quality"
        committed = json.loads((fixture / "public-synthetic.manifest.json").read_text("utf-8"))
        self.assertEqual(committed, self.manifest)


if __name__ == "__main__":
    unittest.main()

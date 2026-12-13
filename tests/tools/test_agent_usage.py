from __future__ import annotations

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / "tools" / "dev"))
import agent_usage  # noqa: E402


# {
#   責務: [agent_row: 台帳の実装担当の起動行を作る]
#   処理: [kind=agent の行を指定の種別・モデル・判定で返す]
#   引数: [subagent_type: 種別, model: モデル名, decision: allow または deny]
#   戻り値: [dict: 台帳の1行]
# }
def agent_row(subagent_type: str | None, model: str | None, decision: str = "allow") -> dict:
    return {
        "ts": "2026-12-13T00:00:00+09:00",
        "kind": "agent",
        "decision": decision,
        "subagent_type": subagent_type,
        "model": model,
        "tool": "Agent",
        "file": None,
    }


# {
#   責務: [edit_row: 台帳の編集行を作る]
#   処理: [kind=edit の行を指定の判定で返す]
#   引数: [decision: allow または deny]
#   戻り値: [dict: 台帳の1行]
# }
def edit_row(decision: str) -> dict:
    return {
        "ts": "2026-12-13T00:00:00+09:00",
        "kind": "edit",
        "decision": decision,
        "subagent_type": None,
        "model": None,
        "tool": "Edit",
        "file": "src/example.py",
    }


# {
#   責務: [AgentUsageTests: 台帳の集計・割合・警告・終了コードを確認する]
#   フィールド: [temporary: 一時台帳の置き場所]
# }
class AgentUsageTests(unittest.TestCase):
    # { 責務: [setUp: 一時ディレクトリを作り、後始末を登録する] }
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    # {
    #   責務: [write_ledger: 行一覧を一時台帳としてJSON Linesで書く]
    #   処理: [1行ずつJSONにして書き出し、パスを返す]
    #   引数: [rows: 台帳の行一覧]
    #   戻り値: [Path: 書いた台帳のパス]
    # }
    def write_ledger(self, rows: list[dict]) -> Path:
        path = self.directory / "agent-ledger.jsonl"
        with path.open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        return path

    # {
    #   責務: [run_main: main を実行して終了コードと標準出力を返す]
    #   処理: [標準出力を捕捉して main を呼ぶ]
    #   引数: [argv: main に渡す引数]
    #   戻り値: [tuple[int, str]: (終了コード, 標準出力)]
    # }
    def run_main(self, argv: list[str]) -> tuple[int, str]:
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            code = agent_usage.main(argv)
        return code, output.getvalue()

    # { 責務: [test_share_percent: 割合の計算と合計0の扱いを確認する] }
    def test_share_percent(self):
        self.assertAlmostEqual(agent_usage.share_percent(3, 4), 75.0)
        self.assertEqual(agent_usage.share_percent(0, 0), 0.0)

    # { 責務: [test_counts_by_implementer: 種別ごとの件数と、その他の分類を確認する] }
    def test_counts_by_implementer(self):
        rows = [
            agent_row("implementer", "claude-haiku-5-5"),
            agent_row("implementer", "claude-haiku-5-5"),
            agent_row("implementer-sonnet", "claude-sonnet-4-6"),
            agent_row("implementer-opus", "claude-opus-4-7"),
            agent_row("implementer-opus", None),  # model 不明は その他
            agent_row("Explore", "claude-haiku-5-5"),  # 実装担当以外は その他
            agent_row("implementer", "claude-haiku-5-5", decision="deny"),  # 拒否は数えない
        ]
        counts = agent_usage.count_agents(rows)
        self.assertEqual(counts["implementer"], 2)
        self.assertEqual(counts["implementer-sonnet"], 1)
        self.assertEqual(counts["implementer-opus"], 1)
        self.assertEqual(counts[agent_usage.OTHER], 2)

    # { 責務: [test_edit_denials: kind=edit の拒否だけを数えることを確認する] }
    def test_edit_denials(self):
        rows = [edit_row("deny"), edit_row("deny"), edit_row("allow")]
        self.assertEqual(agent_usage.count_direct_edit_denials(rows), 2)

    # { 責務: [test_within_targets_exits_zero: 目安内なら終了コード0で警告がないことを確認する] }
    def test_within_targets_exits_zero(self):
        rows = [agent_row("implementer", "claude-haiku-5-5") for _ in range(19)]
        rows.append(agent_row("implementer-sonnet", "claude-sonnet-4-6"))
        path = self.write_ledger(rows)
        code, output = self.run_main(["--ledger", str(path)])
        self.assertEqual(code, 0)
        self.assertIn("目安内", output)
        self.assertNotIn("警告", output)

    # { 責務: [test_sonnet_at_limit_is_ok: sonnet が5%ちょうどなら OK で終了コード0になることを確認する] }
    def test_sonnet_at_limit_is_ok(self):
        rows = [agent_row("implementer", "claude-haiku-5-5") for _ in range(19)]
        rows.append(agent_row("implementer-sonnet", "claude-sonnet-4-6"))
        path = self.write_ledger(rows)
        code, output = self.run_main(["--ledger", str(path)])
        self.assertEqual(code, 0)
        self.assertIn("5.0%", output)
        self.assertNotIn("警告", output)

    # { 責務: [test_sonnet_over_target_warns: sonnet が5%を超えると警告して終了コード1になることを確認する] }
    def test_sonnet_over_target_warns(self):
        rows = [agent_row("implementer", "claude-haiku-5-5") for _ in range(94)]
        rows += [agent_row("implementer-sonnet", "claude-sonnet-4-6") for _ in range(6)]
        path = self.write_ledger(rows)
        code, output = self.run_main(["--ledger", str(path)])
        self.assertEqual(code, 1)
        self.assertIn("6.0%", output)
        self.assertIn("警告", output)

    # { 責務: [test_opus_zero_is_ok: opus が0件なら OK で終了コード0になることを確認する] }
    def test_opus_zero_is_ok(self):
        rows = [agent_row("implementer", "claude-haiku-5-5") for _ in range(10)]
        path = self.write_ledger(rows)
        code, output = self.run_main(["--ledger", str(path)])
        self.assertEqual(code, 0)
        self.assertNotIn("警告", output)

    # { 責務: [test_opus_over_target_warns: opus が1件でもあれば警告して終了コード1になることを確認する] }
    def test_opus_over_target_warns(self):
        rows = [agent_row("implementer", "claude-haiku-5-5") for _ in range(9)]
        rows.append(agent_row("implementer-opus", "claude-opus-4-7"))
        path = self.write_ledger(rows)
        code, output = self.run_main(["--ledger", str(path)])
        self.assertEqual(code, 1)
        self.assertIn("10.0%", output)
        self.assertIn("警告", output)

    # { 責務: [test_many_haiku_is_not_a_warning: haiku が多くても警告しないことを確認する] }
    def test_many_haiku_is_not_a_warning(self):
        rows = [agent_row("implementer", "claude-haiku-5-5") for _ in range(10)]
        path = self.write_ledger(rows)
        code, output = self.run_main(["--ledger", str(path)])
        self.assertEqual(code, 0)
        self.assertNotIn("警告", output)

    # { 責務: [test_haiku_zero_percent_is_not_a_warning: haiku が0%でも警告しないことを確認する] }
    def test_haiku_zero_percent_is_not_a_warning(self):
        self.assertEqual(agent_usage.judge("haiku", 0.0), "OK")
        self.assertEqual(agent_usage.judge("haiku", 100.0), "OK")

    # { 責務: [test_missing_ledger: 台帳がないとき案内して終了コード0になることを確認する] }
    def test_missing_ledger(self):
        path = self.directory / "missing.jsonl"
        code, output = self.run_main(["--ledger", str(path)])
        self.assertEqual(code, 0)
        self.assertIn("台帳がありません", output)

    # { 責務: [test_edit_denial_is_reported: 直接編集の拒否件数が表示されることを確認する] }
    def test_edit_denial_is_reported(self):
        rows = [agent_row("implementer", "claude-haiku-5-5"), edit_row("deny")]
        path = self.write_ledger(rows)
        code, output = self.run_main(["--ledger", str(path)])
        self.assertEqual(code, 0)
        self.assertIn("主担当の直接編集（拒否）: 1件", output)

    # { 責務: [test_environment_variable: 環境変数で台帳を指定できることを確認する] }
    def test_environment_variable(self):
        rows = [agent_row("implementer-opus", "claude-opus-4-7")]
        path = self.write_ledger(rows)
        with patch.dict(os.environ, {agent_usage.LEDGER_ENV: str(path)}):
            code, output = self.run_main([])
        self.assertEqual(code, 1)
        self.assertIn("implementer-opus", output)

    # { 責務: [test_broken_lines_are_skipped: 壊れた行を飛ばして数えることを確認する] }
    def test_broken_lines_are_skipped(self):
        path = self.directory / "broken.jsonl"
        good = json.dumps(agent_row("implementer", "claude-haiku-5-5"))
        path.write_text(good + "\nnot json\n\n", encoding="utf-8")
        code, output = self.run_main(["--ledger", str(path)])
        self.assertEqual(code, 0)
        self.assertIn("読めなかった台帳の行: 1件", output)


if __name__ == "__main__":
    unittest.main()

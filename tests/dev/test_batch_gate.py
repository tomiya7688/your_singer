"""バッチ計画の検査(delegate_impl フック)と計画 CLI(tools/dev/batch_plan.py)の単体テスト。

実行: python3 -I -m unittest discover -s tests/dev -p 'test_batch_gate.py'
計画と台帳は一時フォルダに作り、環境変数 YOURSINGER_BATCH_PLAN / YOURSINGER_AGENT_LEDGER で差し替える。
"""

import contextlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..")
HOOK_PATH = os.path.join(ROOT, ".claude", "hooks", "delegate_impl.py")
CLI_PATH = os.path.join(ROOT, "tools", "dev", "batch_plan.py")


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hook = load_module("delegate_impl", HOOK_PATH)
cli = load_module("batch_plan", CLI_PATH)


def write_json(path, data):
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False)


def write_plan(path, batch_id, units, reason=""):
    write_json(path, {"batch_id": batch_id, "units": units, "under_eight_reason": reason})


def units(count):
    return [{"issue": 100 + i, "branch": f"feat/issue-{100 + i}"} for i in range(count)]


def ledger_row(batch_id, decision="allow", subagent_type="implementer", kind="agent"):
    # 台帳の1行(バッチ付きの Agent 起動の記録)を作る
    return {
        "kind": kind,
        "decision": decision,
        "subagent_type": subagent_type,
        "model": "haiku",
        "batch_id": batch_id,
    }


class BatchGateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.plan = os.path.join(self._tmp.name, "batch-plan.json")
        self.ledger = os.path.join(self._tmp.name, "agent-ledger.jsonl")
        patcher = mock.patch.dict(
            os.environ,
            {"YOURSINGER_BATCH_PLAN": self.plan, "YOURSINGER_AGENT_LEDGER": self.ledger},
        )
        patcher.start()
        self.addCleanup(patcher.stop)
        os.environ.pop("CLAUDE_ALLOW_OPUS", None)

    def ledger_rows(self, rows):
        with open(self.ledger, "w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")

    def call(self, subagent_type="implementer", model="haiku", background=True):
        tool_input = {"subagent_type": subagent_type, "description": "d", "prompt": "p"}
        if model is not None:
            tool_input["model"] = model
        if background is not None:
            tool_input["run_in_background"] = background
        return hook.check_agent({"cwd": self._tmp.name}, tool_input)


class HookGateTest(BatchGateTest):
    # (a) 計画ファイルが無い時はバックグラウンド起動を拒否する
    def test_missing_plan_denies_background_implementer(self):
        self.assertFalse(os.path.exists(self.plan))
        reason = self.call()
        self.assertIsNotNone(reason)
        self.assertIn("バッチ計画ファイルがありません", reason)

    def test_foreground_call_is_not_gated(self):
        # run_in_background が無い・false の起動は、計画の検査の対象外
        self.assertIsNone(self.call(background=None))
        self.assertIsNone(self.call(background=False))

    def test_string_true_is_gated(self):
        self.assertIsNotNone(self.call(background="true"))

    def test_non_implementer_is_not_gated(self):
        # 実装担当の型でなければ、計画が無くても件数の検査はしない
        self.assertIsNone(self.call(subagent_type="general-purpose", model="haiku"))

    # (b) 8件未満で理由が空なら拒否し、理由があれば通す
    def test_under_eight_without_reason_is_denied(self):
        write_plan(self.plan, "b1", units(3), reason="  ")
        reason = self.call()
        self.assertIsNotNone(reason)
        self.assertIn("8件未満", reason)
        self.assertIn("under_eight_reason", reason)

    def test_under_eight_with_reason_is_allowed(self):
        write_plan(self.plan, "b1", units(3), reason="依存関係がありほかは並べられない")
        self.assertIsNone(self.call())

    def test_eight_units_do_not_need_reason(self):
        write_plan(self.plan, "b1", units(8), reason="")
        self.assertIsNone(self.call())

    # (c) 起動数が units の件数に達したら拒否する
    def test_launches_stop_at_unit_count(self):
        write_plan(self.plan, "b1", units(8))
        self.ledger_rows([ledger_row("b1") for _ in range(7)])
        self.assertIsNone(self.call())
        self.ledger_rows([ledger_row("b1") for _ in range(8)])
        reason = self.call()
        self.assertIsNotNone(reason)
        self.assertIn("8件", reason)

    def test_denied_rows_are_not_counted(self):
        write_plan(self.plan, "b1", units(8))
        self.ledger_rows([ledger_row("b1", decision="deny") for _ in range(20)])
        self.assertIsNone(self.call())

    def test_other_batch_rows_are_not_counted(self):
        # 前のバッチの記録は、新しいバッチの件数に入らない
        write_plan(self.plan, "b2", units(8))
        self.ledger_rows([ledger_row("b1") for _ in range(30)])
        self.assertIsNone(self.call())

    def test_legacy_rows_without_batch_id_are_readable(self):
        # batch_id を持たない既存の記録も読め、件数には入らない
        write_plan(self.plan, "b1", units(8))
        legacy = {"kind": "agent", "decision": "allow", "subagent_type": "implementer"}
        with open(self.ledger, "w", encoding="utf-8") as handle:
            handle.write(json.dumps(legacy) + "\n")
            handle.write("not json\n")
            handle.write(json.dumps(ledger_row("b1")) + "\n")
        self.assertIsNone(self.call())

    # (d) 計画が壊れている時と台帳が読めない時は拒否する
    def test_broken_plan_is_denied(self):
        with open(self.plan, "w", encoding="utf-8") as handle:
            handle.write("{ broken")
        self.assertIn("読めないか、形式が正しくありません", self.call())

    def test_plan_without_batch_id_is_denied(self):
        write_json(self.plan, {"units": units(8), "under_eight_reason": ""})
        self.assertIn("形式が正しくありません", self.call())

    def test_unreadable_ledger_is_denied(self):
        write_plan(self.plan, "b1", units(8))
        os.makedirs(self.ledger)
        self.assertIn("台帳を読めない", self.call())

    # (e) 台帳の記録にバッチの識別子が入る
    def test_ledger_records_batch_id_for_gated_call(self):
        write_plan(self.plan, "b1", units(8))
        tool_input = {"subagent_type": "implementer", "model": "haiku", "run_in_background": True}
        self.assertEqual(hook.gated_batch_id(tool_input), "b1")
        hook.record_ledger("agent", "allow", "Agent", tool_input, batch_id="b1")
        with open(self.ledger, encoding="utf-8") as handle:
            row = json.loads(handle.readline())
        self.assertEqual(row["batch_id"], "b1")

    def test_gated_batch_id_is_none_for_foreground_or_missing_plan(self):
        tool_input = {"subagent_type": "implementer", "model": "haiku"}
        self.assertIsNone(hook.gated_batch_id(tool_input))
        tool_input["run_in_background"] = True
        self.assertIsNone(hook.gated_batch_id(tool_input))


class BatchPlanCliTest(BatchGateTest):
    def run_cli(self, *argv):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(list(argv))
        return code, out.getvalue()

    def test_init_creates_and_appends_units(self):
        code, _ = self.run_cli("init", "--batch-id", "b1", "--issue", "10", "--branch", "feat/a")
        self.assertEqual(code, 0)
        code, _ = self.run_cli("init", "--batch-id", "b1", "--issue", "11", "--branch", "feat/b")
        self.assertEqual(code, 0)
        with open(self.plan, encoding="utf-8") as handle:
            plan = json.load(handle)
        self.assertEqual(plan["batch_id"], "b1")
        self.assertEqual([u["issue"] for u in plan["units"]], [10, 11])
        self.assertEqual(plan["units"][1]["branch"], "feat/b")

    def test_init_rejects_other_batch_and_duplicate_issue(self):
        self.run_cli("init", "--batch-id", "b1", "--issue", "10", "--branch", "feat/a")
        code, _ = self.run_cli("init", "--batch-id", "b2", "--issue", "11", "--branch", "feat/b")
        self.assertEqual(code, 1)
        code, _ = self.run_cli("init", "--batch-id", "b1", "--issue", "10", "--branch", "feat/a")
        self.assertEqual(code, 1)

    def test_init_sets_under_eight_reason(self):
        self.run_cli(
            "init",
            "--batch-id",
            "b1",
            "--issue",
            "10",
            "--branch",
            "feat/a",
            "--under-eight-reason",
            "単位が3件だけ",
        )
        with open(self.plan, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["under_eight_reason"], "単位が3件だけ")

    def test_reset_switches_to_empty_batch(self):
        write_plan(self.plan, "b1", units(8))
        code, _ = self.run_cli("reset", "--batch-id", "b2")
        self.assertEqual(code, 0)
        with open(self.plan, encoding="utf-8") as handle:
            plan = json.load(handle)
        self.assertEqual(plan, {"batch_id": "b2", "units": [], "under_eight_reason": ""})

    def test_show_reports_started_count(self):
        self.run_cli("reset", "--batch-id", "b1")
        self.run_cli("init", "--batch-id", "b1", "--issue", "10", "--branch", "feat/a")
        self.ledger_rows([ledger_row("b1"), ledger_row("b1", decision="deny")])
        code, out = self.run_cli("show")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)["started"], 1)

    def test_show_without_plan_fails(self):
        code, _ = self.run_cli("show")
        self.assertEqual(code, 1)

    def test_cli_plan_is_accepted_by_hook(self):
        # CLI で作った計画を、フックが同じ形式として読めること
        self.run_cli("reset", "--batch-id", "b1", "--under-eight-reason", "3件のみ")
        self.run_cli("init", "--batch-id", "b1", "--issue", "10", "--branch", "feat/a")
        self.assertIsNone(self.call())


if __name__ == "__main__":
    unittest.main()

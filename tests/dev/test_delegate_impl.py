"""delegate_impl フックの利用割合の上限(拒否)を確かめる単体テスト。

実行: python3 -I -m unittest discover -s tests/dev -p 'test_delegate_impl.py'
台帳は一時フォルダに作り、環境変数 YOURSINGER_AGENT_LEDGER で差し替える。
"""

import importlib.util
import json
import os
import tempfile
import unittest
from unittest import mock

HOOK_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "..", "..", ".claude", "hooks", "delegate_impl.py"
)


def load_hook():
    spec = importlib.util.spec_from_file_location("delegate_impl", HOOK_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


hook = load_hook()


def agent_row(subagent_type, decision="allow"):
    # 台帳の1行(Agent 呼び出しの記録)を作る
    return {"kind": "agent", "decision": decision, "subagent_type": subagent_type, "model": None}


def write_ledger(path, rows):
    with open(path, "w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


class AgentUsageGateTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.ledger = os.path.join(self._tmp.name, "agent-ledger.jsonl")
        env = {"YOURSINGER_AGENT_LEDGER": self.ledger}
        patcher = mock.patch.dict(os.environ, env)
        patcher.start()
        self.addCleanup(patcher.stop)
        # 利用者の環境変数が混ざらないよう、opus の許可は既定(未設定)にそろえる
        os.environ.pop("CLAUDE_ALLOW_OPUS", None)

    def call(self, subagent_type, model=None):
        tool_input = {"subagent_type": subagent_type, "description": "d", "prompt": "p"}
        if model is not None:
            tool_input["model"] = model
        return hook.check_agent({"cwd": self._tmp.name}, tool_input)

    def ledger_with(self, haiku, sonnet, opus=0):
        rows = [agent_row("implementer") for _ in range(haiku)]
        rows += [agent_row("implementer-sonnet") for _ in range(sonnet)]
        rows += [agent_row("implementer-opus") for _ in range(opus)]
        write_ledger(self.ledger, rows)

    # (a) sonnet は 5% を超える時に拒否し、以下なら通す
    def test_sonnet_denied_when_over_five_percent(self):
        # 0件・haiku 18件: (0+1)/(18+1)=5.26% > 5% なので拒否
        self.ledger_with(haiku=18, sonnet=0)
        reason = self.call("implementer-sonnet", "sonnet")
        self.assertIsNotNone(reason)
        self.assertIn("5%", reason)
        self.assertIn("implementer（haiku）", reason)

    def test_sonnet_allowed_at_exact_five_percent(self):
        # 0件・haiku 19件: (0+1)/(19+1)=5.00% は上限以下なので通す
        self.ledger_with(haiku=19, sonnet=0)
        self.assertIsNone(self.call("implementer-sonnet", "sonnet"))

    def test_sonnet_boundary_with_existing_sonnet(self):
        # sonnet 1件・haiku 37件: (1+1)/(38+1)=5.13% で拒否
        self.ledger_with(haiku=37, sonnet=1)
        self.assertIsNotNone(self.call("implementer-sonnet", "sonnet"))
        # sonnet 1件・haiku 38件: (1+1)/(39+1)=5.00% で通す
        self.ledger_with(haiku=38, sonnet=1)
        self.assertIsNone(self.call("implementer-sonnet", "sonnet"))

    def test_sonnet_denied_when_model_omitted(self):
        # model を省略しても割合の上限を迂回できない
        self.ledger_with(haiku=10, sonnet=0)
        self.assertIsNotNone(self.call("implementer-sonnet"))

    def test_deny_and_edit_rows_are_not_counted(self):
        # decision=deny の行と kind=edit の行は件数に入らない
        rows = [agent_row("implementer", "deny") for _ in range(50)]
        rows += [agent_row("implementer") for _ in range(19)]
        rows += [{"kind": "edit", "decision": "allow", "subagent_type": "implementer-sonnet"}]
        write_ledger(self.ledger, rows)
        self.assertIsNone(self.call("implementer-sonnet", "sonnet"))

    # (b) opus は既定で拒否し、CLAUDE_ALLOW_OPUS=1 で通す
    def test_opus_denied_by_default(self):
        self.ledger_with(haiku=0, sonnet=0)
        reason = self.call("implementer-opus", "opus")
        self.assertIsNotNone(reason)
        self.assertIn("0%", reason)
        self.assertIn("implementer（haiku）", reason)

    def test_opus_denied_when_model_omitted(self):
        self.ledger_with(haiku=0, sonnet=0)
        self.assertIsNotNone(self.call("implementer-opus"))

    def test_opus_allowed_with_env(self):
        self.ledger_with(haiku=0, sonnet=0)
        with mock.patch.dict(os.environ, {"CLAUDE_ALLOW_OPUS": "1"}):
            self.assertIsNone(self.call("implementer-opus", "opus"))

    def test_opus_env_other_than_one_is_denied(self):
        self.ledger_with(haiku=0, sonnet=0)
        with mock.patch.dict(os.environ, {"CLAUDE_ALLOW_OPUS": "0"}):
            self.assertIsNotNone(self.call("implementer-opus", "opus"))

    # (c) haiku は件数に関係なく通す
    def test_haiku_allowed_regardless_of_counts(self):
        self.ledger_with(haiku=0, sonnet=100, opus=5)
        self.assertIsNone(self.call("implementer", "haiku"))
        self.ledger_with(haiku=200, sonnet=0)
        self.assertIsNone(self.call("implementer", "haiku"))

    # (d) 台帳が無い・読めない時は落ちずに判定する
    def test_missing_ledger_does_not_raise(self):
        # 台帳が無ければ件数 0 として扱う: haiku は通り、sonnet は 0件のため拒否される
        self.assertFalse(os.path.exists(self.ledger))
        self.assertIsNone(self.call("implementer", "haiku"))
        self.assertIsNotNone(self.call("implementer-sonnet", "sonnet"))

    def test_unreadable_ledger_passes(self):
        # 台帳が読めない(フォルダになっている)時は従来どおり通す
        os.makedirs(self.ledger)
        self.assertIsNone(self.call("implementer-sonnet", "sonnet"))
        self.assertIsNone(self.call("implementer", "haiku"))

    def test_broken_lines_are_skipped(self):
        # 壊れた行と辞書でない行は飛ばし、正しい行だけを数える
        with open(self.ledger, "w", encoding="utf-8") as handle:
            handle.write("not json\n\n[1, 2]\n")
            for _ in range(19):
                handle.write(json.dumps(agent_row("implementer")) + "\n")
        self.assertIsNone(self.call("implementer-sonnet", "sonnet"))

    def test_model_mismatch_still_denied(self):
        # 既存の規則: 実装担当の型と model の対応は変えない
        self.ledger_with(haiku=0, sonnet=0)
        self.assertIsNotNone(self.call("implementer", "sonnet"))


if __name__ == "__main__":
    unittest.main()

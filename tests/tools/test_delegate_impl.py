from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

REPOSITORY = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPOSITORY / ".claude" / "hooks"))
import delegate_impl  # noqa: E402


# {
#   責務: [check_agent_model: 実装担当の型と model の組み合わせに対する check_agent の結果を返す]
#   処理: [定義ファイルの探索を無効にして check_agent を呼ぶ]
#   引数: [subagent_type: 型名, model: モデル名または None]
#   戻り値: [str | None: 拒否理由、通す場合は None]
# }
def check_agent_model(subagent_type: str | None, model: str | None) -> str | None:
    tool_input: dict = {"prompt": "x", "description": "x"}
    if subagent_type is not None:
        tool_input["subagent_type"] = subagent_type
    if model is not None:
        tool_input["model"] = model
    # 定義ファイルの有無や台帳の利用率に依存しないよう、型と model の組合わせだけを検証する
    with (
        patch.object(delegate_impl, "find_definition", return_value={"name": "x"}),
        patch.object(delegate_impl, "usage_limit_reason", return_value=None),
    ):
        return delegate_impl.check_agent({"cwd": str(REPOSITORY)}, tool_input)


class CheckAgentImplementerModelTest(unittest.TestCase):
    # 正しい組み合わせは通す
    def test_correct_pairs_are_allowed(self) -> None:
        self.assertIsNone(check_agent_model("implementer", "haiku"))
        self.assertIsNone(check_agent_model("implementer-sonnet", "sonnet"))
        self.assertIsNone(check_agent_model("implementer-opus", "opus"))

    # 誤った組み合わせは拒否し、理由に正しい model を書く
    def test_wrong_pairs_are_denied_with_correct_model(self) -> None:
        cases = [
            ("implementer", "sonnet", "haiku"),
            ("implementer", "opus", "haiku"),
            ("implementer-sonnet", "haiku", "sonnet"),
            ("implementer-sonnet", "opus", "sonnet"),
            ("implementer-opus", "haiku", "opus"),
            ("implementer-opus", "sonnet", "opus"),
        ]
        for subagent_type, model, expected in cases:
            with self.subTest(subagent_type=subagent_type, model=model):
                reason = check_agent_model(subagent_type, model)
                self.assertIsNotNone(reason)
                self.assertIn(f'model="{expected}"', reason)
                self.assertIn(f'"{subagent_type}"', reason)

    # 大文字小文字や前後の空白の違いは同じ model として扱う
    def test_model_case_and_spaces_are_normalized(self) -> None:
        self.assertIsNone(check_agent_model("implementer", " Haiku "))
        self.assertIsNotNone(check_agent_model("implementer", " Sonnet "))

    # model 未指定は従来どおり定義ファイルで判定する(定義に model があれば通す、無ければ拒否する)
    def test_missing_model_keeps_previous_behavior(self) -> None:
        tool_input = {"subagent_type": "implementer-sonnet", "prompt": "x"}
        with (
            patch.object(delegate_impl, "find_definition", return_value={"model": "sonnet"}),
            patch.object(delegate_impl, "usage_limit_reason", return_value=None),
        ):
            self.assertIsNone(delegate_impl.check_agent({"cwd": str(REPOSITORY)}, tool_input))
        self.assertEqual(check_agent_model("implementer", None), delegate_impl.AGENT_REASON)

    # model 未指定で定義が無い場合の従来の拒否も変えない
    def test_missing_model_without_definition_is_denied(self) -> None:
        with patch.object(delegate_impl, "find_definition", return_value=None):
            reason = delegate_impl.check_agent(
                {"cwd": str(REPOSITORY)}, {"subagent_type": "general-purpose"}
            )
        self.assertEqual(reason, delegate_impl.AGENT_REASON)

    # 汎用の型で model 未指定は従来どおり拒否する
    def test_generic_type_without_model_is_denied(self) -> None:
        self.assertEqual(check_agent_model(None, None), delegate_impl.AGENT_REASON)

    # 実装担当以外の型は、model が何でも従来どおり通す
    def test_other_types_are_unchanged(self) -> None:
        self.assertIsNone(check_agent_model("general-purpose", "sonnet"))
        self.assertIsNone(check_agent_model("reviewer", "opus"))
        self.assertIsNone(check_agent_model("plugin:tool", None))


if __name__ == "__main__":
    unittest.main()

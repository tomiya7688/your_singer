from __future__ import annotations

import json
import subprocess
import sys
import unittest
from pathlib import Path

REPOSITORY = Path(__file__).resolve().parents[2]
HOOK = REPOSITORY / ".claude" / "hooks" / "prompt_cloud.py"


# {
#   責務: [run_hook: プロンプトフックを標準入力付きで実行する]
#   処理: [JSONを標準入力へ流してsubprocessで起動し、標準出力を返す]
#   引数: [payload: 標準入力へ渡すJSON文字列]
#   戻り値: [str: 標準出力の全文]
# }
def run_hook(payload: str) -> str:
    result = subprocess.run(
        [sys.executable, str(HOOK)],
        input=payload.encode("utf-8"),
        capture_output=True,
        check=True,
    )
    return result.stdout.decode("utf-8")


# {
#   責務: [additional_context: フック出力から追加文脈を取り出す]
#   処理: [stdoutをJSONとして読み、hookSpecificOutput.additionalContextを返す]
#   引数: [stdout: フックの標準出力]
#   戻り値: [str: 追加文脈。出力が無い場合は空文字]
# }
def additional_context(stdout: str) -> str:
    if not stdout.strip():
        return ""
    return json.loads(stdout)["hookSpecificOutput"]["additionalContext"]


class PromptCloudHookTest(unittest.TestCase):
    RULE_MARKERS = [
        'subagent_type="implementer", model="haiku"',
        'subagent_type="implementer-sonnet", model="sonnet"',
        'subagent_type="implementer-opus", model="opus"',
        "haiku 95 / sonnet 5 / opus 0",
    ]

    def test_rule_is_injected_for_ordinary_prompt(self) -> None:
        stdout = run_hook(json.dumps({"prompt": "ログ機能を直して"}, ensure_ascii=False))
        context = additional_context(stdout)
        self.assertIn("サブエージェント", context)
        for marker in self.RULE_MARKERS:
            self.assertIn(marker, context)
        self.assertNotIn("自動読み替え", context)

    def test_rule_and_next_text_are_injected_for_next_word(self) -> None:
        for word in ["次", "next", " 次 "]:
            with self.subTest(word=word):
                stdout = run_hook(json.dumps({"prompt": word}, ensure_ascii=False))
                context = additional_context(stdout)
                self.assertIn("[自動読み替え]", context)
                for marker in self.RULE_MARKERS:
                    self.assertIn(marker, context)

    def test_rule_is_injected_when_input_is_not_json(self) -> None:
        stdout = run_hook("not json")
        context = additional_context(stdout)
        for marker in self.RULE_MARKERS:
            self.assertIn(marker, context)


if __name__ == "__main__":
    unittest.main()

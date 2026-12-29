"""クラウド用UserPromptSubmitフック: 単独の「次」を共通の読み替え指示に展開する（個人情報・E:依存なし）。"""

import json
import sys

NEXT_WORDS = {"次", "つぎ", "次へ", "next", "n"}
NEXT_TEXT = (
    "[自動読み替え] ユーザーの「次」は次の指示を意味する: 現在の目標・Issue・設計書に沿って、設計または実装を"
    "区切りのよい所(関連テスト通過・設計書更新済み・コミット可能な単位)まで確認なしで一気に進める。"
    "迷う時は進める。完了後は結果と次の候補を1回だけ短く報告する。"
    "破壊的操作・課金・秘密・必須レビュー/CIの迂回は従来どおり確認する。"
)
# 毎回の入力に添える実装担当の規則（サブエージェント運用・モデル配分）。
RULE_TEXT = "\n".join(
    [
        "[毎回の規則] 実装（コード・テスト・スクリプトの変更）はサブエージェントで行い、主担当は直接ソースを書かない。",
        '- 基本は haiku: subagent_type="implementer", model="haiku"。',
        '- 複数ファイル・込み入った不具合・設計の判断は sonnet: subagent_type="implementer-sonnet", model="sonnet"。',
        '- 設計をまたぐ特に専門的な難所だけ opus: subagent_type="implementer-opus", model="opus"。',
        "- 呼び出し回数の目安は haiku 95 / sonnet 5 / opus 0。超えても禁止ではないが tools/dev/agent_usage.py で確認する。",
    ]
)


# {"責務":{"main":"毎回の入力に実装担当の規則を添え、「次」だけの入力には読み替え指示も添える"},
#  "処理":["入力JSONを読む（読めなければ空として扱う）","RULE_TEXTを常に追加文脈に入れる","promptが「次」類ならNEXT_TEXTも連結する","追加文脈のJSONを出力する"],
#  "引数":[],"戻り値":[],"副作用":{"stdout":"追加文脈のJSON（hookSpecificOutput.additionalContext）"}}
def main():
    try:
        data = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace"))
    except ValueError:
        data = {}
    if not isinstance(data, dict):
        data = {}
    contexts = []
    if str(data.get("prompt", "")).strip().lower() in NEXT_WORDS:
        contexts.append(NEXT_TEXT)
    contexts.append(RULE_TEXT)
    out = {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": "\n".join(contexts),
        }
    }
    sys.stdout.buffer.write((json.dumps(out, ensure_ascii=False) + "\n").encode("utf-8"))


main()

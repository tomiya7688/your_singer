@AGENTS.md

# Geminiの入口

共同作業は[AGENTS.md](AGENTS.md)を正本とし、作業に応じた資料だけを開いて進めます。

## 参照先とスキル

- 対象探し・再開: [ys-context](.agents/skills/ys-context/SKILL.md)
- ブランチ整理・連続実装: [ys-gemini-batch](.agents/skills/ys-gemini-batch/SKILL.md)
- 作業工程（開始・検証・レビュー・PR/マージ）: [作業フロー](dev-guidelines/workflow.md)
- 検証・レビュー・終了手順: [開発資料の案内](dev-guidelines/README.md)（`.claude/skills/ys-check`・`ys-review`・`ys-commit`・`ys-finish` も直接参照可）
- 整形手順: [変更ファイルの整形](dev-guidelines/formatting.md)

## Gemini固有の運用ルール

- **会話と成果物の言語**: 返答・進捗報告・最終報告・コミット・PR・コードコメントは日本語で行います。
- **mainブランチとCIへの反映**: 変更は毎回必ず検証・整形とCIを通し、PR経由で`main`ブランチへ反映（squashマージ）し、リモートへも反映された状態を完了とします。`main`への直接push・force push・CIの迂回は禁止します。
- **結果の正確性**: 実行していない検証・テストは「未実施」と明記し、観測した事実だけを報告します。
- **重複の禁止**: 共通ルールの本文は[AGENTS.md](AGENTS.md)と`dev-guidelines/`に置き、このファイルへ複製しません。

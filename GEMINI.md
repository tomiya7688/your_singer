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
- **サブエージェントのモデル配分**: サブエージェントを利用する場合、Geminiのモデル配分は基本的に **Hydrogen を95%以上** とします。
- **既存実装の改善と禁止事項**: 既存実装に改善点が見つかれば積極的に改善します。ただし、**勝手なソフトへの機能制限の追加（無断での上限設定・機能削減・簡易版への置き換え等）は厳禁**です。
- **手順・仕組みの継続的改善**: 使用量・実装速度の観点で非効率な手順・ルール・仕組みを見つけた場合は、そのまま繰り返さず、ルール文書・スキル・補助スクリプトを積極的に書き換えて改善します。
- **重複の禁止**: 共通ルールの本文は[AGENTS.md](AGENTS.md)と`dev-guidelines/`に置き、このファイルへ複製しません。

@AGENTS.md

# Claude Codeの入口

Claude固有の作業単位は [ys-work-unit](.claude/skills/ys-work-unit/SKILL.md)、連続作業は [ys-batch](.claude/skills/ys-batch/SKILL.md) を必要時に参照します。
検証・レビュー・コミット・終了は `.claude/skills/` の対応するskillを使います。共通の開発手順は [作業フロー](dev-guidelines/workflow.md) を参照します。

## Claude Codeの会話

返答と進捗報告は日本語で行います。コマンド、識別子、ログの原文はそのまま記載できます。

## サブエージェントのモデル配分

<!-- model-tier -->

- この節は、担当の使い分けに関する他の記述より優先する。
- 強制の仕組み: 毎回の入力時に `.claude/hooks/prompt_cloud.py` がこの規則を注入する。`implementer` 系の型と model の対応（haiku / sonnet / opus）は `.claude/hooks/delegate_impl.py` が一致しない呼び出しを拒否する。割合は `tools/dev/agent_usage.py` が台帳で集計し、超過を警告する。
- haiku（`implementer`、基本）: 通常の実装・レビュー・調査。ファイル数が多いだけの作業も haiku。
- sonnet（`implementer-sonnet`）: 複雑な設計や判断。haiku が同じ作業で2回失敗した場合。
- opus（`implementer-opus`）: 特に専門的な作業や特に複雑な設計。
- 使用量を抑える: 実装以外は直接の1〜2回の操作で済むならサブエージェントを起動しない。同じ調査を重ねて頼まない。依頼文は対象と返答の上限を絞る。
- このプロジェクトの基準: 定型（既存手法の組み合わせや試行の繰り返し）。呼び出し回数の目安 haiku 95 / sonnet 5 / opus 0。既に設計した手法の実装・実験の繰り返し・文書の追加は haiku。sonnet は手法を新しく決める時と haiku が2回失敗した時だけ。opus は利用者が指示した場合だけ。

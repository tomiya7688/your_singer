---
name: ys-work-unit
description: your_singerの1作業単位（約5000行以内）を、設計→実装→評価→文書→レビュー→完了まで、この手順だけで最後まで進める。毎回の作業の入口として使う。
---

# your_singer の作業単位（設計→実装→評価）

共通の手順は [work-unit](C:/Users/tomiy/.claude/skills/work-unit/SKILL.md)、このリポジトリの値は [プロファイル](C:/Users/tomiy/.claude/skills/work-unit/projects/your_singer.md) にある。矛盾したら [AGENTS.md](../../../AGENTS.md) と `dev-guidelines/` の正本が優先する。
この手順は、ユーザーの「次」や作業依頼のたびに使う。確認の質問で止まらず、各段階の終了コードと記録で次へ進む。

## 0. 並列の基本

- 1回に作業単位を**4つ（目安）**並列で進める。独立した単位（依存がなく、同じファイルを触らないもの）だけを並列にする。依存がある単位は順に進める。
- 並列の実行はサブエージェント（implementer系）で行い、主担当は設計・依頼文・結果の検証・commit/PRを担当する。同じファイルを複数が同時に編集しない。
- 学習・重いビルドは共通キューの同時1件を守る。4並列でもキュー規則を超えない。
- 4つは目安。候補が少ない時は少なくてよい。

## 1. 開始

1. 開始入口を実行する: `python E:/projects/small_projects/project-task-lifecycle/lifecycle.py start --project E:/projects/your_singer`。結果の不明・エラーも報告する。
2. 正本を開く: `dev-guidelines/workflow.md`、`dev-guidelines/implementation-ready.md`、`docs/ENGINEERING.md`、`E:/projects/REVIEW_OPERATIONS.md`、`E:/projects/FORMATTER_OPERATIONS.md`。
3. `git worktree list` を確認する。Cドライブのパスがあれば新規に作らず報告する。作業用worktreeは `E:/projects/worktrees/issue-<番号>-<名前>/your_singer` に作る（`tools/dev/start_work.ps1` を使う）。
4. `git status --short` で未コミット差分の所有者を確認する。他者の差分は消さない（reset・clean・checkout上書きは禁止）。
5. 対象Issueのコメントとオープン中のPRを確認する（`gh issue view <番号>`、`gh pr list`）。

## 1. 作業単位を選ぶ

- 候補: `docs/design/README.md` の表、`docs/design/remaining-v1-work.md`、`gh issue list`、`docs/ENGINEERING.md` の未完了。
- 種類（A 新規 / B まとめ / C 改良）と、依存・価値・規模・リスクの順で選ぶ。
- 選んだ候補と選ばなかった候補・理由を、設計書に1行ずつ書く。
- 規模は `work-unit` の `measure_unit.py` で測る（手で数えない）。5000行を超える単位は作らない。

## 2. 設計（実装前・必須）

1. 担当の実装パケット（`docs/design/packets/*.md`）と、その指す設計正本の節だけを読む。`codegraph_explore` で対象の呼出元を確認する（無ければ `rg` と原文）。
2. 設計書を書く、または既存の設計書を更新する（skill `design-proposal`、`design-doc`、`doc-writing-ja` を使う）。
   - 問題・目標・採用案・代替案と不採用理由・トレードオフ・未決事項。
   - 入出力・失敗時の挙動。
   - テスト: 受入条件を1つずつ試験へ対応させる。
   - 完了条件: 検証コマンドと期待する終了コード。
   - 範囲外: 超過分の送り先。
3. 未決事項は `docs/design/decisions.md` を確認する。技術的に決まることは自分で決め、根拠を書く。オーナー判断が必要なものだけ、実装を止めて1回報告する。
4. 設計書のレビューは §6 の共通レビューで行う。

## 3. 実装（スライスごと、約1000行）

1. 設計どおりに実装する。既存の命名・粒度に合わせる。
2. 新規・変更した宣言に、JSON風コメント（日本語）を付ける（skill `json-like-comment`）。内部の理由・変数の意味は日本語の通常コメント。
3. 変更ファイルだけ整形する: `pwsh tools/dev/format_changed.ps1`、確認は `-Check` を付ける。担当外の差分は整形しない。
4. 関連検証を実行する。
   - 文書だけ: `pwsh tools/dev/check.ps1 -SkipDotnet -SkipWorker`。
   - ワーカー（Python）: `check.ps1 -SkipDotnet`。
   - 全体: `pwsh tools/dev/check.ps1`。
   - 重いビルド・テストは `heavy-build`、学習・重い推論は `gpu-training` の共通キューで1回だけ `run_in_background` 起動する（ポーリング・sleepはしない）。
   - 終了コードで判定する。出力の文字列照合で成否を決めない。
5. 非0なら原因を1回で特定して直す。同じ失敗が2回続いたら停止し、原因と試したことを報告する（`docs/ENGINEERING.md` の停止条件）。
6. 受入条件（§2のテスト）を1つずつ照合し、不足は同じスライスで直す。
7. 1スライスごとに規模を測り、予算を超えそうなら残りを範囲外へ移す。

## 4. 評価（品質・性能を主張する場合は必須）

1. 評価データ（正解付き）を使う。`tools/quality/evaluate.py <manifest> <predictions.json> --output <結果.json>` の終了コードと指標を確認する。現行F0の基準は `tools/quality/baseline_f0.py` で取る。
2. 学習・重い推論は `gpu-training` キューで、GPUを使う設定（混合精度、適切なバッチ）で実行する。メモリ不足はオフロードで解決し、CPUへ勝手に落とさない（グローバル規則）。使用デバイスとメモリ使用量を記録する。
3. 結果を検証記録として `docs/verification/YYYY-MM-DD-<内容>.md` に1件1ファイルで書く（いつ・何を・どのデータで・どう分析し・どう考えたか）。`docs/verification/README.md` の表に1行追加する（skill `verification-record`）。
4. 検証で見つけた未検証事項は、その場で検証する。「未検証」と書いて終えない。例外（許可・将来の事象）は理由と確認方法を書く。

## 5. 文書

1. 設計書を実装後の姿に書き換える（日付つきの節を足さない）。`docs/design/README.md` の表、`docs/ENGINEERING.md` の最終確認日、関連する文書を更新する。
2. コードと文書の対応表（`docs/code-map.md`、無ければ触れた範囲だけ新規作成）を更新する。
3. 文書検査: `python tools/dev/check_docs.py` の終了コードを確認する。

## 6. レビュー（完了前）

1. `E:/projects/REVIEW_OPERATIONS.md` の最新版に従う。Haiku・Copilotへの依頼は停止中。
2. 作業レビューは Codex Luna low へ1回依頼し、指摘修正後は修正差分だけ再依頼する。その他の外部CLIレビュアーは1日1回だけ利用可否を確認し、その日に応答したものだけを使う。PR作成・更新時はCodeRabbitへ1回依頼する。
3. 資料は12,000文字以内、秘密・私的素材を含めない。読取専用で編集させない。
4. 証跡（資料SHA-256、実行日時、起動コマンド（秘密を除く）、結果ファイル、完了または省略理由）を `evidence.md` に残す。省略には今回の検出・エラー・タイムアウトの証拠が要る。
5. 有効な指摘は直し、§3の検証から再実行する。

## 7. 完了

1. 規模を測る（全出力を残す）: `python C:/Users/tomiy/.claude/skills/work-unit/scripts/measure_unit.py --repo E:/projects/your_singer --base <基準コミット> --paths src tools tests docs dev-guidelines .claude .agents`
2. 完了入口を実行する: `python E:/projects/small_projects/project-task-lifecycle/lifecycle.py finish --project E:/projects/your_singer`。
3. 完了報告に次を全て書く（欠けたら未完了と書く）:
   - 作業単位の種類（A/B/C）、内容、選ばなかった候補と理由。
   - 規模（スクリプト出力）とスライス数。
   - 設計書の場所と受入条件の照合結果。
   - 検証コマンドと終了コード、テスト結果。
   - 評価の結果と検証記録のファイル名。
   - 整形したファイルと実行コマンド。
   - 文書検査の結果、更新した文書。
   - レビュー者ごとの証跡（実施・省略と理由）。
   - 残件（範囲外の送り先）。
4. コミット・PR作成・マージは、ユーザーが依頼した時だけ行う（`ys-commit`、`ys-finish` を使う）。依頼されていなければ、差分の状態を報告して止める。

## 禁止

- 設計書なしの実装、検証なしの完了報告。
- 5000行を超える1単位。
- 手作業の規模推定。
- 終了コードを見ずに成否を文字列で判定すること。
- 同じ失敗の3回目の試行、ポーリング・sleepでの待機。
- 秘密・私的データ・`artifacts/`・生成物のコミット。
- CIやテストを弱めて通すこと。

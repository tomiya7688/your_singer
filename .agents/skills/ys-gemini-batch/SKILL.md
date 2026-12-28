---
name: ys-gemini-batch
description: Geminiで大量のリモートブランチの棚卸し・統合と、Issue・設計書に基づく不足機能の実装を、使用量と速度を最適化しながら連続して進める。
---

# Gemini向け高効率バッチ開発手順

リポジトリの[AGENTS.md](../../../AGENTS.md)および[使用量を無駄にしない作業規則](../../../dev-guidelines/usage-discipline.md)を正本とし、重複調査や待機を減らして開発を進めます。

1. **未処理PRの回収**: 作業開始時に `gh pr list --state open` を確認し、CI成功かつ競合なしのPRは先に `pwsh tools/dev/finish_pr.ps1 -Pr <番号>`（または `gh pr merge --squash --delete-branch`）で `main` に取り込みます。
2. **ブランチ棚卸しの自動化**: 手動でブランチを1本ずつ調べず、`python tools/dev/audit_branches.py --json artifacts/branch-audit.json` で一括分類します。取り込み済み・差分なし（`merged_ancestor` / `merged_cherry` / `empty_diff`）は `--delete-merged --execute` で整理します。
3. **未取り込みブランチの優先統合**: `unmerged` ブランチは対象Issue・変更ファイル・最新性で束ね、設計書（[設計書の索引](../../../docs/design/README.md)）と現在の `main` に照合して、必要な差分だけを現行構成へ統合・整理します。
4. **不足機能の実装と並列化**: 独立した調査や実装単位はサブエージェントへ並列委任し（モデル配分は Hydrogen 95%以上）、同じファイルに触れる単位だけ直列にします。既存実装に改善点があれば改善しますが、勝手な機能制限の追加は厳禁です。ツール呼び出しは1ターンにまとめます。
5. **整形・検証・CI・main反映**:
   - `tools/dev/use_local_env.ps1` を読み込んで E ドライブ一時領域・固定版ツール環境を設定し、変更ファイルだけ整形・検証します。
   - PRを作成したら `gh pr checks <番号> --watch` をバックグラウンド1回で待ち、全CI通過後に `main` へ squash マージしてローカルも `git pull --ff-only` で最新化します。
6. **非効率の継続解消**: 作業中に非効率な手順・待ち・繰り返しコマンドを見つけたら、ルール・スキル・補助スクリプトをその場で書き換えて最適化します。

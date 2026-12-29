---
name: ys-codex-workflow
description: Codexでyour_singerの作業を開始し、差分を検証して引き継ぐときに使う。
---

# Codexの作業手順

1. [共通入口](../../../AGENTS.md)と[作業フロー](../../../dev-guidelines/workflow.md)の該当工程を確認します。
2. 構造探索にはCodeGraphを使い、索引がない場合は対象を絞ってrgを使います。
3. モデルと推論設定はユーザーの指定と実行環境に従います。ClaudeとGeminiのモデル配分は適用しません。
4. 検証とレビューの証跡は[共通手順](../../../dev-guidelines/workflow.md#check)に従って記録します。

# ハーネス・ループ・グラフ整備

AIエージェントと人が作業を繰り返し、結果を機械的に確かめるための確認先です。作業ルールの正本は[AGENTS.md](../AGENTS.md)です。

- 目的: 検証コマンド・完了条件・依存方向を1か所で確認できるようにします。
- 状態: 運用中
- 最終確認日: 2026-12-05
- 関連: [作業フロー](../dev-guidelines/workflow.md)、[整形](../dev-guidelines/formatting.md)、[設計書の索引](design/README.md)
- 対象: このリポジトリの変更の検証。対象外: 実GPU学習・実モデル・画面操作の確認手順（機能ごとの設計書に書きます）

## 検証と完了条件

| 項目       | 内容                                                                                                                                                    |
| ---------- | ------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 全体の検証 | `pwsh tools/dev/check.ps1`(行数基準、文書の照合、到達不能コード、Pythonワーカー、.NETビルドと回帰テスト)。終了コードで判定します                        |
| 整形の確認 | `pwsh tools/dev/format_changed.ps1 -Check`(`-Check`を外すと書き換えます)。C#は対象外で、[整形の手順](../dev-guidelines/formatting.md)のC#の節に従います |
| CI         | `.github/workflows/`                                                                                                                                    |
| 完了条件   | 検証が成功し、対応する設計書を更新し、実行していない検証を未確認と記録していること                                                                      |
| 停止条件   | 同じ失敗が2回続いたら、3回目を試す前に原因を特定します                                                                                                  |

## 依存方向

矢印は「参照する側から参照される側」です。逆向きの参照は循環になり、.NETのビルドが失敗します。

```mermaid
flowchart LR
  App[YourSinger.App 画面] --> Process[YourSinger.Process 処理]
  App --> Data[YourSinger.Data 保存とモデル]
  Process --> Data
  Process -->|JSONで要求と応答| Worker[Pythonワーカー your_singer_ml]
```

Pythonワーカーは.NET側のプロジェクトを参照しません。境界の要求と応答は、.NETとPythonの両方のテストで確認します。

## 構造の調べ方

ローカルにCodeGraphの索引(`.codegraph/`、コミットしない)があれば先に使います。索引の除外設定は[codegraph.json](../codegraph.json)です。無い場合は`rg`と原文で確認します。

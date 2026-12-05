# ハーネス・ループ・グラフ整備

AIエージェントと人が作業を繰り返し、結果を機械的に確かめるための確認先です。作業ルールの正本は[AGENTS.md](../AGENTS.md)です。

最終確認日: 2026-12-05

## 検証と完了条件

| 項目       | 内容                                                                                                                             |
| ---------- | -------------------------------------------------------------------------------------------------------------------------------- |
| 全体の検証 | `pwsh tools/dev/check.ps1`(行数基準、文書の照合、到達不能コード、Pythonワーカー、.NETビルドと回帰テスト)。終了コードで判定します |
| 整形の確認 | `pwsh tools/dev/format_changed.ps1`。固定版は`tools/dev/requirements-format.txt`と`package.json`にあります                       |
| CI         | `.github/workflows/`                                                                                                             |
| 完了条件   | 検証が成功し、対応する設計書を更新し、実行していない検証を未確認と記録していること                                               |
| 停止条件   | 同じ失敗が2回続いたら、3回目を試す前に原因を特定します                                                                           |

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

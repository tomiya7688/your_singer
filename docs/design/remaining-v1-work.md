# v1 既存の未完了Issue 残作業一覧

2027-01-02 時点のIssueと実装の突き合わせ。2026-11-05 版から、クローズ済みの #61・#63・#75 を外し、各Issueの残作業を実装に合わせて更新した。リリース関連(#48, #49, #62)は動作確認後の方針で保留のため含めない。精度向上(#116〜#130)は [packets/accuracy-q00-q12.md](packets/accuracy-q00-q12.md)。「根拠docs」は設計の根拠となる既存文書。

### #13 デスクトップUIフロー（残り1件）

- 実装済み（2027-01-02 時点）: 素材タブ（フォルダ・単一ファイル・フォルダから学習まで）、既存プロジェクトを開く（`ProjectOpenTarget`）、話者一覧・統合・代表サンプル（OSの既定プレイヤーで開く）、Speech/Singing分類の確認・修正・除外、感情ラベル、50音/音素カバレッジ、歌唱品質、学習設定（自動補正ON/OFFと説明文）、学習計画プレビュー、学習ジョブ作成、学習履歴（状態・成果物・再作成・取り消し・学習ログ末尾の自動更新・試験音声の選択と再生）、エラー時の日本語表示と再試行。
- 残作業: **歌唱（DiffSinger）の書き出し**（学習成果物が checkpoint のみで ONNX 変換が未実装。トークの書き出しは実装済み）。

- 未達の完了条件: 「フォルダ選択から Export までGUIのみで到達できること」。Export画面が入るまで未達。
- Export実行画面の前提: 歌唱は学習成果物が checkpoint のみで、ONNX変換の実装が無い（`diffsinger_training.py` の run report は `checkpoint` だけを記録）。トークは学習成果物（config・重み・style vectors）が `require_artifacts` で記録される。
- アプリ内再生（2027-01-02 追加）: 代表サンプルと試験音声を NAudio 2.2.1 でアプリ内再生できる（`SampleAudioSource` で対応形式を判定、`.wav`・`.mp3`・`.aiff`・`.aif`）。

- 着手可否: トークのExport画面は既存成果物で作れる。歌唱はONNX変換の実装が先。

### #1 v1 親Issue

- 残作業: 本文のチェックは全て未更新。進捗は子Issue側で管理される。追加の完成条件(2026-10-31)=重み付き学習、新規学習、自動分類、実生成の確認。未達の完了条件: 全て。
- 2027-01-02 時点: 子の #2〜#8・#10・#14 はクローズ済み。残る子は #9・#11・#12・#13・#15 で、残件はいずれも「実GPU/実環境での完走確認」と「Export実行画面」に集約される（詳細は各節）。
- 依存: 子 #2〜#15。根拠docs: `docs/spec-v1.md` §2、`docs/training-strategy.md`。
- 着手可否: 保留(子の完了待ち。本文の未チェックと実状況の不整合は要確認)。

### #9 自動補完・補正エンジン

- 残作業: 未録音音素の実生成と誤ラベル再認識。実モデル一式での合成→再認識→話者検証、配布ワーカーと補助モデルの同梱、GUI実操作、学習品質への効果が未確認。PR #34(F0補間)と #37(音素補完の実験経路)は反映済み。初回モデルのない話者と歌唱条件付き生成が残る。
- 2027-01-02 時点: ON/OFF設定（既定ON）、状態保存（observed/weak_observed/estimated/corrected/rejected）、補正method/confidence保存、信頼度の未校正・未計測と実測の区別（`ConfidenceStatus`、#63 はクローズ済み）、学習設定タブの説明文は実装済み。残りは実モデルを使う検証（合成→再認識→話者検証）と配布物への補助モデル同梱。実モデルが要るため実GPU確認と同じ枠で扱う。
- 依存: #6, #7, #8。根拠docs: `docs/implementation-v1-08.md`、`docs/phoneme-supplements.md`、`docs/phoneme-completion-candidates.md`、`docs/spec-v1.md` §8。
- 着手可否: 実モデル検証から（この端末では未実施）。

### #11 歌唱モデル生成・Exporter

- 残作業: 実GPU学習の完走（#110）、checkpoint から ONNX への変換、OpenUtau 実機でのレンダリング（#104）、事前学習からの追加学習と新規学習の実動作。未達の完了条件: OpenUtau導入と実レンダリング成功。
- 2027-01-02 時点: `AP`/`SP` の音素被覆検査の失敗は解消済み（`diffsinger_binarize_entry.allow_unobserved_special_phonemes` が AP・SP の不足だけを許し、他の不足は失敗のまま。`docs/diffsinger-acoustic-input.md` に記載、回帰テストは PR #440）。`diffsinger_training.py` の run report が記録する成果物は `checkpoint` のみで、ONNX 変換の実装はまだ無い。
- Exporter: `character.txt`（声庫検出用）とUTF-8宣言を出力し、Validatorで検査します。OpenUtau実機の導入・レンダリングは未確認です。
- 依存: #6, #8, #9, #10（#61 はクローズ済み）。根拠docs: `docs/model-outputs.md`、`docs/diffsinger-acoustic-input.md`、`docs/forced-alignment.md`、`docs/implementation-v1-10.md`。
- 着手可否: ONNX変換の実装は着手可（実学習の出力が無いと確認できないため、確認は実GPU実行と同じ枠）。

### #12 トークモデル生成・Exporter

- 残作業: 本文のタスクと追加要件が全て未チェック(コメントなし)。未達の完了条件: 成果物を対象環境で読み込み、任意文章の音声生成まで成功すること。追加学習・新規学習の実動作、読み上げ評価の記録が必要。
- 2027-01-02 時点: 学習入力・学習（6段階）・Exporter/Validator・推論検証の仕組みは実装済み。学習成果物（config・重み・style vectors）は worker の `require_artifacts` で記録される。残りは実GPU学習の完走（#109）と、対象推論環境での読み込み・任意文章の読み上げ確認。
- 依存: #6, #7, #9, #10。根拠docs: `docs/implementation-v1-11.md`、`docs/talk-trainer-bundle.md`、`docs/training-strategy.md`。
- 着手可否: 実GPU確認から（この端末では未実施）。

### #15 E2E検証・回帰テスト

- 残作業: 実素材E2E。完全な binarization・実学習・ONNX変換・OpenUtau実レンダリングが未確認。fixture/import/配布CIの成功と実素材E2Eを分けて記録する。未達の完了条件: フォルダ投入から歌唱・トーク両モデルの生成と利用、weightが学習入力・lossへ反映される検証。
- 2027-01-02 時点: 合成fixtureの回帰テストと配布CIは継続して成功。#63 の検証は完了（Issueはクローズ済み）。
- 依存: #11, #12, #13, #14。根拠docs: `docs/implementation-v1-14.md`、`docs/training-strategy.md`、`docs/design/v1-training/verification-and-release.md`。
- 着手可否: 実素材E2Eから（実素材はローカルのみ。リポジトリには入れない）。

### #65 到達不能コードの静的検査をCIで継続する

- 残作業: Python・PowerShell・JavaScript の検査の選定とバージョン固定、CI組込み、合成例での検出確認、例外理由の記録。未達の完了条件: ローカルとCIで同じ検査を実行、検出範囲外の条件を明記。
- 依存: なし。根拠docs: `tools/dev/check.ps1`、`AGENTS.md`。
- 着手可否: 着手可(PowerShell検査ツールは未選定)。

### #67 READMEの実装状況の更新

- 残作業: 「設計・仕様策定段階」を処理段階ごとの実装・試作・未実装・未検証の区別に置換。mainのみと open PR 上のみの機能を区別。未達の完了条件: 全項目。
- 依存: 関連 #66。根拠docs: `docs/roadmap.md`、`docs/pipeline.md`。
- 着手可否: 着手可(実E2E結果が出るまで「検証済み」は書けない)。

### クローズ済み（2026-11-05 版から削除）

- #61 MFA測定記録の参照接続（PR #68 がマージ済み）
- #63 未校正のMFA信頼度を自動補正で低信頼と判定しない（`ConfidenceStatus` と `IsAsrConfidenceMeasured` / `IsAlignmentConfidenceMeasured` で実装済み）
- #75 生成会話の少数観測補助の確認（実装と回帰テストで対応）

### 実GPU・クリーンWindows確認（親 #79 / 統合 #108）

- #104 歌唱モデルの実レンダリングと OpenUtau 互換性検証
- #108 実GPUとクリーンWindows配布物で歌唱・トーク両モードのE2E
- #109 実GPUで SB-V2 の追加学習/新規学習を完走確認
- #110 実GPUで DiffSinger の追加学習/新規学習と歌唱生成を完走確認
- #111 クリーンWindows配布物で単一起動・内蔵Trainer・検証表示を確認
- 実素材: 利用者が用意した実素材（ローカルのみ。リポジトリには入れない。作業領域は `%LOCALAPPDATA%\YourSinger\projects`）

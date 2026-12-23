# v1学習 実装パケット(A20〜A35)

> **範囲の注記**: A36〜A42(#132〜#139。質感プリセット・学習戦略Registry・Mod・素材量の棚卸し)は、[PR #135](https://github.com/tomiya7688/your_singer/pull/135) で設計が正本化されたため、別ファイル [training-a36-a42.md](training-a36-a42.md) にまとめています。このファイルの `#132`〜`#139` への言及は、依存関係を示すための参照です。

本書は #99〜#114(A20〜A35)を、実装者が着手できる単位にまとめた設計書です。
契約・式・順序は設計正本(README.md、contracts-and-weighting.md、routing-and-cross-domain.md、training-modes-and-backends.md、verification-and-release.md)が正で、Issue 本文との食い違いは「要決定」に記録します。
既存・新規・不明は、この worktree(`E:/projects/worktrees/design-portal/your_singer`)の Glob/Grep 結果です。

## 前提と注記

- 依存順の正本 [implementation-plan.md](../v1-training/implementation-plan.md)(A01〜A35)は PR #115 でマージ済みです。本書の「依存一覧」はこれに合わせてあり、食い違いはパケットを直します([D-26](../decisions.md))。A36〜A42 の追加条件は `goal-texture-data-planner.md` §10 にあります。
- 追補(goal-texture-data-planner.md、data-profile-strategy-selection.md、texture-preset-taxonomy.md、strategy-plugin-api.md)は PR #135 でマージ済みです。本書は作成時にこれらを読めていなかったため、A36〜A42 の契約を [training-a36-a42.md](training-a36-a42.md) が扱います。このファイルで「設計正本が扱っていない」と書いた箇所は、その追補を読み直していません(不明)。
- training-modes-and-backends.md は、Auto を「`fine_tune` または `from_scratch` を実行前に確定する」と定義しています。Issue #112・#133・#134 は、Auto を複数工程の計画として扱う前提で書かれています。この食い違いは各節の要決定に載せました。
- 設計正本の `assessment.json` は区間の評価、`train_weights.json` はそこから作る学習用の重み一覧で、Issue の「weight manifest」は後者です。
- 層ルール(docs/architecture.md、README.md の UPD 図): UI は UI Messenger を介し、Python を直接呼びません。Python worker は `src/process/YourSinger.Process/processing/ml/worker/` 配下に置き、第 4 層にしません。
- 略記: 「既存」はファイルまたはクラスが存在する、「新規」は存在せず Issue が新設を求める、「不明」は Issue が場所を示さず確認できない。
- `ml/worker/your_singer_ml/` は `src/process/YourSinger.Process/processing/ml/worker/your_singer_ml/` の省略です。

## 依存一覧

- `#99 A20 <- #98, #87, #94, #132, #134 (#132/#134 はIssue本文由来。implementation-plan は #87, #94, #98)`
- `#100 A21 <- #98, #87, #93, #132, #133 (#132/#133 はIssue本文由来。implementation-plan は #87, #93, #98)`
- `#101 A22 <- #91, #92, #93, #94`
- `#102 A23 <- #101`
- `#103 A24 <- #93, #101`
- `#104 A25 <- #96, #101 (#97 は任意)`
- `#105 A26 <- #103, #104`
- `#106 A27 <- #112, #113, #114`
- `#107 A28 <- #85, #86, #91, #92, #93, #94, #101`
- `#108 A29 <- #109, #110, #111, #106, #107, #99, #100`(#128 は含めない。D-11)
- `#109 A30 <- #93, #91, #103, #102`
- `#110 A31 <- #92, #94, #96, #102, #104`
- `#111 A32 <- #109, #110, #114, #74`
- `#112 A33 <- #84, #88`(#132/#133/#134 は #88 経由。#136/#137 は本文で参照するが、implementation-plan と §10 に依存として無く、置かない。D-03)
- `#113 A34 <- #83, #85`
- `#114 A35 <- #103, #104, #105`

循環: #137 は #133・#134 に依存し、#133・#134 は #137 の Registry を使う前提で書かれています(実際の依存方向は決定記録 D-03 が案を持ち、状態は待ち)。#139 と #112 も、依存方向が往復しています。

## 同一ファイルを触るIssue

| ファイル/シンボル                                                                                                | 触るIssue                          | 衝突の注意                                                                                                       |
| ---------------------------------------------------------------------------------------------------------------- | ---------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| `src/data/YourSinger.Data/models/TrainingJobRecord.cs`                                                           | #101、#112、#136、#137、#133、#134 | 現状は mode・initialization・plan を持たない(設計正本 §2 が拡張を要求)。フィールド追加の順序と所有者を先に決める |
| `src/process/YourSinger.Process/processing/training/TrainingJobPlanningService.cs`                               | #112、#133、#134、#136、#137       | `RequiresRecreation` と旧ジョブ再作成の整合を全員が壊しうる                                                      |
| `src/process/YourSinger.Process/processing/dataset/TrainingDatasetSnapshotService.cs`(`CreateJobFingerprint`)    | #107、#132、#136、#137             | fingerprint に preset・strategy・inventory を混ぜる箇所が競合する。version 更新を一度にまとめる                  |
| `src/process/YourSinger.Process/processing/ml/protocol/MlWorkerMessage.cs`(`MlWorkerRequest`/`MlWorkerResponse`) | #101、#138                         | schema_version 付与と provider の IPC が重なる                                                                   |
| `src/process/YourSinger.Process/processing/ml/bridge/MlWorkerClient.cs`(`SendAsync`)                             | #102、#138                         | キャンセル・タイムアウト処理が重複する                                                                           |
| `ml/worker/your_singer_ml/diffsinger_training.py`                                                                | #99、#102、#101、#110              | run report・子プロセス回収・補助条件入力を同じ関数に足さない                                                     |
| `ml/worker/your_singer_ml/style_bert_vits2_training.py`                                                          | #100、#102、#101、#103             | 同上                                                                                                             |
| `src/process/YourSinger.Process/processing/talk/`                                                                | #100、#103                         | Adapter と Verifier を別ファイルに分ける                                                                         |
| `src/process/YourSinger.Process/processing/singing/`                                                             | #99、#104                          | 同上                                                                                                             |
| `src/ui/YourSinger.App/MainWindow.axaml`・`MainWindow.axaml.cs`                                                  | #112、#113、#139、#106             | 学習設定・品質欄・Mod 画面を区画ごとに分ける                                                                     |
| `src/ui/YourSinger.App/MainWindow.TrainingHistory.cs`・`TrainingHistoryWindow.axaml`                             | #114                               | 単独。履歴の旧形式表示は #112 の再作成と整合させる                                                               |
| `tests/worker/test_style_bert_vits2_training.py`・`test_diffsinger_training.py`                                  | #100、#99、#103、#101              | 同一テストファイルへの追記が衝突しうる                                                                           |
| `tests/YourSinger.Process.Tests/DiffSingerExportTests.cs`                                                        | #104                               | 単独                                                                                                             |
| `.github/workflows/build.yml`                                                                                    | #107                               | 既存構成内の確認のみ                                                                                             |
| `docs/implementation-v1-10.md`・`docs/implementation-v1-11.md`                                                   | #110、#109                         | 実行記録は 1 PR 1 ファイル                                                                                       |

## Issue別パケット

### #99 A20 発話主体素材から指定質感の歌唱モデルへ声質適応する

- 目的: 発話由来の声質を指定した歌唱モデルへ実際に反映し、歌唱教師不足でも生成に使える経路を検証する。
- 先行: #98、#87、#94、#132、#134 が契約確定済みであること。#88 は #94 の先行で、#101 は implementation-plan で #99 の先行ではない。
- 触るもの: `src/process/YourSinger.Process/processing/singing/` に適応入力組立(新規。クラス名は Issue になし)。`DiffSingerAcousticInputService.cs`・`DiffSingerDatasetBuilder.cs`(既存)。Python DiffSinger Adapter は `diffsinger_training.py` または `diffsinger_acoustic_input.py`(既存。どれが Adapter か不明)。`tests/worker/test_diffsinger_training.py`(既存)。
- 契約: 同一話者 speech の speaker 特徴・声質統計を、provenance と weight 付きの補助条件として渡す。routing-and-cross-domain.md の `feature_only` ロールに従う。Adapter の消費記録は segment_id、用途、方式、input hash。
- 完了条件: 共有特徴が歌唱経路に読み込まれる。speech-only から未学習歌詞+音符を実レンダリングし、本人声質と目標 texture への適合を記録する。別話者・未対応特徴は使われない。実効果が未検証なら「学習効果確認済」と表示しない。
- テスト: 自動 `SingingTimbreAdaptationTests`(同一/別話者、speech only、feature toggle、対応外 backend、input hash 変更)。手動・実GPU: 有効/無効の実音声差分比較。
- 非目標: 疑似歌声の自動生成、VC の未検証音声を教師に混入すること。
- 要決定: 適応入力組立の担当クラス名と配置(新規クラスか、既存 `DiffSingerAcousticInputService` の拡張か)。
- 解消(D-10): 「A19」は #98。
- 要決定: 「本人声質・目標 texture への適合」の測定指標と合格基準。
- 解消(D-09): 未対応と根拠を記録し、UIとジョブに「未対応」と表示することで完了とする。この場合 v1 で「トーク/歌唱の相互利用」とは称さない。
- 実装済み(#99 の部品): `SingingTimbreAdaptationService`(同一話者の発話区間を feature_only の補助条件として選ぶ。provenance(segment・source・cache key)と暫定の一律 weight 1.0、input hash を持つ。別話者・話者不明・除外・無音・歌唱区間は含めない。DiffSinger 固定版は話者エンコーダ条件を受け取れないため既定は Support=unsupported・Used=false で、D-09 のとおり「未対応」と根拠を記録。対応 Backend でも Adapter の消費記録(segment_id・用途・方式・input hash)が選んだ参照と一致するときだけ `Confirm` で Used=true にする)。テスト: `SingingTimbreAdaptationTests`。未実装: 話者エンコーダの限定パッチ(S1 本体。固定ソースへの再現可能な overlay が必要)、Adapter の消費記録の出力、実音声の ON/OFF 比較(未検証。「トーク/歌唱の相互利用」とは称さない)。

### #100 A21 歌唱主体素材から指定質感のトークモデルへ声質適応する

- 目的: 歌唱由来の声質を指定したトークモデルへ実際に反映し、発話教師不足でもモデル生成に使える経路を検証する。
- 先行: #98、#87、#93、#132、#133。#88 は #93 の先行で、#101 は implementation-plan で #100 の先行ではない。
- 触るもの: `src/process/YourSinger.Process/processing/talk/` に適応入力組立(新規)。`StyleBertVits2DatasetBuilder.cs`・`StyleBertVits2TrainerService.cs`(既存)。Python は `style_bert_vits2_session.py`・`style_bert_vits2_training.py`(既存)。`tests/worker/test_style_bert_vits2_training.py`(既存)。
- 契約: singing 由来の話者特徴・発声様式を talk 補助条件として渡す(`feature_only`)。job 内に「実際に利用した特徴」と「利用できなかった理由」を記録する。
- 完了条件: 共有特徴が消費される。singing-only から実日本語読み上げを 1 経路以上検証して texture 適合を評価する(未実施は未検証と記録)。他話者・元音声が混入しない。非対応は unsupported を記録する。
- テスト: 自動 `TalkTimbreAdaptationTests`(singing only 補助条件、発話 0 秒、他話者、style mismatch、同一入力再実行、feature toggle)。手動・実GPU: ON/OFF の読み上げ差分。
- 非目標: 歌唱を話し声へ変換して自動で教師データ化すること。
- 解消(D-09): unsupported と根拠を記録して完了とする。
- 要決定: 「texture を満たす」の評価指標と基準(#99 と共通化するか)。
- 実装済み(#100 T1 の部品): `TalkTimbreAdaptationService`(同一話者の歌唱区間から参照音声を選ぶ。発話教師が0件でも作れる。別話者・話者不明・除外・確認待ち・発話区間は含めない。無効/参照なしは `Used=false` と理由を記録)、`style_bert_vits2_timbre.py`(参照音声の埋め込みを検査し、平均を新しいスタイルとして `style_vectors.npy` と `config.json` の `style2id`/`num_styles` へ原子的に追記)。
- 実装済み(#100 worker 組み込み): `train_style_bert_vits2` のペイロードに `timbre_references`(ワークスペース内の絶対パス)を受け付け、ジョブ内 `timbre_refs/` へ複製(wav以外・欠落は拒否)、学習成功後に `timbre_style` 工程で pyannote(wespeaker, 公式 style_gen.py と同じ 256 次元)の埋め込みを計算して新スタイルを追記し、`timbre_style_report.json` を残す。使える埋め込みが0件なら学習成功にせず失敗。C# 側は Trainer の報告で追記を確認できた場合だけ `SharedFeatureUsage.Used=true` にする(報告が無ければ失敗)。
- 実装済み(#100 学習への接続): `TalkTrainingPipeline` は、解決済み計画に声質の工程(`builtin.sbv2.timbre_style`)がある場合だけ、同一話者の歌唱区間を参照に選んで Trainer へ渡す。参照が選べなければ失敗にする。方式「歌唱由来の声質によるトーク」は発話の学習工程を持ち、発話教師が0件の話者は理由つきで実行不可になる(以前は工程が無いまま実行可能になり、声質を渡さずに成功と記録していた)。
- 未実装・未検証(#100): 発話0件の話者向けの経路(T2)。現在は用途別の素材が無いためジョブ作成の時点で断る。実日本語読み上げでの ON/OFF 評価と、pyannote 実モデルでの追記は実機未実行。
- 完了条件の切り分け(#100、CPU検証。確認日: 2026-12-23。`TalkTimbreAdaptationTests`・`StyleBertVits2TimbreUsageTests`・`SingingTimbreAdaptationTests`・`TalkTrainingPipelineTests` の C# 24件、`test_style_bert_vits2_timbre*.py` の Python 10件が通過):
  - 満たす: 共有特徴の消費(Trainerの `timbre_style` 報告があるときだけ `Used=true`、無ければ失敗)。別話者・話者不明・除外・発話区間の不混入。無効・参照なしの `Used=false` と理由。同一入力の再実行で同じ参照。同名スタイル・次元不正・空入力の拒否。
  - 未達(T2): 発話0件の話者から声質つきトークを作る経路は未実装。作るには「発話能力を持つ基盤モデルをどのBackend・どの重みで用意するか」の決定が要る(利用者判断。既定値は実装しない)。現状は学習工程が停止理由を持つ。
  - 未達(記録): 声質の工程を計画に含めない(ON/OFF の OFF 側)場合に、job へ「利用しなかった理由」を書く処理が無い。現状の記録は声質の工程が解決された場合だけ。
  - 未検証(GPU・実音声): singing-only から実日本語読み上げでの ON/OFF 差分と、texture 適合の評価(指標と基準は要決定。#99 と共通化するかは未決定)。

### #101 A22 Workerが実際の学習モード・重み使用・成果物Hashを記録する

- 目的: worker が実際の学習モード・重み使用・成果物 Hash を記録し、C# が job 設定と照合する。
- 先行: #91、#92、#93、#94。
- 触るもの: `src/process/YourSinger.Process/processing/ml/protocol/MlWorkerMessage.cs`(既存。`MlWorkerRequest`/`MlWorkerResponse`)。`src/data/YourSinger.Data/models/TrainingJobRecord.cs`(既存)。Python worker の run report 処理(新規。ファイル名は不明)。
- 契約: IPC 要求・応答に `schema_version`、`job_id`、resolved mode、weight manifest hash、seed、資源 revision。`run_manifest.json` は training-modes-and-backends.md §6 のとおり(モード、読み込んだ初期モデルの hash、weight の件数と範囲、Trainer 終了コード、成果物の path と hash)。巨大バイナリは IPC に流さず path/hash で扱う。
- 完了条件: 指定 mode・weight と実行 report が違えば失敗。空成果物・不正 path は失敗。旧 worker 応答を新仕様の成功に読み替えない。失敗・未検証も履歴に残す。
- テスト: 自動 `WorkerRunReportTests`(hash 改竄、missing report、mode fallback、bad relative path、exit 0 でも成果物欠損)。実GPU検証はなし(#109/#110 で実施)。
- 非目標: 子プロセスの停止制御(#102)、品質評価 UI。
- 実装済み(#101 の契約部): worker の `run_report.py`(`run_manifest.json`: schema_version・job_id・要求された解決済みモード・seed・Trainer終了コード・成果物の相対パスとsha256・観測した初期重み。成果物が欠損・空・出力先の外なら失敗)、C# の `TrainingRunReport` / `TrainingRunReportVerifier`(計画・seed・終了コード・モードfallback・from_scratch での初期重み読込・fine_tune の初期重み不一致・成果物の欠損/空/不正パス/hash改竄を検証。記録なし・旧形式は失敗。初期重みの実読込が未観測なら Verified にせず Unverified)。`StyleBertVits2TrainerService` は payload に `resolved_training_mode`・`seed` を渡し、返却の run_report を照合して `TrainingJobRecord.RunVerification` に残す(Failed は例外)。照合結果と声質参照の利用記録は、`TrainingJobRunner` が終了状態を保存するときに保存済みジョブへ移す(成功でも失敗でも残る)。テスト: `test_run_report.py`・`TrainingRunReportVerifierTests`。歌唱も `diffsinger_training.py` が初期化計画のある学習で同じ run_report を返し、`DiffSingerTrainerService.TrainAsync` が照合する。評価付きジョブでは、サンプラーが記録した重み一覧の hash がジョブの学習入力の `train_weights.json` と一致し、その一覧のジョブIDと入力 fingerprint がジョブと一致することを要求する(欠落・差し替え・別入力は失敗)。未実装: 初期重みの実読込の観測(#93/#94 の worker 側)、Duration段階の run_report 照合、IPC要求への資源 revision。
- 解消: `run_manifest.json` は `schema_version` "2" とし（版1は旧形式として失敗扱い）、フィールドは `run_report.py` と `TrainingRunReport` を正とする。
- 解消: 「weight manifest」は学習器へ渡す `train_weights.json` のこと。`assessment.json` はその元になる評価で別の記録([重み付けの契約](../v1-training/contracts-and-weighting.md))。
- 実装済み(#101 追補・版2): `run_manifest.json` の版を `"2"` に上げ、Trainer が実際に使ったモードを `observed_mode` として記録します。DiffSinger は Trainer が保存した `config.yaml` の `finetune_enabled` から、SBV2 は初期化工程で実際に置いた重みの種別から求めます。C# の `TrainingRunReport.ObservedMode` は計画と照合し、未記録・不一致は Failed です。版1の記録は旧形式として Failed にし、新仕様の成功に読み替えません。`TrainingRunVerificationRecord` は版・観測モード・worker が報告した成果物の sha256 を照合結果にかかわらず残し、版なしの旧形式の保存データも例外なく読めることを `TrainingRunRecordSchemaTests` で確認します。
- 検証(Linux・本環境で実施): 統合後の再実行（main取り込み・#105・#101/#102 を含む）で tests/worker 379件 OK(skipped 1)、tests/quality 45件 OK、`dotnet test` 802件 合格・9件 skipped・失敗0。Python の新規テストは実装前に失敗することを確認してから実装しました。C# の新規テストは実装と同時に書いたため、実装前の失敗は確認していません。
- 実装済み(#101 追補・資源 revision): `run_manifest.json` に使った資源 lock の `resource_revision`(lock ファイル名と sha256)を記録します。歌唱は `diffsinger-source.lock.json`、トークは同梱の `resource-lock.json` を使います。C# の `TrainingRunReport.ResourceRevision` は、無い・sha256 が64桁の16進でないときに `TrainingRunReportVerifier` で Failed にします(資源を特定できない実行を成功にしない)。テスト: `TrainingRunReportVerifierTests.MissingOrMalformedResourceRevision_Fails`。
- 未検証・残り: 実GPUでの学習の run_manifest の実物、IPC の要求・応答そのものへの schema_version の付与(現状は run_report の版のみで、`MlWorkerMessage.cs` は未変更)、IPC 要求への資源 revision(現状は worker が run_manifest に記録するまで。要求には載せていない)。weight manifest hash の C# 側照合は `VerifyWeightManifest` で実装済み(記録の hash と `train_weights.json` の一致、ジョブIDと入力 fingerprint の照合)。
- 要決定: `run_manifest.json` のフィールド一覧と schema_version の初期値(設計正本は項目のみで型は未定)。
- 要決定: 「weight manifest」と設計正本の `assessment.json`/`train_weights.json` の対応(同一物か別物か)。
- 要決定: 「資源 revision」の表現(固定 commit hash か、lock ファイルの ID か)。

### #102 A23 Trainerキャンセル・異常終了時の子プロセス回収を実装する

- 目的: キャンセルまたは異常終了のとき、Trainer の子・孫プロセスを残さず回収する。
- 先行: #101。
- 触るもの: `ml/worker/your_singer_ml/diffsinger_training.py`・`style_bert_vits2_training.py`・`src/process/YourSinger.Process/processing/ml/bridge/MlWorkerClient.cs`(すべて既存)。FFmpeg キャンセル実装は参照のみ(場所は不明)。PR #56 の状態は不明。
- 契約: job 状態は `TrainingJobState` の Failed/Canceled を区別して記録する(`TrainingJobRecord.cs` は既存で、両値あり)。partial log と中間成果物は診断用に残し、成功として公開しない。再実行は新 job。
- 完了条件: キャンセル後に `train_ms.py`・`scripts/train.py` の子が残らない。前 job を上書きしない。ログと利用者向けエラーが残り、モデル完成と誤表示しない。
- テスト: 自動 `TrainerCancellationTests`(sleeping fake trainer、spawned child process、強制終了、出力の未公開)と、tests/worker の対応テスト。Windows 停止・SIGTERM は OS 別 CI の範囲を確認。実GPU: 実 Trainer での回収を手動確認。
- 非目標: OS 全般のプロセスマネージャの全面書き換え。
- 要決定: タイムアウト値と猶予時間。
- 要決定: 孫プロセス回収の方式(Windows の Job Object か、別の方式か)。
- 要決定: PR #56 の知見の取り込み範囲。
- 実装済み(#102 worker 側): `process_tree.py` の `run_reclaiming` が Trainer を新しいプロセスグループ/セッションで起動し、タイムアウト(`stage_timeout_seconds`)・例外・中断のいずれでも子孫ごと終了する(Windows は `taskkill /T /F`、POSIX は `killpg`)。失敗は `run_failure.json`(kind: canceled / timeout / failed)に残し、`result.json` は書かない(成功として公開しない)。C# の `MlWorkerClient` は既にキャンセル時に `Kill(entireProcessTree: true)` でワーカーごと停止する。tests/worker `test_process_tree.py` で孫プロセスの回収を実プロセスで確認済み。
- 実装済み(#102 追補・Linux): 作業者(worker)が強制終了・異常終了しても Trainer 本体が残らないよう、Linux では Trainer の起動時に親死亡シグナル(`PR_SET_PDEATHSIG` = SIGKILL)を設定します(`process_tree.py` の `_die_with_parent`)。tests/worker `test_process_tree.py` の `WorkerAbnormalExitTests` で、SIGINT によるキャンセルで Trainer と孫が残らないこと、SIGKILL による作業者の異常終了で Trainer が残らないことを実プロセスで確認します。
- 既知の制約(#102 追補): 作業者が強制終了されたとき、Trainer の子(孫)は親を失って残り得ます。親死亡シグナルは Trainer 本体だけを対象にするためです。孫の回収は、C# 側の作業者の木ごとの停止(`MlWorkerClient`)に頼る前提で、この組み合わせは本環境では確認していません。
- 未検証(Windows): `taskkill /T /F` と Job Object による回収、Windows の停止(Kill)の挙動は、この環境では検証していません(Linux のみ実行)。実GPUの Trainer での回収も未確認です。
- 実装済み(#102 C#側): `TrainingJobRunner.RunAsync` が学習処理を挟み、Running → Succeeded / Failed / Canceled を保存する(取消済みトークンでも終了状態は保存。終了済みjobは再実行不可)。`TrainingJobRunnerTests`。
- 実装済み(連結): `TrainingExecutionService.ExecuteAsync` が Preflight → 実行可否 → 棚卸し版の照合 → Trainer 実行 → 終了状態の記録を連結する。実行不可は Trainer を起動せず Pending のまま理由を返す(Failed にしない)。`TrainingExecutionServiceTests`。
- 実装済み(配線): `DiffSingerTrainerService.AsExecution` と `StyleBertVits2TrainerService.AsExecution` が実行デリゲートを返す(計画の無いjobは worker 起動前に拒否。`TrainerExecutionBindingTests`)。
- 実装済み(トークのUI接続): `TalkTrainingPipeline.RunAsync`(棚卸し `SpeakerInventoryProvider` → GPU `HardwareProbe` → 初期重み `TalkCheckpointInventory` → 計画解決 → 学習入力の作成 → 学習 → 終了状態の記録)と、`TrainingHistoryWindow` の「待機中のトークジョブを学習」「学習を取り消す」。実行不可は学習入力もTrainerも作らずPendingのまま理由を表示する(`TalkTrainingPipelineTests`)。画面操作と実GPU学習は自動試験の対象外で未確認。
- 実装済み(歌唱のUI接続): `SingingTrainingPipeline.RunAsync`(棚卸し → GPU → 初期重み `SingingCheckpointInventory` → 計画解決 → 学習入力 → 音響入力 → 公式binarization `DiffSingerBinarizeService`(#181) → 学習 → 終了状態の記録)と、学習履歴画面の「待機中の歌唱ジョブを学習」。歌唱の事前学習重みは同梱しておらず、`checkpoints.json` が無ければ重み無し(from_scratch のみ成立、fine_tune は停止)。実行不可は入力もTrainerも作らずPendingのまま理由を表示する。画面操作・実GPU学習・実モデルでの公式binarizationは未確認。

- 実装済み(Duration段階の接続): `SingingTrainingPipeline` は `durationInput`/`durationBinarize` を渡されたとき、音響学習の後に Duration入力(#95) → variance binarization(#95) → `TrainDurationAsync` を同じjobの中で続ける(UIは両方を渡す)。Duration段階の失敗はjobをFailedにする(音響の成果は出力先に残る)。実素材・実GPUでの通し実行は未確認。
- 供給元の整理(トーク): `TrainingExecutionService.ExecuteAsync` に渡す入力のうち、現状に供給元が無いものがある: (1) `PreflightEnvironment` のGPU有無・VRAM(`HardwareProbe.DetectAsync` が nvidia-smi の搭載メモリ申告値を返す。取得失敗はCUDAなしへ倒す。学習が実際に必要とするVRAMの測定は #88 で未実装)、(2) 初期重み(ResolverCheckpoint)の棚卸し(トークは `TalkCheckpointInventory.ScanAsync` が lock の期待hashと実ファイルのhashで作る。欠落・改竄は Preflight が停止理由にする。歌唱は `SingingCheckpointInventory`)、(3) 歌唱の学習設定パス・トークのモデル名(トークは `TrainingModelNaming.ModelName`="<話者>-<job先頭8文字>" に決定。歌唱の学習設定は `binarize_diffsinger`(#181)が生成する)。供給元は揃い、`TrainingHistoryWindow` に開始/取消の操作を追加済み。実 Trainer での回収は実GPU手動確認が必要(未確認)。

### #103 A24 トークモデルの本物の読み上げ推論と結果検証を実装する

- 目的: トークモデルを固定 Style-Bert-VITS2 2.7.0 で実際に読み上げさせ、結果を検証記録に残す。
- 先行: #93、#101。
- 触るもの: `src/process/YourSinger.Process/processing/talk/` の TalkInferenceVerifier(新規)。worker の推論コマンド(新規。`main.py` が既存の入口)。`tests/worker/test_style_bert_vits2_training.py`(既存)。
- 契約: verification-and-release.md の `verification.json`(stages: checkpoint・export・inference・external_compatibility・quality。state: not_run・running・passed・warning・failed・unavailable)。Issue は not_run/failed/passed の 3 状態を挙げ、設計正本はより多い状態を持つ。WAV は job 内に保存し、artifact hash を持つ。
- 完了条件: 空 checkpoint・dummy WAV で合格しない。未学習日本語文の実読み上げが確認できる。検証不可・失敗は not_run/failed で、passed と表示しない。
- テスト: 自動(fake 推論は契約のみ): `TalkInferenceVerifierTests`(破損 wav、空 wav、runtime 欠損、句読点・拗音)。実GPU検証: 実 runtime による未学習文の読み上げ。
- 非目標: 自動 checkpoint ランキング(#105)、UI(#114)。
- 決定: 無音・長さ・短文例外の閾値と試験文は固定し、版を記録する(値は verification-and-release.md の「トークモデルの検証」)。固定リストにしたのは、同じ基準で何度でも比べられるためです。
- 実装済み(#103): worker の `verify_talk_model`(固定版の専用runtimeを子プロセスごと管理して起動し、WAVと `report.json` を残す)、C# の `TalkInferenceVerifier`・`TalkSampleInspector`・`TalkVerificationPlan`(保存されたWAVと重みを実ファイルで検査し、`verification.json` を保存)。`TalkTrainingPipeline` は学習成功後に検証し、検証の失敗・取消で学習の成功を取り消さない。テスト: `TalkInferenceVerifierTests`・`test_style_bert_vits2_inference.py`(推論は偽物で、契約と失敗境界のみ)。実runtimeでは合成音声の小さなモデルで読み上げ経路を確認済み(verification-and-release.md)。画面からの操作と、実素材の話者モデルでの読み上げ品質は未確認。

- 実装（CPU）: `your_singer_ml/style_bert_vits2_inference.py` を追加した。固定版2.7.0のruntimeと資源を確認し、CPUでモデルを読み、文ごとにWAVを書き、`inspect_wav` で復号・空・有限値・長さ（0.5〜30秒）・無音（RMS -50dBFS）を検査し、`verification.json` を保存する。単体テストは `tests/worker/test_style_bert_vits2_inference.py`（8件、合成WAVと空runtimeの契約のみ。実推論は含まない）。C#の `TalkInferenceVerifier` は未実装。
- 実行記録（CPU、4コア、15GB。GPUは未使用）:
  - 実行: `sbv2-venv/bin/python` で `synthesize_sentences` を呼び、文「きょうは、しゅっぱつします。」「駅までは歩いて十分くらいです。」「ありがとうございました、また明日。」の3文を合成した。入力3文、出力WAV 3件、`verification.json` 1件。
  - 結果: 状態 `passed`、読込 6.8秒、合計 44.8秒（文ごと約12〜14秒）。音声長は 1.49秒、2.13秒、2.17秒で、すべて非無音（RMS -14〜-15dBFS）。
  - 警告: 3件ともピーク値が 32767（16bit上限）で、クリッピングの可能性がある。今回の検査項目には含めていない。
  - 単独の推論確認（1エポック検証用checkpoint）では、推論に 19.3秒で音声 2.39秒（44.1kHz）を得た。
  - 追加した依存: `pyworld-prebuilt` を既存の `sbv2-venv` へ追加した（グローバル導入なし。公式 `requirements-infer.txt` の要求）。
- モデルと入手元（ライセンスの確認状況を分けて記録する）:
  - 基底重み: `litagin/Style-Bert-VITS2-1.0-base` revision `56b47b34cb2bbc9f750dfe64504bb6e3e213f1fb`。モデルカードにライセンス宣言が無く、**確認できていない**。
  - 検証checkpoint: 上の基底重みから、1エポック・7ステップだけ学習した `sbv2smoke_e1_s7.safetensors`（sha256 先頭 `ce4cbaf36dcf9f3c`）。学習音声 `sbv2-smoke` の出典は未確認。
  - 日本語BERT `ku-nlp/deberta-v2-large-japanese-char-wwm` revision `dfd9b4461979b281b3b9f162e50066cc88f08ed3` は CC-BY-SA-4.0。
- 未完了（A24の完了条件に対する残件）:
  - 検証に使ったcheckpointは、ライセンスを確認できる学習データと重みから作られたものではない。このため、A24の「未学習文の実読み上げ」は**動作経路の確認までで、正式な証跡とは扱わない**。
  - 公開ライセンスの学習データ（Common Voice ja、CC0）だけで学習した checkpoint を作り直し、同じ検査を通すことが必要。これは未実施。
  - 音質・内容の評価（書き起こし比較など）は未実施。
  - C#の `TalkInferenceVerifier` と `verification.json` の状態管理の接続は未実施。
  - 実GPUでの検証は対象外。

### #104 A25 歌唱モデルの実レンダリングとOpenUtau互換性検証を実装する

- 目的: 歌唱モデルの実レンダリングと OpenUtau 互換性を、独立した状態として検証する。
- 先行: #96、#101(#97 の Pitch/Variance は任意)。
- 触るもの: `src/process/YourSinger.Process/processing/singing/` の SingingInferenceVerifier(新規)。歌唱推論 Adapter(新規。場所は不明)。`tests/YourSinger.Process.Tests/DiffSingerExportTests.cs`(既存)。`DiffSingerExportValidator.cs`(既存)も関連。
- 契約: OpenUtau 0.1.565 向けに acoustic・duration・pitch・必要な variance・Vocoder・config を検査する。`verification.json` の inference と external_compatibility を独立に保存する。
- 完了条件: 必要サブモデル欠落で歌唱モデル完成としない。内部生成成功だけで OpenUtau 互換成功と表示しない。未学習歌詞+音符の実歌唱を証跡付きで残す。
- テスト: 自動 `SingingInferenceVerifierTests`(欠損 duration、必要モデル不在、音符範囲外、不正音声、内部/外部状態の独立性)。実機確認: OpenUtau 実機での読込・生成(#110)。
- 非目標: 歌唱音声の自動主観評価(研究機能)。
- 要決定: F0 追従・破綻の測定指標と閾値(設計正本は「測定できる範囲」)。
- 解消(D-15 暫定): v1 では手動で記録する(環境・手順・結果)。自動化は将来。
- 声庫の検出(#11 と共通): OpenUtau 0.1.565 は `character.txt` で声庫を検出するため、Exporter が `character.txt`(`name=` を含むUTF-8)を書き、`character.yaml` に `text_file_encoding: utf-8` を宣言します。`DiffSingerExportValidator` は両者の欠落・不備をエラーにします。内部検査の成功を OpenUtau 互換成功とは表示しません。実機での読込・レンダリングは未確認です。

#### #104 実装・検証記録（CPU、2026-12-05 時点）

- 結論: 歌唱モデル（acoustic・duration・pitch・variance）の実レンダリングとOpenUtau実機検証は**未実施**。実推論の入力に使える公開の歌唱モデルを見つけられなかったため。CPUで実行できたのは、公開ボコーダ（下記）を合成メル入力で動かす範囲だけ。
- 声の素材: 使っていない。学習データ・歌詞は入れていない。
- 探索（Hugging Face API、`/api/models?search=`）: `diffsinger`、`opencpop`、`singing-voice-synthesis`、`svs`、`acoustic`、`pc-nsf-hifigan`、`singing voice`、author=`openvpi`/`DiffSinger`（0件）。DiffSinger形式（OpenUtauのONNX一式）の歌唱モデルは見つからなかった。ESPnet系は別アーキテクチャのためOpenUtau互換の対象外。GitHub Releaseは proxy で 403（取得不可）。
- ボコーダの候補とライセンス（NOTICE・LICENSE本文で確認）:
  - `AEmotionStudio/openvpi-pc-nsf-hifigan-2025-02`: CC BY-NC-SA 4.0（LICENSE.txt・SOURCE.txt）。**使用**（ローカル検証のみ。配布しない）。
  - `Nevertree/PC-NSF-HIFIGAN`: カードは `apache-2.0` だが、NOTICE.txt は重みを CC BY-NC-SA 4.0 と記す。矛盾があるため**不使用**。
  - `DanielMarius/dms-nsf-hifigan-44-1k-hop512-128bin-2024-02`: カードは `UNKNOWN`、NOTICE は CC BY-NC-SA 4.0。出所も不明のため**不使用**。
- 保存先: `artifacts/diffsinger-models/`（Git無視）。
- 実行（CPU、sbv2-venv の onnxruntime）: `artifacts/diffsinger-models/render-check/synthetic_mel_220hz.json`。入力は 220Hz の倍音音から config どおりの log10 メル（44.1kHz・hop512・128bin）と定数 F0。出力 173 フレーム、88576 サンプル、CPU 0.63 秒。非無音 1.0、有声一致 0.977、誤差中央値 4.44 cent、F0 追従 合格、NaN・Inf なし。
- 実装（TDD）:
  - `your_singer_ml/singing_render_check.py`（新規）: 出力WAVを目標F0と照合する `measure_render`。WAV不正・非16bit・サンプルレート不一致は不合格。無音は `mostly_silent`、追従外れは `f0_tracking_failed`。測れない項目は合格にしない。閾値（一致率 0.8、誤差 50 cent、非無音 0.5、有声判定 0.6）は暫定。
  - `tests/worker/test_singing_render_check.py`（新規）: 6件。合成音で合格・半音ずれ・無音・非WAV・サンプルレート不一致・無声フレームの除外を確認。
  - `tests/YourSinger.Process.Tests/DiffSingerExportTests.cs`: 必須サブモデル欠損（acoustic・dur・linguistic・vocoder.yaml）と空の phonemes の不合格を、実エクスポート結果から確認する4件を追加。
- 実行コマンドと結果:
  - `PYTHONPATH=src/process/YourSinger.Process/processing/ml/worker <sbv2-venv>/bin/python -m unittest discover -s tests/worker`: 222 件、OK（skipped 1）。
  - `dotnet test tests/YourSinger.Process.Tests/YourSinger.Process.Tests.csproj --configuration Release --nologo --filter "FullyQualifiedName~DiffSingerExportTests" -- RunConfiguration.MaxCpuCount=1`: 6 件、合格。
  - `uv tool run --from ruff==0.14.2 ruff format` と `ruff check`: 対象2ファイル、合格。
- 未検証（ここで確認していない）:
  - OpenUtau 0.1.565 での音声生成（ヘッドレスのローダー確認は下の「OpenUtau 0.1.565 ローダー確認」節のとおり。GUI・レンダリング・resampler は未確認。互換成功とは表示しない）。
  - 学習に使っていない歌詞＋音符の歌唱レンダリング（歌唱モデルが無いため）。
  - 音素・音声の破綻の測定（今回は測定器を作っただけで、実出力には当てていない）。
  - `SingingInferenceVerifier` と `verification.json`（inference と external_compatibility を分けて保存する部分）は未実装。
  - 上の閾値は暫定。本文の「測定できる範囲」の基準は未決定のまま。

#### OpenUtau 0.1.565 ローダー確認（ヘッドレス、2026-12-05）

- 結論: OpenUtau.Core 0.1.565 のローダーで、本リポジトリの書き出し声庫は**検出されません**。原因は `character.txt` がないことです。`character.txt` を追加すると検出され、`DiffSingerSinger` は音素・dsconfig を読みました。書き出し側の修正は未実施です。OpenUtau での音声生成、GUI、resampler は未確認です。
- 対象と版: OpenUtau タグ `0.1.565`（commit a60ca5830b9064556157245d4bf8f5920d93e5f8）。比較用に `main`（ca5096d）でも同じハーネスを実行し、検出・読込の結果は同じでした。
- ライセンス: OpenUtau の LICENSE.txt は **MIT License**（Copyright (c) 2014 StAkira）です。GPL ではありません。ソースは `artifacts/` に clone し、本リポジトリへは複写していません。ハーネスは外部から参照するだけです。
- 環境: Linux コンテナ、.NET SDK 10.0.114 / runtime 10.0.14。GUI は Windows 専用で、表示環境（DISPLAY）もないため対象外です。
- 手順:
  1. `git clone --depth 1 --branch 0.1.565 https://github.com/stakira/OpenUtau artifacts/openutau-0.1.565`
  2. `dotnet build OpenUtau.Core/OpenUtau.Core.csproj -c Release -p:TreatWarningsAsErrors=false`（リポジトリ直下の Directory.Build.props が親から継承され、`TreatWarningsAsErrors=true` だと OpenUtau 側の nullable 警告で失敗するため、ビルド時に無効化しました。成功）。
  3. ハーネス `artifacts/harness/`（Git無視・リポジトリへ含めない）を `dotnet build -c Release -p:TreatWarningsAsErrors=false` し、`dotnet artifacts/harness/bin/Release/net10.0/OpenUtauHarness.dll <artifacts の絶対パス>` で実行しました。ハーネスは本リポジトリの `DiffSingerExporter` で合成ファイル（実データ・実モデルなし）から声庫を書き出し、`DiffSingerExportValidator` で検査してから、OpenUtau の `VoicebankLoader.SearchAll` と `DiffSingerSinger` で読みます。
- 結果（0.1.565、ログ `artifacts/logs/harness-run-0.1.565.log`）:
  - 本リポジトリの検証器: errors=0。
  - ケースA（書き出しそのまま）: `character.txt` なし。`SearchAll found=0`。OpenUtau は `VoicebankLoader.kCharTxt` の `character.txt` を探すため、`character.yaml` だけでは検出されません。**互換性の欠陥**です。
  - ケースB（対照: `character.txt` を追加）: `found=1`、Name=synthetic_singer、SingerType=DiffSinger、Errors=0、phonemes=2（a, k）、dsconfig は phonemes=phonemes.txt、acoustic=acoustic.onnx、vocoder=dsvocoder、predict_dur=True、use_lang_id=False、subbanks=1、otos=2、HasPitchPredictor=False、HasVariancePredictor=False。
  - dsconfig の `dur` は空です。ルートの dsconfig.yaml に `dur` はなく、`dsdur/dsconfig.yaml` に `dur: dur.onnx` があります。
  - ケースC（参考: 検出を飛ばして `character.yaml` だけで `DiffSingerSinger` を作成）: Errors=0 で、音素・dsconfig はケースBと同じ値を読みました。
  - 警告: OpenUtau の Preferences 初期化が `prefs.json` の保存に失敗するログを出します（ヘッドレス環境の副作用で、読込結果には影響しません）。"Avatar can't be found" はアイコン未設定の通知です。
- 未検証（確認していないこと）:
  - 書き出し側の `character.txt` 追加（現状は検出されないため、互換成功とは表示しません）。修正は別途 TDD で扱います。
  - ONNX セッションの生成（acoustic・dur・linguistic・vocoder の実読込）、フォネマイザー（dsdur 経由）、推論・レンダリング、resampler、GUI。合成モデルはダミーのバイト列のため、モデルは読んでいません。
  - 学習に使っていない歌詞＋音符による歌唱レンダリングと、音素・音声の破綻の測定。

### #105 A26 複数Checkpointを比較して最良候補と根拠を保存する

- 目的: 複数 checkpoint を実測指標で比較し、最良候補と根拠を保存する。
- 先行: #103、#104。
- 触るもの: `src/process/YourSinger.Process/processing/training/CheckpointEvaluationService.cs`(新規。設計正本に提案名の言及あり)。`src/data/YourSinger.Data/models/` の検証 record(新規)。`tests/YourSinger.Process.Tests/CheckpointEvaluationTests.cs`(新規)。
- 契約: 発音・類似度・音程・歪みなど計測済み指標で比較する。未計測は 0 にも満点にもしない。比較不能なら自動 best を保留し、候補を提示する。ユーザー選択と自動推薦の根拠、checkpoint hash、入力文を永続化する。
- 完了条件: 実測根拠があるときだけ最良を選ぶ。最後の epoch を無条件に最良としない。選定前の checkpoint を削除・上書きしない。
- テスト: 自動 `CheckpointEvaluationTests`(3 候補、1 破損、全測定不能、同点、異なるターゲット、比較方法 version 変更)。実GPU検証はなし。
- 非目標: 推論 Backend の変更。
- 要決定: 指標の一覧、各指標の重み、比較方法 version の形式(設計正本は「Backend 固定の評価設定と weight を文書化」と述べるのみ)。
- 要決定: 同点時の扱い(保留か、決定的な順序か)。
- 解消(A26 固定仕様): 指標・重み・比較版・同点の扱いは下の「#105 固定仕様」で確定し、実行前に文書化した。実行結果は「#105 実行結果」に記録する。

#### #105 固定仕様（実行前に確定。評価集合 `cvja-test-heldout-v1`・指標 `checkpoint-compare-v1`・規則 `rule-v1`）

- 位置づけ: 実行より前に固定する仕様です。結果を見て値を変えて再実行しません。変更する場合は版（指標版・規則版）を上げ、旧結果と直接比べません。
- 比較対象: #109 のCPU完走で作った2方式のcheckpointです（`fine_tune` の `cvja_fine_tune_e10_s220`、`from_scratch` の `cvja_from_scratch_e10_s220`）。どちらも1個のcheckpointです。
- 比較条件キー: `eval_set_id`・`metric_set_version`・`target`（`sbv2-cvja-cpu-subset`）の3つです。キーが一致しない候補は比較せず、理由を残して不適格にします。
- 評価集合: Common Voice 8.0 ja の test 分割（4,483件、公開データ）から作ります。#109 の学習40件（`records.json` の index）を除き、書き起こしが8〜30字で仮名・漢字・英字を含むものを対象にします。乱数シード105で並べ、参照音声が1〜12秒のものを先頭から10件採ります。採った index・書き起こし・参照音声のsha256から `eval_set_hash` を作って記録します。
- 合成: 公式 Style-Bert-VITS2 2.7.0（`d8148f3090ee5038ca7b4e4b327116c64467f952`）の `TTSModel` を CPU で読み、言語 JP・既定の推論設定（話速・ピッチの変更なし）で、各書き起こしを1回ずつ合成します。

測定（文ごと）:

- `decodable`: 出力WAVを標準 `wave` で復号できるか。
- `nonfinite_samples`: 公式の変換（peak正規化とint16化）の前の float 出力にある NaN・inf の要素数。
- `duration_s`: 出力の長さ（秒）。
- `rms_dbfs`: int16 のRMS（フルスケールを0 dBFS とする）。
- `clip_rate`: |標本| ≥ 32767 の割合。公式変換が最大値を32767へ正規化するため、モデル内部の音割れは検出できません。
- `mel_dtw_distance`: 同じ書き起こしのCV参照録音との距離（単位: ln）。16kHzに揃え、両音声をRMS -20 dBFS に正規化します。80 bin の log-mel（n_fft 512、窓 400、歩幅 160、0〜8kHz、`ln(max(x, 1e-5))`）を作り、フレーム間のL1距離を全域DTWで整列します。累積距離を両系列の長さの和で割った値で、小さいほど近いです。
- `duration_ratio`: 出力長 ÷ 参照長。参考値で、順位には使いません。

ゲート（文ごと。1文でも外れると候補全体を不適格にします）:

- `decodable` が真。
- `nonfinite_samples` が 0。
- `duration_s` が 0.5〜30 秒。
- `rms_dbfs` が -40〜-6 dBFS（無音もここで除外します）。
- `clip_rate` が 0.001 以下。

候補の状態:

- `broken`: 読み込みか推論で例外が出た候補です。不適格にし、例外の要約を理由に残します。
- `not_run`: いずれかの文で `mel_dtw_distance` を計算できない候補です（参照欠損など）。0にも満点にもしません。
- `rejected`: `broken`、またはゲートのいずれかに不合格の文がある候補です。
- `eligible`: 上記以外の候補です。`score` は10文の `mel_dtw_distance` の平均です（小さいほど良い）。

規則 `rule-v1`:

1. 比較条件キーが一致しない候補は不適格にします（理由: 比較条件が違う）。
2. 不適格の候補は順位に入れず、理由を残します。
3. `not_run` の候補が1つでもあれば、順位は表示しますが自動 best は保留（`selected` を null）にします。
4. 合格候補が0件なら選定せず、保留にします。
5. 合格候補が1件なら、それを選びます。根拠に「比較対象が1件」と残します。
6. 合格候補が2件以上なら `score` の昇順に並べます。1位と2位の差が 0.01 以下なら同点として自動 best を保留にします。それ以外は1位を選びます。
7. 最後の epoch・ファイル名・学習時刻は判定に使いません。checkpoint は読むだけで、削除も上書きもしません（実行前後の sha256 で確認します）。

保存（`comparison.json`、版1）: 評価集合の ID と hash、指標版・規則版・比較条件キー、閾値、候補ごとの checkpoint 名・sha256・mode・状態・理由・文ごとの測定値と平均、順位、選定結果または保留理由、入力文一覧、実行環境（公式ソースの revision、CPU）、未測定の項目。
ユーザーが候補を選んだ場合は `apply_user_selection` で `user_selection`（選んだ候補・理由・自動推薦の結果）を自動推薦と分けて残します。合格していない候補は選べません。

未測定（この単位では測らないもの）: 自然さ、話者類似度、発音の正しさ（ASR照合なし）、音高（F0）の正確さ、目標質感（classic・natural 等）との一致、聴感、モデル内部の音割れ、別話者・別素材への汎化、GPU 学習。これらは評価の根拠に使いません。

#### #105 実行結果

- 実行条件: 2026-12-05、CPU（GPUなし）、公式 Style-Bert-VITS2 2.7.0（`d8148f3090ee5038ca7b4e4b327116c64467f952`）。入力は #109 の CPU 完走 checkpoint 2 個（`fine_tune`、`from_scratch`、各1個、いずれも `e10_s220`）。固定仕様は実行前に上の文書へ書き、実行中に変えていません。
- 実行コマンド: `artifacts/sbv2-venv/bin/python tools/dev/checkpoint_compare_run.py --runtime <source> --parquet <test parquet> --checkpoint-root artifacts/sbv2-cpu-completion --run-dir artifacts/checkpoint-compare/cvja-test-heldout-v1`。
- 評価集合: `cvja-test-heldout-v1`、10文、eval_set_hash 先頭 `c27b8138482f`（全体は `comparison.json`）。行番号は 3037・1689・2982・4138・502・9・1525・2626・4016・2923。
- 結果（指標の平均距離は小さいほど近い。単位 ln）:

| 候補           | 状態             | 平均距離 | 文ごとのゲート | 順位 |
| -------------- | ---------------- | -------- | -------------- | ---- |
| `fine_tune`    | 合格（eligible） | 1.0388   | 10/10 文合格   | 1    |
| `from_scratch` | 合格（eligible） | 2.3441   | 10/10 文合格   | 2    |

- 判定: 1位と2位の差は 1.3053 で、同点の許容 0.01 を超えたため、`fine_tune` を自動 best として選定しました（`decision: selected`）。不適格・未計測の候補はありません。
- 測定値の範囲: 長さ 1.37〜4.41 秒、RMS は `fine_tune` が -22.2〜-15.5 dBFS、`from_scratch` が -13.7〜-10.9 dBFS、音割れ率は最大 1.7e-5（上限 0.001 以内）、NaN/inf は 0 個。出力長÷参照長は `fine_tune` が 0.59〜0.93、`from_scratch` が 0.40〜0.74 で、参考値として記録しましたが順位には使っていません。
- checkpoint: 実行前後の sha256 は両方とも一致しました（読み取りのみ）。
- 健全性確認（判定には使っていません）: 同じ参照音声同士の距離は 0 でした。異なる文の参照音声同士（90組）の距離は平均 1.4046、最小 0.9272、最大 2.1752 でした。`fine_tune` の 1.0388 は異なる文の下限に近く、`from_scratch` の 2.3441 は上限の付近にあります。距離の絶対値は品質の水準を示さず、2候補の相対的な近さだけを示します。
- 解釈の限界: 参照はCommon Voiceの別の話者の録音である可能性があり、話者の一致は確認していません（parquetに話者IDがありません）。1回の実行・10文だけなので、ばらつきは測っていません。したがって「`fine_tune` が選ばれた」は、この指標で参照に近いという測定結果であり、良い音声だという判定ではありません。
- 未測定: 自然さ、話者類似度、発音の正しさ（ASR照合なし）、音高（F0）の正確さ、目標質感（classic・natural 等）との一致、聴感、モデル内部の音割れ（公式の最大値正規化の後しか見えない）、別話者・別素材への汎化、GPU学習。これらは評価の根拠に使っていません。
- 保存先（Git無視のartifacts）: `artifacts/checkpoint-compare/cvja-test-heldout-v1/comparison.json`（順位・候補ごとの測定値・規則・入力文）、各文のWAV（`fine_tune/`・`from_scratch/`）、実行ログ `artifacts/checkpoint-compare-run.log`。

### #106 A27 日本語UIで学習方式・素材重み・モデル検証を操作できるようにする

- 目的: #112〜#114 の UI を統合確認し、フォルダ入力から試聴までの操作を確認する(実装は持たない)。
- 先行: #112、#113、#114。
- 触るもの: なし(確認のみ)。追加変更は #112〜#114 に戻す。
- 状況(未完了): 学習方式(自動/追加学習/最初から新規学習)の画面選択は既存の要求(mode)へそのまま渡ることを自動テストで確認した(`TrainingPlanPreviewTests`)。素材重みは #113、モデル検証は #114 の画面が担当する。フォルダ入力から試聴までの実UI操作の統合確認は、この環境(Linux)では未実施のため完了にしない。
- 契約: 記載なし。
- 完了条件: 実 UI の統合テストと手動確認で、環境・入力・結果を記録する。同一素材を事前仕分けせず歌唱・トーク両 job に振り分けられる。旧学習履歴と再作成が壊れず、未検証を完成と誤表示しない。
- テスト: 自動の統合テストと手動確認(UI 自動化の有無は Issue に記載なし)。実素材での確認を含む。
- 非目標: 画面個別の開発。
- 要決定: 統合テストの自動/手動の分担と、使う実素材。
- 解消(implementation-plan A27): #106 の先行は #112、#113、#114 の3つのUIだけで、#139 と #136/#137 の画面は対象外。

### #107 A28 重み・学習方式・自動振り分け・失敗系の自動E2Eを整備する

- 目的: CI で契約破損と偽成功を検出する自動 E2E を整備する。
- 先行: #85、#86、#91、#92、#93、#94、#101(implementation-plan A28)。cancel の試験は #102 の成果を使うが、#102 を先行には置かない。
- 触るもの: `tests/YourSinger.Process.Tests/`(既存。学習統合テストは新規ファイル)。`tests/worker/`(既存)。`.github/workflows/build.yml`(既存。既存構成内で確認)。
- 契約: 合成 fixture(混在音声、複数話者、低品質だが希少な音素)で、ジョブ生成から weight manifest、backend 要求、結果検証状態まで通す。
- 完了条件: 契約破損と偽成功を CI が検出する。Source/Manual override 更新で必要な後段以外を再実行しない。各失敗が利用者向け状態に保存される。fake worker の成功を実モデル生成と説明しない。
- テスト(目標の一覧。現状は下の「実装済み」を参照): 自動(train_weight 変更で snapshot 変更、mode 違いで fingerprint 変更、replay、malformed response、cancel、未知 confidence、未校正 MFA、誤話者、破損、除外)。外部 GPU 学習は CI から分離し、実GPU検証は #109/#110。
- 非目標: 実 GPU での学習完走(Issue 本文は「A29 へ分離」と記載)。
- 解消(D-10): 実GPU完走の実体は #109・#110・#111(A30〜A32)。
- 解消(#107 の実装): 追加の job は置かず、`build.yml` の既存 dotnet job で実行する。
- 実装済み(#107 のトーク経路): `TrainingContractE2ETests` が、混在した合成素材(対象話者の発話・歌唱、別話者の発話)からジョブ作成、本番の `TalkTrainingPipeline`、重み一覧、worker要求、実行記録の照合、保存し直したジョブまでを通す。workerだけを代替にし、異常終了・非JSON応答・worker側のエラー応答・実行記録なし・旧形式の実行記録・別ジョブの記録・モード違い・等重み・別の重み一覧・成果物hash違い・trainerの終了コード非0は理由つきの失敗、取消は取消、終了したジョブの再実行は拒否になることを確認する。代替workerの成功は初期重み未観測の `unverified` で、実モデルの生成を意味しない。CIは既存の `build.yml` の dotnet job で実行する(追加の job は置かない)。`TrainingOverrideRerunTests` が、素材の差し替え・話者の手動除外・歌詞の手動修正の各段で、特徴抽出の区間ごとの呼出回数と学習入力の指紋を記録し、再実行されるのは影響を受けた区間だけ、話者除外では特徴抽出が再実行されず指紋だけが変わり、変更なしでは何も再実行されないことを確認する。歌唱の通しは `TrainingContractE2ETests.SingingMixedMaterialFlowsFromJobToVerificationState` で確認する(`[Fact]` で実行し、通過する)。`SpeakerInventoryProvider.BuildAsync` は `F0Provider = TrainingF0Reader.Read` を渡し、実行時の音域数を実測F0から数える。以前は `F0Provider` が無く音域数が常に0になり、歌唱の基本方式が前提確認で選ばれなかった。破損素材の通し(完了内容): 計画時に壊れた音声が例外で止まらず、`MfaMeasurementValidator.IsAudioReadableAsync` で読めない区間として判定され、評価に `unreadable_audio`(excluded)として保存される。`TrainingContractE2ETests.BrokenAudioIsSavedAsUnreadableAudio` は、評価の保存から学習の成功まで通り、期待値は Succeeded で確定している(設計どおり読めない区間を excluded/unreadable_audio として除き、残りの eligible 区間で学習を続行する。docs/design/packets/training-a01-a19.md)。AutoCorrection 有効時も対応済み(完了): `PitchFeatureCompletionService.ApplyAsync` は、補完の前に `MfaMeasurementValidator.IsAudioReadableAsync` で音声を確かめ、読めない区間は例外にせず補完対象から外す(記録は既存の `CorrectionState.Rejected` と理由 `unreadable_audio`、補完結果は保存しない)。テスト: `PitchCompletionTests.BrokenAudioIsExcludedFromCompletionWithoutThrowing`(CPUのみ)。
- 代替しているもの(#107): worker、GPU情報、初期重みファイルの棚卸し。棚卸し本体は `TalkCheckpointInventoryTests` が確認する。
- #107 で通しとして確認済み(`TrainingContractE2ETests`): train_weight 変更で素材のsnapshot・学習入力の指紋・学習器の重み一覧が変わること(`TrainWeightChangeChangesSnapshotAndTrainingInput`)、学習方式の違いで学習入力の指紋と契約の指紋が変わり素材のsnapshotは変わらないこと(`TrainingModeChangeChangesInputFingerprintButNotSnapshot`。from_scratch は固定版のトークが未対応のため停止理由を確認)、未知の信頼度・未校正 MFA が値なしの状態で評価に保存されること(`MaterialProblemsAreSavedAsUserVisibleState`)。破損素材は上記の完了内容(評価の保存まで)と未決定の期待値を参照。
- #107 追補（別話者の通し）: `TrainingContractE2ETests.WrongSpeakerSegmentIsExcludedFromTalkTraining` が、別話者の発話を含む素材で代替workerの学習を実行し、重み一覧と学習要求に別話者の区間が無く、対象話者の評価にも載らないことを確認する。未実装（設計判断待ち）: 利用者が確認した誤話者（`ConfirmedWrongSpeakerSegmentIds`）を学習パイプラインへ渡す配線が無く、確認済みの誤話者除外は評価へ保存されない。供給元（補正・内容分類の保存先）を決めてから、`wrong_speaker` の保存を試験する。

### #108 A29 実GPUとクリーンWindows配布物で歌唱・トーク両モードをE2E検証する

- 目的: 分割済みの実 GPU・配布・UI・CI の証跡を照合し、v1 学習品質の完成可否を判定する(実装は持たない)。
- 先行: #109、#110、#111、#106、#107、#99、#100(implementation-plan A29)。チェックリストの #128 は完了判定に含めない(D-11)。
- 触るもの: なし(照合のみ)。
- 契約: 各検証の固定モデル revision、入力 fingerprint、weight manifest、checkpoint hash、結果音声 hash、未検証項目を保存する。
- 完了条件: 単体、実 GPU、外部ソフト互換、クリーン配布の証跡を分けて明示する。どれかが失敗・未実施なら「v1品質要件完了」としない。すべて通過した場合のみ #79 の学習品質要件を完了とする。
- テスト: 自動テストなし。手動の照合チェックリスト(Issue 本文のとおり。verification-and-release.md のリリース用チェックリストと対応づける)。
- 非目標: 新しい学習器や UI の実装。
- 解消(D-11 暫定、implementation-plan A29): 含めない。学習E2Eの受入は #108 に閉じ、精度向上は #116 の別軸で評価する。
- 要決定: 実素材(歌唱のみ・発話のみ)の入手元と権利状態の管理方法。

### #109 A30 実GPUでSBV2の追加学習/新規学習を実素材で完走確認する

- 目的: 同じ話者の実音声で `fine_tune` と `from_scratch` を別 job で実学習し、推論まで確認する。
- 先行: #93、#91、#103、#102(implementation-plan A30。#101 は #93 経由)。
- 触るもの: 非公開実素材プロジェクト(リポジトリ外)。`docs/implementation-v1-11.md`(既存)の実行記録。トーク用 GPU 実行手順とログ manifest(新規。公開できる範囲のみ)。
- 契約: GPU・VRAM・ドライバーと固定 SBV2 資源 hash を記録する。実際の initialization と weight 消費 report を 2 方式で比較する。未学習文を合成し、音声 hash・異常・失敗理由・検証 status を記録する。
- 完了条件: 2 方式の学習と推論の証跡が揃い、偽 fallback がない。失敗時も checkpoint 未完成と未検証を区別する。素材と話者情報を公開 Git に載せない。
- テスト: すべて実GPU・実素材の手動検証(自動化できない)。自動化できる補助: GPU 不足の警告、Pretrained 欠損、実 job 再作成、低品質な希少音素の採用。
- 非目標: 歌唱学習、Windows 配布パッケージ作成。
- 待ち(D-14 暫定): #109・#110 で実測した環境を記録した後に確定する。
- 解消(D-14 暫定): 公開してよい証跡は hash・指標・環境の要約まで。ログ全文と素材は非公開。

#### CPU完走の実行記録（GPUなし・公開データ・2026-12-05）

- 位置づけ: GPU実機の完走ではない。GPUが無いこの環境で、CPU経路が「学習→チェックポイント→推論」まで完走することを確認した。GPUでの時間・VRAM・実機E2Eは未実施（別途、実GPUで要確認）。
- 素材: Common Voice 8.0 日本語の `test` 分割（`artifacts/datasets/common_voice_8_ja/test-00000-of-00001.parquet`、4,483件）。CC0と指定されているが、同梱のライセンス文書はなく、HFのデータセットカードはこの環境から取得できなかった（401）。ライセンスは未確認のまま「CC0（利用者指定）」として扱う。
- 話者: parquetに話者IDが無いため、40件を**単一の話者名 `cv_ja_subset` に割り当てた**（実際は複数話者の混在）。音質の評価ではなく完走確認としてのみ使う。
- 抽出: 書き起こしが8〜30文字で仮名・漢字・英字を含む発話から、シード109の乱数で40件を選ぶ（`select_indices`）。音声はffmpegで44.1kHz・モノラル・16bitへ変換。
- 固定資源: 公式ソース `Style-Bert-VITS2 d8148f3090ee5038ca7b4e4b327116c64467f952`（AGPL-3.0）。事前学習重み `litagin/Style-Bert-VITS2-1.0-base`（G_0/D_0/DUR_0）、BERT `ku-nlp/deberta-v2-large-japanese-char-wwm`（cc-by-sa-4.0）、話者埋め込み `pyannote/wespeaker-voxceleb-resnet34-LM`（ライセンス未確認）、WavLM `microsoft/wavlm-base-plus`（カードでのSPDX未確認）。
- 公開再配布の制約は、この検証のローカル実行には適用しない（配布物へ同梱する場合だけ別途確認する）。素材・話者情報・artifactsはGitへ入れない。
- 実行コマンド（同じ入力で再現できる）:

```
artifacts/sbv2-venv/bin/python tools/dev/sbv2_cpu_completion_run.py \
  --trainer <abs>/artifacts/style-bert-vits2-source/d8148f3090ee5038ca7b4e4b327116c64467f952 \
  --python <abs>/artifacts/sbv2-venv/bin/python \
  --parquet <abs>/artifacts/datasets/common_voice_8_ja/test-00000-of-00001.parquet \
  --root <abs>/artifacts/sbv2-cpu-completion --mode fine_tune|from_scratch --count 40 --epochs 10
```

- 学習量: 40件・batch_size 2・epochs 10。公式のlength bucketサンプラーで1エポック22バッチとなり、全体220ステップ（`e10_s220`）。
- 初期化: `fine_tune` は事前学習重み(G_0/D_0/DUR_0)を読み込んだ（train_ms.logで確認）。`from_scratch` は事前学習重みを置かず、data/modelsを空で始めた（train_ms.logに初期重み無しの警告を確認）。
- 実行時間（CPU 4コア・15GB、GPUなし）: fine_tune 合計962.4秒（うち train_ms.py 929.6秒）。from_scratch 合計716.6秒（うち train_ms.py 683.9秒）。
- 成果物: `artifacts/sbv2-cpu-completion/<mode>/job/model_assets/cvja_<mode>/cvja_<mode>_e10_s220.safetensors`（約190MB）、`config.json`、`style_vectors.npy`（1,152B）。
- 推論確認: 公式TTSModel経路でsafetensorsを読み込み（CPU、1.7秒）、「今日は天気がいいので、公園へ散歩に行きました。」を合成。fine_tune は 3.73秒・164,352サンプル・44.1kHz、from_scratch は 2.90秒・128,000サンプル・44.1kHz。NaN/infなし、クリップ率は約6e-6（1サンプル前後）。wav sha256 は fine_tune `37fe2ece…2fb3`、from_scratch `3229788d…03e36`。
- 注意: 音声の聞き取り評価・話者類似度の評価は未実施。40件・220ステップでは学習量が極めて少なく、from_scratch の音質は実用にならないと見込む（完走の確認のみ）。
- 未実施: GPU実機の学習（時間・VRAM・ドライバー）、実素材（非公開）での学習、学習後の聴感・品質評価、Windows配布物での実行。

### #110 A31 実GPUでDiffSingerの追加学習/新規学習と歌唱生成を完走確認する

- 目的: DiffSinger の `fine_tune`/`from_scratch` を実学習し、歌唱 WAV と OpenUtau 実機の互換を確認する。
- 先行: #92、#94、#96、#102、#104(implementation-plan A31。#101 は #104 経由)。
- 触るもの: 非公開実歌唱素材。`docs/implementation-v1-10.md`(既存)の実行記録。歌唱実機検証ログ manifest(新規)。
- 契約: 固定 DiffSinger/OpenUtau・MFA 資源(`diffsinger-source.lock.json` は `src/process/YourSinger.Process/processing/ml/worker/resources/` に既存)と GPU 条件を記録する。acoustic・duration・必要資源と weight の使用を 2 方式で検証する。
- 完了条件: 2 方式の完走、歌唱 WAV、OpenUtau 実機結果の証拠。不完全な音響モデルだけを歌唱モデル完成と呼ばない。失敗条件と未対応音域を記録する。
- テスト: すべて実GPU・実機の手動検証。補助の自動テスト: 無音/低 F0、MFA 保留、duration 欠損、checkpoint 破損、OpenUtau ロード失敗。
- 非目標: トーク学習、Windows リリース配布確認。
- 要決定: 検証する音域・歌詞・音符の範囲。
- 一部解消(D-15 暫定): 手動で環境・手順・結果を記録する。実施環境の指定は正本に無い(不明)。

### #111 A32 クリーンWindows配布物で単一起動・内蔵Trainer・検証表示を確認する

- 目的: クリーン Windows で `YourSinger.exe` が単独起動し、内蔵 Trainer と検証表示が動くことを確認する。
- 先行: #109、#110、#114、#74。
- 触るもの: `tools/build_windows_distribution.ps1`(既存)の検証のみ。`docs/ml-worker-distribution.md`(既存)への手順追記。配布 UI の確認記録(新規)。
- 契約: 完成配布物の hash を固定する。署名・attestation の未完了は未完了として記録する。第三者モデルのライセンスと NOTICE を確認する。
- 完了条件: pip/.NET のインストールや worker の手動起動を要求しない。resource path の破損と初回ネットワーク依存がない。
- テスト: 手動(クリーン Windows 環境): 初回起動、worker 起動失敗、DLL 欠損、モデル欠損、zip 分割統合とハッシュ照合。自動化できる範囲は Issue に記載なし。
- 非目標: 素材の 4 学習経路の完走(#109/#110)。
- 一部解消(D-16 暫定): 署名の検証は含めず、起動・runtime・Trainer の内蔵確認に絞る。PR #74 の現在の状態は未確認(不明)。
- 要決定: クリーン Windows の用意方法(VM か実機か)。

### #112 A33 日本語UIに目的・質感・素材量に応じた学習計画を追加する

- 目的: 生成目的と目標質感を先に選び、素材量と推奨学習計画を提示する。
- 先行: #84、#88(implementation-plan A33)。#132、#133、#134 は #88 経由で先行する(§10)。本文は #136、#137 も参照するが、依存には置かない。
- 触るもの: `src/ui/YourSinger.App/MainWindow.axaml`・`MainWindow.axaml.cs`(学習設定部分のみ。既存)。`TrainingJobRecord.cs`(既存。mode の保存)。
- 契約: 選択順は 生成目的(トーク/歌唱/両方)→ 目標声質・質感 → 任意の参考音声。発話教師量・歌唱教師量・声質参照量と、用途別の推奨工程、各段階の初期化方式を表示する。手動の初期化モード(自動/追加学習/最初から新規学習)は高度な設定に残す。選択 mode は job 作成時に保存し、再作成で保持する。
- 完了条件: 目的と質感を維持し、Auto が何をどの素材から学習するか説明する。unsupported を無言で別方式に変換しない。
- テスト: 自動(UI ロジック): `TrainingPlanUiStateTests`(歌唱のみ素材で「トーク+歌唱風」、発話のみで「歌唱+話し声風」、Both で別質感、再作成、未対応 GPU、checkpoint 欠損、入力値の保存)。手動: 画面表示の確認。
- 実装状況: ジョブ作成前に、チェックした話者の現在の素材から素材量と推奨計画を表示します。任意の参考音声は同じ話者の手本として選べますが、既存のジョブ要求に保存先がないため、計画表示だけに出し、ジョブへの保存は未接続です(IPC契約は変更していません)。
- 非目標: 素材 weight の表示(#113)、生成サンプル試聴(#114)、Mod の管理(#139)。
- 解消(D-01): `auto` は段階的な候補計画で、各工程が自分の `resolved_training_mode` を持つ。
- 一部解消(implementation-plan A33、§10): 依存ヘッダには #136・#137 を加えない。プリセット表示部分を #139 側に寄せるかは D-03(待ち)に従う。

### #113 A34 日本語UIに低品質採用・除外理由・区間Weightを表示する

- 目的: 用途別の採用・除外件数と、区間の Q/U/weight、reason_codes を日本語で表示する。
- 先行: #83、#85。
- 触るもの: `src/ui/YourSinger.App/MainWindow.axaml`(品質/素材欄)・`MainWindow.axaml.cs`(採用区間表示のみ)。どちらも既存。
- 契約: contracts-and-weighting.md §1 の `assessment.json`(eligibility: eligible/needs_review/excluded、quality.status、`reason_codes`、`training_weight`)を表示源とする。件数区分は 採用・低品質だが採用・needs_review・除外。未計測・未校正の confidence を 0% 品質と見せない。ユーザーが話者・分類・採用を修正する導線を維持する。
- 完了条件: 低品質で重みを持つ区間を確認できる。全件が品質のみで強制除外されない。
- テスト: 自動(表示モデル): `AssessmentDisplayTests`(eligible 低 Q、有用な高 U、unknown、needs_review、user override、用途別の数値)。手動: 画面確認。
- 非目標: Trainer 本体への weight 適用、学習モード UI。
- 要決定: `reason_codes` の日本語文言の一覧と所有者(contracts-and-weighting.md はコード例のみ)。
- 要決定: 「低品質だが採用」の判定に使う Q の境界(設計正本に境界の定めなし)。

### #114 A35 日本語UIに学習後の検証状態と実音声試聴を追加する

- 目的: 学習後の検証状態を別々に表示し、保存済みテスト音声を試聴できるようにする。
- 先行: #103、#104、#105。
- 触るもの: `src/ui/YourSinger.App/MainWindow.TrainingHistory.cs`・`TrainingHistoryWindow.axaml`(既存)。音声試聴の UI processing(必要最小限。新規)。
- 契約: `verification.json` の各 stage を表示源とする。学習完了、checkpoint 検査、推論試験、外部互換、品質を別状態で表示する。sample WAV は ProjectWorkspace の正しい成果物から読み込む。検証記録のない旧 job は「未検証」と表示する。
- 完了条件: 失敗・未検証を「利用可能」に偽装しない。checkpoint 候補と選定理由を提示し、未評価なら選定保留を表示する。
- テスト: 自動(表示モデル): `VerificationDisplayTests`(検証未実施、失敗、Warning、正常 sample、ファイル欠損、旧 history)。手動: 実際の再生。
- 非目標: 実推論処理(Issue 本文は「A24/A25」と記載)。
- 要決定: 設計正本の区分(学習中/学習完了・検証待ち/生成試験中/利用可能/注意あり/検証失敗)と、Issue の 5 状態の対応づけ。
- 要決定: 試聴の再生手段(UI 層での音声再生ライブラリ)。

## 要決定一覧

各節の要決定を Issue 番号つきで再掲します。

- #99 A20: 適応入力組立の担当クラス名と配置(新規クラスか、既存 `DiffSingerAcousticInputService` の拡張か)。
- ~~#99 A20: Issue が参照する「A19」に当たる Issue 番号(#98 か別か)。~~ → (解消 D-10。上の節を参照)
- #99 A20: 「本人声質・目標 texture への適合」の測定指標と合格基準。
- ~~#99 A20: Backend 非対応のとき、別 Issue 化した時点で本 Issue を完了とするか。~~ → (解消 D-09。上の節を参照)
- ~~#100 A21: 固定 SBV2 に声質条件付けの能力が無い場合、別 Backend を採用するか、unsupported で完了とするか。~~ → (解消 D-09。上の節を参照)
- #100 A21: 「texture を満たす」の評価指標と基準(#99 と共通化するか)。
- #101 A22: 「資源 revision」の表現(固定 commit hash か、lock ファイルの ID か)。
- #102 A23: タイムアウト値と猶予時間。
- #102 A23: 孫プロセス回収の方式(Windows の Job Object か、別の方式か)。
- #102 A23: PR #56 の知見の取り込み範囲。
- ~~#103 A24: 無音・長さ・短文例外の閾値。~~ → (解消。#103 の節を参照)
- ~~#103 A24: 検証に使う日本語文の数と出所。~~ → (解消。#103 の節を参照)
- #104 A25: F0 追従・破綻の測定指標と閾値(設計正本は「測定できる範囲」)。
- ~~#104 A25: OpenUtau 実機検証を自動化するか、手動記録のみか。~~ → (解消 D-15 暫定。上の節を参照)
- #105 A26: 指標の一覧、各指標の重み、比較方法 version の形式(設計正本は「Backend 固定の評価設定と weight を文書化」と述べるのみ)。
- #105 A26: 同点時の扱い(保留か、決定的な順序か)。
- #106 A27: 統合テストの自動/手動の分担と、使う実素材。
- ~~#106 A27: #139(Mod UI)と #136/#137 の画面が統合確認の対象かどうか。~~ → (解消 implementation-plan A27。上の節を参照)
- ~~#107 A28: 「A29へ分離」の指す先が #108(A29)か #109/#110 か(実 GPU 完走は #109/#110 に当たる)。~~ → (解消 D-10。上の節を参照)
- ~~#108 A29: #128(解析精度の複数モデル協調)を依存に含めるか、完了判定から外すか。~~ → (解消 D-11 暫定。上の節を参照)
- #108 A29: 実素材(歌唱のみ・発話のみ)の入手元と権利状態の管理方法。
- #109 A30: 対象 GPU の最低条件(VRAM)と素材量。
- ~~#109 A30: 公開してよい証跡の範囲(hash のみか、ログ抜粋を含めるか)。~~ → (解消 D-14 暫定。上の節を参照)
- #110 A31: 検証する音域・歌詞・音符の範囲。
- ~~#110 A31: OpenUtau 実機検証の実施環境と記録形式。~~ → (一部解消 D-15 暫定。上の節を参照)
- ~~#111 A32: #74 の状態と、署名未完了を許容して確認するか。~~ → (一部解消 D-16 暫定。上の節を参照)
- #111 A32: クリーン Windows の用意方法(VM か実機か)。
- ~~#112 A33: Auto の定義。設計正本は fine_tune/from_scratch の二択、Issue は複数工程の計画(正本の更新は PR #135 側)。~~ → (解消 D-01。上の節を参照)
- ~~#112 A33: 依存ヘッダに #136・#137 を加えるか、プリセット表示部分を #139 側に寄せるか。~~ → (一部解消 implementation-plan A33 と D-03。上の節を参照)
- #113 A34: `reason_codes` の日本語文言の一覧と所有者(contracts-and-weighting.md はコード例のみ)。
- #113 A34: 「低品質だが採用」の判定に使う Q の境界(設計正本に境界の定めなし)。
- #114 A35: 設計正本の区分(学習中/学習完了・検証待ち/生成試験中/利用可能/注意あり/検証失敗)と、Issue の 5 状態の対応づけ。
- #114 A35: 試聴の再生手段(UI 層での音声再生ライブラリ)。

- 実装済み(A34 区間評価の表示・#113): `TrainingAssessmentPresenter` が区間評価を「採用・低品質だが採用(Q測定済みで0.5未満かつ重み>0)・要確認・除外」の件数と、区間ごとの品質・有用度・重み・理由の日本語1行に整形する。未計測・未校正は0%と見せず状態名で示す。品質タブの第3列に全ジョブ分を表示(200行まで)。用途別(talk/singing)は評価のTargetごとの行。画面上の見た目と、ユーザーが話者/分類/採用を直す導線の追加は未確認・未実装(既存の導線は変更なし)。

- 実装済み(A33 学習計画の選択・#112 の一部): `TrainingPlanSelection` が、用途(talk/singing)に対応する質感だけを選択肢にし(実現状態は表示のみで選択を妨げない)、選んだ質感と初期化モードをそのまま `TalkOptions`/`SingingOptions` に保存する。既定のままなら従来どおり null。解決済み計画は工程ごとの初期化方式(学習済み重み/ランダム初期化)・警告・停止理由を日本語で説明できる。学習タブに質感の選択と高度な設定(初期化モード)を追加。素材量(発話/歌唱/声質参照)の表示、参考音声の指定、旧ジョブ再作成時の保持、計画説明の画面表示は未実装。画面の見た目は未確認。

- 実装済み(A33 計画の画面表示・#112 の続き): 学習履歴画面のジョブ詳細に、保存された質感・初期化モードの指定と解決済み計画(工程ごとの初期化方式・警告・停止理由)を `TrainingPlanSelection.DescribeJob` で表示する。旧形式のジョブは「学習方式の指定なし」と明記する。旧ジョブ再作成時の指定の引き継ぎは `TrainingJobPlanningService` で実装・テスト済み。素材量(発話/歌唱/声質参照)の表示と参考音声の指定は未実装。

- 実装済み(A35 検証状態の表示・#114 の読み取り側): `TrainingVerificationStore` が `training/verification/<job-id>/verification.json`(版1・ジョブID一致)を読み、`TrainingVerificationPresenter` が学習・checkpoint検査・出力物・推論試験・外部互換・品質を別行で表示する。総合区分は「利用可能」を checkpoint・export・inference がすべて passed の場合に限り、記録なし・不正は「未検証」、not_run・unavailable は合格にしない。checkpoint候補は選定済み(候補に実在するID)のときだけ理由を示し、それ以外は「選定保留」とする。試験音声(`sample_wav`)は検証フォルダ内に限り、存在とSHA-256を確認し、欠損・変更・範囲外は再生しない。再生は既定アプリで開く(音声ライブラリは使わない = 要決定の暫定解決)。履歴画面に試験音声の選択と「開いて試聴」を追加。`verification.json` を書く側(#103/#104/#105)は未実装のため、実際の検証結果での表示・実音声の再生は未確認。画面の見た目も未確認。

- 実装済み(A33 素材量の表示・#112 の続き): `MaterialAmountPresenter` が話者の棚卸し(`SpeakerDataInventory`)を、発話教師・歌唱教師・声質参照の3軸別に分秒と件数で説明する。教師が無い軸は「なし」と書き、他の軸で代用したとは書かない。測定状況が measured 以外の指標(書き起こし・音高・話者特徴・区間の長さ)は「未測定/一部未測定」と注記し、0と見せない。履歴画面の「素材量を表示」ボタンで、選択したジョブ一式の話者ごと(同じ話者・補正設定は1回)に表示する。「足りる/足りない」は判断せず学習開始時の確認に委ねる。参考音声の指定は未実装(別途の設計が必要)。画面の見た目は未確認。

- 設計(A33 任意の参考音声の指定・#112 の続き。未実装): 利用者が学習計画の最後に、声質の手本にしたい音声を最大8件まで任意で追加できるようにする。
  - 位置づけ: 追加した音声は「声質参照」だけに使い、教師データにも書き起こし対象にもしない。トーク向けはスタイルベクトル(`timbre_references`)、歌唱向けは声質適応の参照に、既存の自動選択(同一話者の歌唱区間)へ**追加**する。自動選択を置き換えない。
  - 受け付ける条件: wav のみ、1件30秒以内、合計120秒以内。読めない・長すぎるものは理由つきで拒否し、黙って捨てない(無音の検査は未実装)。
  - 保存: ジョブごとに `training/references/<job-id>/` へ複製し、複製後の SHA-256 と元ファイル名をジョブ記録(`SharedFeatureUsage` の理由)に残す。元ファイルは変更しない。パスはワークスペース内に閉じ、外へ出る指定は拒否する。
  - 同意: 他人の声を手本にする誤用を避けるため、追加時に「この音声を使う権利があり、本人の声か、使用の許可を得ている」ことの確認チェックを必須にし、確認の有無をジョブ記録に残す。確認が無い追加は保存しない。
  - 表示: 履歴画面の詳細に、追加した参考音声の件数・長さ・SHA-256先頭・確認済みを出す。参考音声が0件のときは「指定なし」と書き、自動選択だけで学習したことを明示する。
  - 再作成: 旧ジョブの再作成では、参考音声の指定(複製済みファイルと確認の記録)を引き継ぐ。複製が欠けていれば再作成を止め、理由を表示する。
  - 未決事項: 歌唱側の声質適応が追加参照を受け取れるかは `SingingTimbreAdaptationService` の入力契約の確認が必要。受け取れなければ当面トーク向けだけに実装し、歌唱は「未対応」と表示する(黙って無視しない)。実音声での効果は未確認。

- 実装済み(A33 参考音声の取り込み・#112 の続き): `TrainingReferenceAudioService.Import` が、権利の確認が無ければ何も保存せず、wav・1件30秒以内・合計120秒以内・最大8件・同一内容の重複を検査して、通ったものだけ `training/references/<job-id>/` へ複製する(SHA-256・秒数を記録、断ったものは理由つき)。あわせて `WavDurationReader` がサンプルレートをバイトレートと取り違えて16bitモノラルの長さを2倍に出していた不具合を直した。UI での選択、ジョブ記録への反映、`timbre_references` への追加、歌唱側の対応、無音の検査は未実装。
- 実装済み(A33 推奨計画の表示と登録簿の共有・#112 の続き): `TrainingPlanContext` が質感・トーク戦略・歌唱戦略・Provider の登録簿と Mod 読込を1か所で持ち、学習タブの質感選択・Preflight・Mod 管理画面が同じ登録簿を使う(Mod を有効にして画面を閉じると質感の選択肢が更新される)。`TrainingPlanPreview` が既存のトーク/歌唱プランナーの結果を日本語にし、素材量3軸・選んだ質感・初期化モード・候補の工程・不成立の理由・警告を示す(新しい判断は持たない)。学習タブの「推奨学習計画を表示」で、作成済みジョブごとに表示する。CPU の自動テスト(`TrainingPlanPreviewTests`)は、歌唱のみ素材のトーク、発話のみ素材の歌唱、質感による推奨の変化、未登録質感の説明、モードの受け渡しを確認した。未完了: ジョブ作成前の素材量表示、歌唱戦略への Mod 登録(Loader がトーク戦略登録簿だけを受ける)、参考音声の画面指定。画面の実機操作・Windows での確認は未実施。

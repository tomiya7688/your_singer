# 精度向上 実装パケット (#117〜#130)

> **正本との関係**: 精度向上の設計(README・候補音声・話者/分類/文字起こし・音高と境界・品質ゲート・実装順)は [PR #131](https://github.com/tomiya7688/your_singer/pull/131)(マージ済み)の [v1-quality/](../v1-quality/README.md) が正本です。依存順は [v1-quality/implementation-plan.md](../v1-quality/implementation-plan.md) に合わせてあります。本書は、Issueごとの実在確認(既存/新規)と要決定の洗い出しで、設計内容の複製ではありません。要決定のうち正本に答えがあるものは根拠つきで「解消」とし、答えが無いものは「根拠なし」として残しています([D-25](../decisions.md))。

親Issue #116 の子Issue 14件の実装パケット。設計の入口は [v1-quality/README.md](../v1-quality/README.md)。本文にない数値・指標・閾値は書かず「要決定」とした。
ファイルの既存/新規は この worktree 内の確認結果。パス接頭辞は `P=src/process/YourSinger.Process/processing`、`W=P/ml/worker/your_singer_ml`、`D=src/data/YourSinger.Data`。

## 依存一覧

- `#129 Q00a <- 記載なし`(設計由来: 最上流)
- `#117 Q00 <- #129`
- `#118 Q01 <- #117`
- `#119 Q02 <- #118`
- `#130 Q03a <- #117`(implementation-plan の Q03a は Q00 に依存)
- `#120 Q03 <- #119, #117, #130`
- `#121 Q04 <- #120, #117`
- `#122 Q05 <- #118, #117`
- `#123 Q06 <- #117, #118`
- `#124 Q07 <- #119, #117`
- `#125 Q08 <- #118, #117`(#119 は先行に加えない)
- `#126 Q09 <- #124, #61 / PR #68, #63`
- `#127 Q10 <- #117, #122, #123, #124, #125`
- `#128 Q11 <- #121, #122, #123, #124, #125, #126, #127, #109, #110`(#120 は #121 経由)

## 同一ファイルを触るIssue

| ファイル                                                     | 状態 | Issue                   | 注意                                                    |
| ------------------------------------------------------------ | ---- | ----------------------- | ------------------------------------------------------- |
| `W/universal_features.py`                                    | 既存 | #124, #125, #126        | 保存フィールドが衝突しやすい。順序は #124 → #125 → #126 |
| `D/models/AudioPreprocessingRecord.cs`                       | 既存 | #118, #121              | #118 で候補契約を入れてから #121 が拡張                 |
| `W/audio_quality.py`                                         | 既存 | #119, #121              | #121 は判定を分離する方針                               |
| `P/dataset/` の UVD系(`UniversalVoiceDatasetRecord.cs` ほか) | 既存 | #61(PR #68), #126, #127 | PR #68 の統合後に着手                                   |
| `P/dataset/AutoCorrectionService.cs`                         | 既存 | #63, #127               | #63 を先行                                              |
| `docs/design/v1-quality/quality-gates.md`                    | 既存 | #117, #128              | PR #131 でマージ済み                                    |
| `tests/fixtures/quality`                                     | 新規 | #129                    | #117 が読み込む                                         |

## Issueごとの実装パケット

### #129 Q00a 正解付き評価データの注釈・分割・来歴を固定する

- 目的: 正解ラベルの基準と gold/validation/holdout 分割を定義・検証する。既存モデルは実行しない。
- 先行: 記載なし(上記の設計由来を参照)。
- 触るもの: `tests/fixtures/quality`(新規)、分割検証スクリプト(新規、置き場は不明)。
- 契約: fixture schema(source_id、session_id、audio hash、話者、speech/singing、文字/読み、F0、境界、注釈可否)と版管理。正解不明は null/unknown。
- 完了条件: 単一sourceの全派生は同一split。異codecや近似重複を同一originと検知。未測定F0を0にしない。schema不正・時刻超過・音声hash変更で失敗。gold集合を再生成可、非公開素材を露出しない。
- テスト: 自動=schema検証、分割検証、近似重複検知、hash変更。実素材評価=非公開実素材の注釈作業(Gitに含めない)。
- 非目標: 既存モデルの実行。
- 実装済み(2026-12-05): 形式・分割検証・公開合成データは `tools/quality` と [gold-set.md](../v1-quality/gold-set.md)。非公開実素材の注釈は未実施。
- 一部解消: 層の区分は [quality-gates.md §2](../v1-quality/quality-gates.md)。分割は §5 のとおり素材源・録音session・同一動画・同一曲/フレーズ・重複clipをgroupで束ねる。最低件数と分割比率の数値は正本に無い(根拠なし。D-00 に従い設定とversionで持ち、難条件が少ないときは `insufficient_evidence` を明示する)。
- 解消([quality-gates.md §5](../v1-quality/quality-gates.md)): checksumだけでは足りず、音声fingerprint・時間帯・source lineage でも照合する。fingerprint の具体方式は正本に無い(不明)。

### #117 Q00 正解付き評価セットと現行単一路線のBaselineを固定する

- 目的: 現行の単一路線のBaselineと評価基盤を固定する。モデル改善はしない。
- 先行: #129。
- 触るもの: `tools/quality/`(評価スクリプト)、`tests/quality/`、既存GPU検証手順、`quality-gates.md`(D-22)。
- 契約: Baseline manifest(Demucs/自己相関/Faster-Whisper/単一speaker/classifier の revision・設定・失敗率)。評価の入出力JSONとコマンド。状態 `not_run` / `missing`。実行設定hash。
- 完了条件: 正解付き素材のみ CER/DER/F0 を評価し、正解なしは missing。再実行で同じモデル・入力・指標を取得。非公開音声をリポジトリ・CI artifactへ含めない。
- テスト: 自動=timebase、session重複排除、label欠損、モデル欠損、not_run、設定hash。実GPU=Baseline実行(未実行区間を明記)。
- 非目標: モデル改善。
- 一部実装(2026-12-05): 評価スクリプト、現行F0と歌声分離のBaselineは [baseline-evaluation.md](../v1-quality/baseline-evaluation.md)。文字起こし・話者・分類と実素材の実GPU実行は未実行。
- 一部解消: 指標の一覧は [quality-gates.md §3](../v1-quality/quality-gates.md)。baseline が重大エラーで完走できない場合も失敗率として保存する(§6)。評価不能を分母に含めるかは正本に無い(根拠なし。D-00 の `unavailable` と区別して記録する)。
- 解消(D-22、[quality-gates.md §7](../v1-quality/quality-gates.md)): CI は合成fixtureと権利的に公開できる小規模正解付きテストだけ。非公開の実素材の評価はローカルGPUで行い、CIとログに出さない。

- 実装済み(2026-12-05): 評価runner・Baseline記録の形式は `tools/quality/baseline.py` と [gold-baseline.md](../v1-quality/gold-baseline.md)。現行F0の記録は `tests/fixtures/quality/baseline-public-synthetic.json`(公開合成素材3件・47点)。実行設定hashと、欠損・重複・not_run・時刻対応の試験は `tests/quality/test_baseline.py`。
- 未実装: 文字起こし(CER)・話者(DER)・境界の実行器と測定、非公開の実素材の注釈と実測、実GPUでの実行。
- 来歴: 素材は公開合成素材だけです。外部のOSS素材は未使用です(Zenodoへは接続が拒否され、Hugging Faceの`gilkeyio/ptdb-tug`は再配布条件を確認できませんでした)。
- 系統の注意: この記録は現行F0(#223の修正前)を固定しています。#222(F0のBaseline)と#229(分離のBaseline)は別の系統にあり、このブランチには含めていません。統合時は、この記録と両者の値を照合してください。

### #118 Q01 元音声/派生音声のCandidate manifest・時間軸・キャッシュを保存する

- 目的: raw/sep/denoised 候補の manifest と時間軸変換を保存する。
- 先行: #117。
- 触るもの: `D/models/AudioPreprocessingRecord.cs`(既存、候補フィールドなし)、`D/repositories/AudioPreprocessingRepository.cs`(既存)、`P/audio/AudioPreprocessingService.cs`(既存)。
- 契約: candidate_id、parent、method、model revision、音声hash、time_transform。manifest は atomic 保存、schema版、stageキャッシュ無効化、旧プロジェクトの読取互換。
- 完了条件: 原音・既存 sep/cleaned の参照を維持。条件違いの候補を衝突させない。不正音声・時刻逆転・領域外pathは理由付き invalid。44.1k→16k や切り出し時刻のずれを検出。
- テスト: 自動=JSON往復、header WAV、時間軸変換、copy/symlink安全性、hash改竄、旧記録再解析。
- 非目標: 新しい分離モデル、自動選択。
- 実装状況(2026-12-05、基点 d730e95): **未実装（このブランチ）**。候補manifest（candidate_id・parent・method・model revision・音声hash・time_transform）、atomic保存、キャッシュ無効化は、このブランチには含めていません。ローカルの `origin/main`（5d800dd）には #225・#227 として入っています。統合前に `origin/main` と照合してください。
- 未実施: 44.1k→16kや切り出し時刻のずれを実素材で測ること、旧プロジェクトの再解析。
- 解消([candidate-audio-routing.md §2](../v1-quality/candidate-audio-routing.md)): `offset_samples` と `scale_num`/`scale_den` の組。区間ごとの対応表は正本に無い。
- 解消([candidate-audio-routing.md §2](../v1-quality/candidate-audio-routing.md)): `source id + parent hash + method + model version + settings` で決定的に生成し、保存順・表示順に依存させない。既存IDを使い回さない。JSON例の `raw-0` は例示。

### #230 歌声分離の出力を実行のたびに同じにする

- 目的: 同じ入力の歌声分離結果が毎回同じになるようにし、候補のhash（#118/#119）を安定させる。
- 実装: `vocal_separation.py` の `DemucsVocalSeparator.separate_vocals` が、分離の間だけ乱数の種を `DEMUCS_RANDOM_SEED`（230）に固定し、終了後（失敗時も）に呼び出し元の乱数状態を戻す。`shifts=1` と Demucs のモデル・回数は変えない。
- 固定仕様: 乱数の種 230（worker の定数）。Demucs 4.0.1 の `shifts` はずらし量を Python の `random` で決めるため、この種で固定される。
- 検証（本環境・Linux・偽のDemucs）: `tests/worker/test_vocal_separation.py` 5件。同じ入力の2回の出力が一致すること、呼び出し元の乱数状態が分離の前後（失敗時も）で変わらないこと、偽の出力が乱数に依存すること（試験の有効性）、種の定数。種の固定行を外すと同一入力の試験が失敗することを確認した。
- 実 Demucs での確認（本環境・Linux・CPU）: torch 2.15.0 と demucs 4.0.1 を仮想環境（`artifacts/demucs-venv`、Git無視）へ導入した。重みは公式の `adefossez/HTDemucs`（955717e8）を Hugging Face から取得し、demucs の HTDemucs へ読み込んだ。公開の合成音声（440Hz 正弦波＋乱数ノイズ、3秒、ステレオ）1件を `separate_vocals` で2回分離し、出力のSHA-256が一致した（`MATCH`）。
- 公開合成素材3件での確認（本環境・Linux・CPU・2026-12-06）: `artifacts/demucs-check/run_check3.py` が、周波数・長さ・雑音量の異なる合成音3件（440Hz 3秒、330Hz＋雑音 4秒、523.25Hz 2秒）をそれぞれ2回分離した。3件とも2回の出力のSHA-256が一致（MATCH）。このスクリプトは乱数で作る合成音だけを使い、外部データ・非公開素材は使わない。
- 未実施（この完了条件は未達）: 種を固定した Baseline の hash との一致。Baseline として保存済みの分離出力のhashは無い（`tests/fixtures/quality` の記録は品質指標で、分離出力のhashではない）ため、比較対象が無く実施できない。分離出力のBaseline hashは、本確認の結果を基に新しく記録する必要がある。Hugging Face 上の重みは配布条件が明確でないため、ローカル検証にだけ使い、配布物には含めない。
- 非目標: `shifts` の回数、モデル、分離品質の変更。

### #119 Q02 前処理を素材条件で分岐しRaw/分離/軽整音の複数候補を生成する

- 目的: 素材条件で分岐し、Raw/分離/軽整音の複数候補を生成する。
- 先行: #118。
- 触るもの: `W/preprocessing.py`、`W/vocal_separation.py`、`W/audio_quality.py`(いずれも既存)。
- 契約: 候補manifest(stage/model hash、時刻対応、例外)。既定候補を既存APIへ投影する。
- 完了条件: 会話のみの素材をDemucs一律加工しない。BGM付き歌唱で複数音声が残る。全候補失敗でも原音と失敗理由を保持。分離で声が消えたら invalid で元音を維持。
- テスト: 自動=clear speech、music speech、live歌唱、zero audio、短clip、モデル未同梱、時刻ずれ。実素材=分岐判定の妥当性(未検証と明記)。
- 非目標: 第2分離モデル(Q03)。
- 根拠なし: [candidate-audio-routing.md §3](../v1-quality/candidate-audio-routing.md) は診断の順序(原音から先に評価)を定めるが、閾値は無い。D-23 に従い Baseline 測定後に定める。
- 実装済み(2026-12-05、基点 d730e95): 原音の簡易診断(`candidate_routing.py`、無音の割合と調性の割合)と分岐(会話寄り=分離なしで原音に軽整音、音楽混入・判定不能=分離、無音=分離なし)。試験は `tests/worker/test_preprocessing_routing.py`(合成音のみ)。
- 未実装: 音声・BGM・雑音の個別診断、小さすぎる分離音と声の欠けの判定、分離で声が消えた場合の invalid 判定、音声生成のstage/model hashと時刻対応を持つ候補manifest、分離が失敗したときに原音と失敗理由を残す処理(このブランチでは分離の例外で前処理全体が失敗します)、既存APIへの既定候補の投影。
- 未実施: BGM付き歌唱・live歌唱・clear speechの実素材での分岐確認、「BGM付き歌唱では複数音声が残る」の確認。合成音では確認していません。
- 閾値: 診断の閾値(無音RMS 250、調性比 12、調性の割合 0.5)は暫定値で、実素材で校正していません。分岐の閾値は D-23 に従い #117 の Demucs Baseline の後に定めます。
- 注意: 窓単位の歌唱・音声判定(#123)は前処理結果 `window_segments` に記録するだけで、分岐には使っていません。

### #130 Q03a 第2音声分離モデルの再配布条件・実行資源・比較候補を固定する

- 目的: 第2分離モデル採用前の技術・権利・配布チェックを固定する。Worker実装は変更しない。
- 先行: #117(implementation-plan Q03a)。
- 触るもの: 資料のみ。
- 契約: 決定する4項目 `model_revision`、`weights_sha256`、`resource_lock`、`license`。記録項目=モデル名、コードrevision、checkpoint hash、配布元、対応OS、必要GPU、推論API。
- 完了条件: 実装担当が迷わず1モデルを同梱・固定できる資料がある。採用不能モデルは理由付き候補扱い。未確認ライセンスを「MIT扱い」で通過させない。
- テスト: 実素材評価=正解付き歌声+BGMでの分離品質・声質保持・速度・VRAMを baseline と比較。Windowsオフライン配布で自動ダウンロード不要の確認。自動テストなし。
- 非目標: Workerへの実装変更。
- 根拠なし: 成果物(資料)の置き場は v1-quality に記載が無い。
- 解消(D-23、[quality-gates.md §6](../v1-quality/quality-gates.md)): 合格の数値は捏造せず、Baseline と正解付きデータを固定したうえで、誤りの実害を見て採用閾値を事前登録する。それまでは測定して保存するだけで合否に使わない。

### #120 Q03 独立系統の第2分離モデルAdapterを導入し候補を比較可能にする

- 目的: 第2分離モデルの Adapter を導入し、候補を比較可能にする。
- 先行: #119, #117, #130。
- 触るもの: `W/` 配下の新separator adapter(新規)、`tools/build_ml_worker.ps1`(既存)、固定資源lock(新規)。
- 契約: 共通separator契約(source audio、sample rate、output path、hash、time transform、実行status)。status値 `budget_limited` / `failed`。
- 完了条件: 同一素材に異なる2手法の候補が生成される。checkpoint の license・版・hash が再現可能で、エラー時に元音を消さない。ユーザーにモデルPython導入を要求しない。空の分離結果を成功扱いしない。
- テスト: 自動=fake adapter契約、資源不在、GPU不足、時刻合わせ、声の欠落。実GPU=固定実モデルの preflight。
- 非目標: 最良候補の選択、学習品質比較(Q04/Q11)。
- 根拠なし: [candidate-audio-routing.md §3](../v1-quality/candidate-audio-routing.md) は手順(原音診断 → 音楽・他話者の混入区間で分離/抑制候補を比較 → 曖昧なら第2系統を追加)を定めるが、担当Issueは書いていない。暫定: [D-37](../decisions.md) 利用者が環境変数で選ぶ。

### #121 Q04 目的別の音声候補品質判定と選択理由を実装する

- 目的: 用途別に候補の品質を判定し、選択理由を保存する。
- 先行: #120, #117。
- 触るもの: `P/dataset/`(既存)、`W/audio_quality.py`(既存)、`AudioPreprocessingRecord`(既存)。
- 契約: music_leak の意味を整理し、音楽残存と声の歪みを別 score_kind にする。用途(ASR/speaker/F0/音響学習)ごとの指標。比較不能・モデル不一致・測定欠損は `unknown`。選択理由と代替候補IDを保存。採用条件は version 管理。
- 完了条件: RMSだけで残BGMの正解率を主張しない。用途ごとに採用candidateが異なってよい。不適格候補の自動採用を防ぎ、選択理由・失敗理由を可視化できる。
- テスト: 自動=raw勝ち、sep勝ち、音声消失、複数候補不一致、未校正、source別選択、低GPU。実素材=Q00 gold set で選択ルールと退行ケースを確認。
- 非目標: モデル新規学習、重みpolicy。
- 解消(D-23): 閾値は Baseline 測定の後に定める。スコア統合の係数は gold set で固定する([candidate-audio-routing.md §5](../v1-quality/candidate-audio-routing.md))。
- 根拠なし: 正本は選択理由・代替候補の保存([candidate-audio-routing.md §3-5](../v1-quality/candidate-audio-routing.md))を定めるが、UI表示は定めていない。

#### #121 の実装状況（Q04）

本節は、合成データで検証できる範囲を実装した結果です。Q00 gold set と Baseline が無いため、採用条件の閾値と重みは暫定値であり、実素材での校正は未実施です。

- **実装した範囲**: 用途別の候補選択を `W/candidate_selection.py` に追加しました。用途は asr・speaker・f0・acoustic_training の4つです。採用条件の版は `q04-provisional-1` です。
  - 無効(invalid)・未実行(not_run、低GPUで実行していない候補)・測定欠損・範囲外の値・未校正の指標は、採用の根拠にせず除外理由を残します。測定欠損を0として扱いません。
  - 声が消えた候補(speech_preservation が下限未満)は、他の指標が良くても採用しません。
  - 上位2候補の差が小さい場合、主指標で大きく負ける候補がある場合、測定できなかった候補が残る場合は、確定せず `needs_comparison` にし、第2候補と代替候補を残します。候補が無いときは `unknown` にします。
  - 候補の保存順に結果が依存しないようにしています。
  - 候補ごとに `candidate_verdicts` を付けました。採用は `adopt`、比較待ちの有効候補は `review`、勝者に次ぐ候補は `alternative`、除外は `exclude` で、理由コードを `reason_codes` に残します。
  - 閾値(`speech_loss_floor`・`score_margin`・`primary_gap`)は `thresholds` で上書きでき、使った値を結果へ残します。未知のキーや範囲外の値は拒否します。
- **伴奏残存の扱い**: 既存の `music_leak` は分離後のRMS比であり、伴奏残存の測定ではありません。新しく `separated_energy_ratio` を分離を測った場合だけ出力します。`music_leak` は旧記録との互換のため残しています。伴奏残存を表す `music_residual` は、校正済みの場合にだけ採用根拠になります。
- **C#側の保存と検証**: `AudioCandidate` に `InvalidReason` を、`AudioTaskDecision` に `SecondBestCandidateId`・`AlternativeCandidateIds`・`RuleVersion` を追加しました。検証では、無効な候補を採用・比較待ちの判定先にすること、未定義の判定名、第2候補と代替候補の不整合を報告します。
- **テスト**: raw勝ち、sep勝ち、音声消失、無効候補、未校正、測定欠損、範囲外・真偽値、低GPU(budget_limited)、僅差、主指標の不一致、保存順への非依存、用途ごとの別候補、source単位の判定、全候補が無効の場合を、合成値で確認しています。

**未実施・残件**（確認済みとは書きません）:

- Python の選択結果を、前処理の出力や C# の manifest 書き出しへ接続していません。候補の指標(ASR・話者・F0の測定値)を作る処理は、本節の範囲外です。
- 閾値(`SPEECH_LOSS_FLOOR`・`SCORE_MARGIN`・`PRIMARY_GAP`)と用途別の重みは暫定値です。D-23 に従い Baseline の測定後に定め、Q00 gold set で固定します。
- 退行ケースの評価は、Q00 gold set が無いため未実施です(ローカルの非公開素材で要確認)。
- 伴奏残存の校正(`CALIBRATION_REQUIRED` の指標)は未実施です。校正前は採用根拠にならないため、用途によっては `unknown` になります。

### #122 Q05 話者同定を複数窓・overlap検知・スコア由来区別で強化する

- 目的: 複数窓とoverlap検知で話者同定を強化し、スコアの意味を区別する。
- 先行: #118, #117。
- 触るもの: `W/speaker_analysis.py`、`D/models/SpeakerAnalysisRecord.cs`(いずれも既存)。
- 契約: 複数窓の埋め込み。低情報窓・同時発話はレビュー候補へ。score_kind、calibration_status、cluster margin を保存。第2encoder導入時はモデル別scoreと不一致を残し、無条件平均しない。
- 完了条件: 違う話者の混入率が baseline より悪化しない。同時発話を単一話者の純教師データと確定しない。手動の話者統合・除外が再クラスタで消えない。
- テスト: 自動=二人overlap、長/短話者、talk/singing、別録音、旧schema、同点score。実素材=Q00の話者正解で talk/singing 差と別録音照合を評価。
- 非目標: UI話者選択(既存動線を使う)。
- 根拠なし: [speaker-content-transcript.md §1](../v1-quality/speaker-content-transcript.md) は重複窓での複数embeddingとoverlap区間の扱いを定めるが、窓長・手法は無い(最短区間などの要件は backend 定義とされる)。暫定: [D-33](../decisions.md) #311 の実装値を使う。
- 一部解消: 第2encoder は「利用可能なら」の扱いで([speaker-content-transcript.md §1](../v1-quality/speaker-content-transcript.md) の4)、Gate B の必須(分離2系統・F0 2方式・複数認識候補)に含まれない。導入する場合は D-21 のゲート(ライセンス・再配布条件・VRAM・資源hash)を通す。本Issueで導入するかは正本に無い(根拠なし)。

### #123 Q06 歌唱/会話の区間内混在を検出し多特徴で分類候補を照合する

- 目的: 区間内の speech/singing 混在を検出し、多特徴で分類候補を照合する。
- 先行: #117, #118。
- 触るもの: `W/content_classification.py`、`D/models/ContentClassificationRecord.cs`(既存)。
- 契約: 短時間 window の speech/singing/ambiguous 候補。score_kind を保存。MC→歌唱の途中変化、ラップ、息声、短歌唱は mixed/ambiguous。既存の規則ベースは baseline として維持。
- 完了条件: 事前の素材仕分け不要で通常経路が進む。speech⇔singing の誤投入率が gold set で悪化しない。ambiguous は残り、確認必須でない区間で学習続行できる。再分類・user override は後段のみ再処理。
- テスト: 自動=MC+歌唱、短歌唱、ラップ、BGM付きMC、window境界、手動override、model未対応。実素材=gold set の誤投入率。
- 非目標: 話者モデル、トーク/歌唱Trainerの書換え。
- 一部解消: ライセンス確認の経路は D-21(各Issueで調査記録を残し、ゲートを通る前に配布物へ入れない)。分類器の候補名は正本に無い(根拠なし。[speaker-content-transcript.md §2](../v1-quality/speaker-content-transcript.md) は「既存ヒューリスティック+独立系統の分類器/特徴」とだけ述べる)。
- 根拠なし: [speaker-content-transcript.md §2](../v1-quality/speaker-content-transcript.md) は短時間windowと `ambiguous` の保存を定めるが、window長・閾値は無い。D-23 に従い Baseline 後に定める。
- 実装済み(2026-12-05、基点 d730e95・暫定値): `window_classifier.py` が1.0秒窓・0.5秒刻みで singing/speech/ambiguous/silence を判定し、連続区間にまとめます(`classify_windows` / `merge_windows`)。前処理はこれを原音と同じサンプルから行い、結果を `window_segments`(schema 1、任意項目)として記録します。音声サンプルが読めない入力は null、サンプルレートが8000Hz未満は `unavailable` と理由を残します。既存の前処理キャッシュ(`StageVersion` 据え置き)は null のままです。C#は `AudioPreprocessingRecord.WindowSegments` として読みます(旧JSONの読込と新JSONの読込を試験)。
- 試験: 合成信号の単体テスト `tests/worker/test_window_classifier.py`、前処理への接続 `tests/worker/test_preprocessing_routing.py`(持続音は singing、雑音は ambiguous)、C#の読込 `AudioCandidateManifestBuilderTests`。実素材での確認は未実施です。
- 未実装: 独立系統の音響分類器と追加特徴(`score_kind`)、`mixed` 区分(MC→歌唱の途中変化、ラップ、息声、短歌唱)、既存 `content_classification.py` との比較と接続、`ContentClassificationRecord.cs` への接続、ユーザーoverrideによる後段だけの再処理、分類の結果による分岐。
- 未実施: gold setでの speech⇔singing の誤投入率、MC＋歌唱・短歌唱・ラップ・BGM付きMC・window境界の実素材試験。
- 追加実装(Q06): `mixed_content.py` が F0・有声列の多特徴候補(`multi_feature_candidates`、score_kind=`multi_feature_v1`)、窓ラベル列からの混在・短歌唱の検出(`detect_mixed_regions`)、baseline・override との照合(`reconcile_candidates`)を持ちます。合成特徴の単体テスト `tests/worker/test_mixed_content.py` のみ。`content_classification.py` と `ContentClassificationRecord.cs` への接続、実素材・gold setは未実施で、閾値は暫定です。
- 閾値: 窓長1.0秒・移動0.5秒と各判定閾値(`window_classifier.py` の定数)は暫定で、未校正です。根拠は正本に無く、D-23 に従い Baseline 後に校正します。

### #124 Q07 文字起こしの複数候補と音素整合を保存・選択する

- 目的: ASRの複数候補と音素整合を保存・選択する。
- 先行: #119, #117。
- 触るもの: `W/transcription_alignment.py`、`W/universal_features.py`(既存)、UVD関連record。
- 契約: raw/sep/cleaned ごとの Whisper 候補、候補音声hash、モデル版、score_kind。ASR方式・辞書制約を追加できるインターフェース。日本語の文字正規化・音素化・辞書/歌詞整合と不一致理由。歌詞修正で旧 phoneme/alignment を無効化し、該当区間のみ再解析。
- 完了条件: 同一候補を二重に独立投票として扱わない。歌詞不明でも元音声を消さず他の声質特徴に使える。日本語CER・歌詞誤り率を baseline と比較。avg_logprob 由来の値を正解確率に見せず、確証不足は needs_review。
- テスト: 自動=一致/不一致、同じ誤りに同意、漢字読み、長音、促音、低SNR、ユーザー修正と再解析。実素材=日本語CER。
- 非目標: MFA境界推定(Q09)。
- 根拠なし: [speaker-content-transcript.md §3](../v1-quality/speaker-content-transcript.md) は「異なる ASR backend または辞書/言語制約」とだけ述べ、モデル名は無い。
- 一部解消: 定性的な基準は [speaker-content-transcript.md §3 の5・§4](../v1-quality/speaker-content-transcript.md)(音が無い箇所を補完しない。歌詞なし/不確かな部分は `needs_review`。すべての候補が不一致なら `unresolved`)。数値の基準は無い(根拠なし)。

#### 実装状況（合成データで検証した範囲）

- 実装: `W/transcript_candidates.py`（新規）。候補記録、入力×方式の収集、読み（音素列）ごとの票数評価、歌詞修正の再解析計画、指紋、文字誤り率（CER）と基準比較。
- 票数: 同じASR方式（方式IDと版の組）は、入力が違っても1票。単語整合（ASRの時刻から作られる音素整合）は票数に加えない。
- 判定: 1グループで2方式以上が一致し低SNRでなければ `agreed`、それ以外の単独は `needs_review`。複数グループは多数方式の支持がある候補だけ `needs_review`、同数や全不一致は `unresolved`。
- 保存値: 生の平均logprobは `calibration_status: uncalibrated` で保存し、確率の名前のキーは作らない。正解率は `accuracy: not_measured`。
- 音素整合の記録: 候補ごとに `candidate_alignments`（`alignment_status`: aligned/failed、`alignment_reason`: aligned・no_units・no_valid_units・no_phonemes・phoneme_mismatch、`selected`）を返す。`selection_reason` は選択理由の識別子（独立方式の一致・単独方式・多数方式の支持・no_majority・no_text）。既存のキーは変更しない。
- 歌詞修正: 正規化後の差分と単語の位置から、変わった範囲に重なる単語だけを無効化する。位置を特定できない単語は無効化する。
- 未実装（分離）: 実faster-whisperの生logprob公開（現行 `_transcribe` はsigmoid変換済みの値を返すため、そのままでは候補記録に使えない）、`universal_features.py` の出力への接続、UVD系recordの投影、`EvidenceConsistencyEvaluator` の C# 側、辞書制約の具体的な方式。
- 依存の未充足: 本作業の基点は `32f7c8f` で、#117（Baseline）と #119（軽整音候補）の変更を含まない。接続は両者の統合後に行う。
- 検証: 合成データの単体テスト `tests/worker/test_transcript_candidates.py`（40件、音素整合の成否と選択理由を含む）。ワーカー全件（506件）は失敗0。実日本語CERの比較、低SNRの実音声、実モデルでの一致率は未実施（ローカルの非公開素材とGPUで要確認）。

### #125 Q08 歌唱F0に複数推定器を適用しオクターブ誤りを検出する

- 目的: 複数F0推定器でオクターブ誤りを検出する。
- 先行: #118, #117。
- 触るもの: `W/audio_features.py`(既存、自己相関)、`W/universal_features.py`、F0保存record。RMVPE系の資源は repo 内に見当たらない(新規)。
- 契約: raw多声音声と分離音声から別の F0/voicing series を抽出し、元音声 sample 時刻へ整列。score_kind と未解決区間を保存。元F0も保存。補完ONは短い欠損のみ。
- 完了条件: 音楽/分離失敗でも別候補のF0を検査できる。F0の単純平均で偽の中間音高を作らない。基準F0のある歌唱で RPA・オクターブ誤り・voicing を baseline と比較。
- テスト: 自動=オクターブ差、無音、裏声、音域跳躍、BGM付き歌唱、サンプルレート変更、モデル未導入。実素材=基準F0付き歌唱の RPA。
- 非目標: ノート生成、DiffSinger学習、分離モデル本体。
- 一部解消([pitch-and-alignment.md §1](../v1-quality/pitch-and-alignment.md)): 第2系統は RMVPE系を優先評価し、軽量環境では別の歌唱F0モデル/信号処理器へ差し替え可能にする。採用の確定は、ライセンス・資源hashの確認(D-21)の後。
- 解消(implementation-plan Q08): 先行は Q01(#118)と Q00(#117)で、#119 は加えない。

#### #125 実装記録（主経路の基音誤りの修正・合成信号で確認した範囲）

- 原因: `audio_features.py` の主経路 `_estimate_pitch` は、正規化自己相関の全体最大の遅延を選んでいました。純音では基音の整数倍の遅延の相関も同じ高さになるため、わずかな差で長い周期が勝ち、整数分の1の音高を返していました(440 Hz の純音が 73.4 Hz など。[#223](https://github.com/tomiya7688/your_singer/issues/223) と同じ現象)。
- 方式: 推定器は YIN へ置き換えず、自己相関の山の選び方を直しました。理由は次のとおりです。YIN は現行の実装のままでは主経路にできません。雑音のある 82 Hz の音で 44.1 kHz のとき 80 セント超ずれ、比較用にも使われているためです。自己相関は有声判定の閾値(0.45・0.55)と信頼度の意味を保てます。
  - 全体最大の90%以上の山のうち、遅延が最も短く、遅延の±12.5%の範囲で最大となる山を選びます(雑音による小さな山は除きます)。探索範囲の両端は山としません。
  - 選んだ山の両隣との放物線補間で、整数の遅延の量子化誤差を小さくします。
  - 有声判定の閾値・オクターブ誤りの検査(YIN との比較)は変えていません。
- 変更: `_estimate_pitch`、`_shortest_period_peak`、`_parabolic_offset`(`audio_features.py`)。`UniversalVoiceDatasetService.StageVersion` を `v1-05.6-f0-period-fix` へ上げ、古いF0の特徴キャッシュを再利用しないようにしました。`tools/quality/baseline.py` の `F0_PARAMETERS` に新しい選び方の設定を加えました。
- 試験: `tests/worker/test_audio_features.py` に、82.4〜1000 Hz の純音・倍音を含む音・雑音付きの音を 16/44.1/48 kHz で、基音を50セント以内に当てる試験を追加しました。無声の雑音が有声にならない試験と、フレーム単位の有声・音高の試験も追加しました。`PitchAutocorrelationTests` の参照実装は、旧い「全体最大」の定義から新しい選び方へ変えました。旧定義は今回のバグそのものを正解として固定していたためです。相関値の一致の試験は残しています。
- 合成信号での確認(主経路、試験外の掃引・82〜1000 Hz): 純音と倍音を含む音は 16/22.05/44.1/48 kHz で最大1.6セント、8 kHz でも最大6.2セントでした。雑音(振幅1500)付きは最大13セント、雑音(振幅4000)付きは 8 kHz を除き最大33セントです。振幅4000の雑音で 8 kHz の場合は最大65セントで、低いSNRかつ低い標本化周波数の限界として残します。
- Baseline(公開合成素材3件・47点。同一の素材で測定): 音高誤り率 1.000 → 0.000、平均の絶対セント誤差 2868.7 → 0.13、有声一致率 0.872 → 1.000、有声の再現率 0.829 → 1.000、誤有声率 0 → 0。修正前の記録 `tests/fixtures/quality/baseline-public-synthetic.json` は残し、修正後の記録は新しいファイル `tests/fixtures/quality/baseline-public-synthetic-f0-period-fix.json` として作りました。新しい記録が旧記録を置き換えます。この素材は試験と同じ合成信号の系統で作られているため、この数値は自己整合の確認であり、実音声・実歌唱の精度の根拠ではありません。
- 未実施・未解決: 実録音・実歌唱でのオクターブ誤りの率(RPA)は測定していません。非公開素材は本作業の環境にありません。`content_classification.py` の `_estimate_pitch` は別の実装で、同じ誤りを持つ可能性があり、本作業では変えていません([#223](https://github.com/tomiya7688/your_singer/issues/223) の対象)。YIN を主経路にする案は採らず、比較用のまま残しています。

### #223 歌唱・会話分類の音高推定を修正済みの主経路へ揃える

#### #223 実装記録（content_classification の基音誤りの修正・合成信号で確認した範囲）

- 原因: `content_classification.py` の `_estimate_pitch` は #125 の修正前と同じく、正規化自己相関の全体最大の遅延を選んでいました。倍周期の相関が基音とほぼ同じ高さになると、わずかな差で長い周期が勝ち、整数分の1の音高を返していました。この関数は別の実装で、70〜1000 Hz の範囲の全体最大だけを見ていました。
- 方式: 別実装を残さず、修正済みの `audio_features._estimate_pitch`(#125 で直した主経路)を呼ぶ形に揃えました。理由は、同じ誤りを二か所で直すより、一か所の検証済みの経路を共有する方が重複と再発を防げるためです。`window_classifier.py` は以前から同じ主経路を使っており、この変更の影響を受けません。
- 分類側の挙動の維持: 分類で音高を採用する信頼度の下限 0.55 は、分類側の定数 `_CLASSIFICATION_PITCH_CONFIDENCE` として残しました。閾値は実録音で調整していません。
- 変わった挙動: 推定の音域が分類側の 70〜1000 Hz から主経路の 60〜1200 Hz になりました。主経路の RMS の下限(250)は、分類側が元々行う RMS 300 未満のフレームの除外より低いため、分類の結果には追加の影響がありません。
- 変更: `content_classification.py`(`_estimate_pitch` を主経路へ委譲)、`ContentClassificationService.StageVersion` を `v1-04.2-pitch-period-fix` へ上げ、誤った音高で作られた分類結果を再利用しないようにしました。
- 試験: 新規 `tests/worker/test_content_classification.py` を追加しました。82.4〜1000 Hz の純音・倍音を含む音・雑音(振幅1500)付きの音を 16/44.1/48 kHz で、基音を50セント以内に当てる試験と、無声の雑音が有声にならない試験です。修正前はこの試験が失敗することを確認してから修正しました。
- 合成信号での確認(`artifacts/issue223/measure.py`、27点 = 3標本化周波数 × 9音高。50セント以内の点数 / 最大誤差):

| 条件           | 修正前               | 修正後            | 参照(audio_features) |
| -------------- | -------------------- | ----------------- | -------------------- |
| 純音           | 12/27 / 4568.8セント | 27/27 / 0.2セント | 27/27 / 0.2セント    |
| 倍音(1〜4)     | 13/27 / 4151.3セント | 27/27 / 1.0セント | 27/27 / 1.0セント    |
| 雑音(振幅1500) | 9/27 / 4151.3セント  | 27/27 / 8.3セント | 27/27 / 8.3セント    |

- 未実施・未解決: 実録音・実歌唱での分類の変化は測定していません。非公開素材は本作業の環境にありません。分類の精度(歌唱・会話の判定の正解率)への影響は未確認です。`classify_content` の既存の回帰の記録はありません。

### #126 Q09 音素境界の候補評価とMFA歌詞不一致・未校正の扱いを正す

- 目的: MFA境界の評価と、歌詞不一致・未校正confidenceの扱いを正す。
- 先行: #124, #61 / PR #68, #63。
- 触るもの: `W/mfa_alignment.py`(既存)、`W/universal_features.py`、音素alignment関連record。
- 契約: 歌詞候補と phoneme列を元音声hashに結び、MFA境界は推定として記録。音素並び一致・時刻単調・時間範囲一致と音声との実一致精度を別 status で保存。confidence 0 の未校正と実測0を区別(`uncalibrated` と `measured`)。歌詞修正後は旧hashを継承せず再アライン。
- 完了条件: MFAの形式的成功だけで歌詞/境界を正しいと判断しない。誤音素・無声化母音・促音・長音を無断置換しない。手動正解付き素材で境界誤差を測り、未計測なら未計測と表示。失敗区間は歌唱duration教師に入れず他の経路を保持。
- テスト: 自動=MFA成功なのに歌詞不一致、未校正0、境界順序と時間違反、古いhash、ユーザー修正、overlap。実素材=手動境界付き素材での誤差。
- 非目標: PR #68 が未統合なら重複した参照record修正を始めない。
- 解消(D-12、[v1-quality/README.md](../v1-quality/README.md)): PR #68(#61) が未統合の間は #126 の実装に着手しない。契約の設計までは進めてよい。
- 根拠なし: [pitch-and-alignment.md §4](../v1-quality/pitch-and-alignment.md) は AP/SP の固定辞書との対応と正規化履歴の保全を求めるが、担当Issueは書いていない。

#### #126 実装記録（Python worker側・合成データで確認した範囲）

- 実装: `mfa_boundary_quality.py` を追加した。音素列の順序つきhash（`phoneme_sequence_sha256`）、形式検査（音素並び・単調性・時間範囲・重なり・音声一致を別statusで保存。音声一致は既定で `unmeasured`）、手動正解による境界誤差（正解が無ければ `unmeasured`、音素不一致は `mismatch`）、旧hash・旧記録の再利用判定（`measurement_reuse_status`）を定めた。
- 既存への変更: MFA測定記録に `phoneme_sha256`・`boundary_kind: "estimated"`・`checks` を追加した。音素時刻には `confidence_status: "uncalibrated"` を付け、`confidence: 0.0` を実測0と区別する。既存の `confidence_calibrated: false` は維持した。
- 追加（歌詞不一致と候補評価）: `evaluate_lyric_alignment` は、MFAが形式的に成功しても転写音素が歌詞と一致しなければ `lyric_status: lyric_mismatch` として未校正（`confidence: None`、実測0ではない）で残し、`duration_teacher_usable` を False にする。未対応音素（促音など）と壊れた出力も例外にせず `unsupported_phoneme` / `invalid_format` で返す。`evaluate_boundary_candidates` は候補の音素並び・単調性・範囲・重なりを個別に検査し、検査に通った候補だけ既存の手動正解と誤差を比べる（参照が無ければ `unmeasured`）。既存の測定キーは変更していない。
- 未完了: 手動境界付き素材での誤差測定は実素材が必要なため未実施（未計測と表示される）。歌詞修正時の再アラインを行う測定キャッシュ（旧記録を読む側）は本作業では作っていないため、判定関数のみ用意した。`evaluate_lyric_alignment` を `MfaAlignmentResultReader` の失敗経路（現状は `ValueError` で停止）へ接続する作業は未実施で、既存の失敗挙動を変えないため残件とした。`universal_features.py` の保存フィールド接続と C# 側の読取は #124 の未統合により着手していない。

### #127 Q10 信頼度の測定状態・校正・用途別評価への引渡しを統一する

- 目的: 信頼度の測定状態・校正・用途別評価への引渡しを統一する。
- 先行: #117, #122, #123, #124, #125。
- 触るもの: `D/models/` のconfidence value/status(既存は `double AsrConfidence`/`AlignmentConfidence`)、`P/dataset/` の TrainingAssessment系(その名の型は不明。v1-training の `TrainingEligibilityService` 等は提案名で、未確認)。
- 契約: raw_score、score_kind、calibration_status、model/source revision、校正データID の共通契約。calibration_status は v1-training の status 語彙(`measured` / `uncalibrated` / `unavailable` / `legacy_unknown` / `invalid`)に合わせる。ECE/Brier/層別校正誤差(ラベルがある場合のみ)。学習weightのQへ calibrated/uncalibrated を渡す。再学習fingerprintを更新。
- 完了条件: 未計測・未校正・測定済0を区別。UIに0〜1のスコアを正解率として表示しない。#80/#83 の schema と矛盾しない。
- テスト: 自動=score_kind異種比較禁止、unknown、測定済0、domain shift、job fingerprint、古いrecord。校正評価=ラベル付き素材(Q00a)。
- 非目標: 学習weightの数式変更(#83)。
- 一部解消: 保存項目は [quality-gates.md §4](../v1-quality/quality-gates.md)(`raw_score`、`score_kind`、`model_revision`、`calibration_status`、`calibration_dataset_id`)。status の語彙の対応は D-20 で確定済み(`calibrated`→`measured` など。変換は #127 が実装する)。フィールドの型は正本に無い(根拠なし)。
- 根拠なし: [quality-gates.md §4](../v1-quality/quality-gates.md) は「少数サンプルのECEだけで安全だと決めない」とするが、最低ラベル量の数値は無い。D-00 に従う。

#### #127 実装記録（Python worker側の契約・合成データで確認した範囲）

- 実装: `confidence_contract.py` を追加した。`ConfidenceValue`（raw_score・score_kind・calibration_status・model_revision・calibration_dataset_id・calibration_domain）の組合せ検証、旧記録の読込（欠落は `legacy_unknown`、未知の値は `invalid`、D-20の対応表）、同一score_kindのみの比較、UI表示文（未校正を正解率と呼ばない）、重みのQへ渡す値（未校正0はNone、測定済0は0.0）、領域違いでの未校正化（domain shift）、学習ジョブの指紋、Brier・ECE・層別ECE（最低件数未満は `insufficient_labels`）を定めた。
- 候補判定への引渡し（追加）: `to_selection_candidate` で指標ごとの信頼度を候補判定（`candidate_selection.py`）の入力へ変換し、`measured_metric_names` で校正済みの指標名を集める。測定済みの値だけ生スコアを入れ、未校正・未計測は `None` にする（未校正0を声の消失として機械除外しない）。
- score_kind の異種比較禁止（追加）: 同じ指標の `score_kind` が有効な候補の間で違えば、値を比べず全候補を `invalid:score_kind_mismatch:<指標名>` で除外し、判定は `unknown`・理由 `score_kind_mismatch` とする。`score_kinds` を持たない既存の入力は従来どおり判定する。
- C#側の実装（追加）: `src/data/YourSinger.Data/models/ConfidenceValueRecord.cs` に `ConfidenceValue` を追加した。Python契約と同じ組合せ規則（未計測は値を持たない、測定済は校正データIDが必要、語彙外の状態は拒否）、旧形式の読込（状態欠落は `legacy_unknown`、score_kind欠落は `unknown`）、同じ score_kind の値だけの比較（異なる種類は `ArgumentException`）、未校正の値を重みの品質入力にしない（測定済0は0.0として残る）、領域違いでの未校正化、画面の表示文を持つ。`TrainingMeasurement` に `score_kind`・`model_revision`・`calibration_dataset_id`・`calibration_domain` を任意で追加した（nullは書き出さないため、旧JSONと同じ形で保存され、旧JSONも読める）。UVD区間に `AsrScoreKind`・`AlignmentScoreKind` を任意で追加した（記録が無ければ `unknown`）。
- 校正記録（追加・CPU確認）: `build_calibration_record` を追加した。正解ラベルが無ければ `status: unmeasured`（理由 `no_labels`）を返し、指標を作らない（未計測を0にしない）。ラベルがあるのに `calibration_dataset_id` が空なら ValueError で拒否する。測定時は Brier・ECE（件数不足なら `insufficient_labels`）・`calibration_dataset_id`・`calibration_domain`・`model_revision`・件数を残す。テスト: `tests/worker/test_confidence_contract.py` の3件（未計測・出所の保存・件数不足）。ECE/Brierの実測値は非公開のラベル付き素材（#117）が必要なため未実施。
- 再学習fingerprint: `TrainingInputFingerprint.Version` を `training-input-v2` に上げ、品質指標の score_kind・モデル版・校正データID・領域を指紋に含めた。既存の学習入力の指紋は変わるため、古い学習結果は再利用されない。
- 表示（追加）: `TrainingAssessmentPresenter` は測定済の0〜1値を「%」（正解率に見える）で出していたため、「スコア 0.20」の形に変えた。
- テスト: `dotnet test tests/YourSinger.Process.Tests` で 878件合格・失敗0（変更前は863件合格）。追加の `ConfidenceValueTests` 15件は、異種比較の拒否・未計測・測定済0・未校正0・校正なしの測定済拒否・領域違い・旧JSON・由来欄の書出し条件を確認する。指紋とビルダーの接続は `TrainingInputFingerprintTests` で確認する。
- 未完了: (1) 校正データIDを区間へ配線する作業。現在のUVD区間は校正情報を持たないため、C#の `measured`（実測）は Python契約の「校正済」を意味しない。既存の重み計算を変えないため、ビルダーは `ConfidenceValue.Create` を通していない。(2) ECE・Brier の C# 側の計算。(3) 学習weightの数式変更（#83の別policy）。依存の #122・#124 が未統合のため、実データの score_kind の配線は行っていない。ECEの最低件数・bin数は根拠が無いため呼出元の引数とし、既定値を置いていない（D-00）。
- 未検証: ECE・Brier の実測は非公開のラベル付き素材が必要なため未実施（未計測と表示）。
- 未検証: 実モデル・実ラベル付き素材での校正誤差は未実施（未計測と表示）。

### #128 Q11 複数モデル協調の精度改善を実素材・最終音声まで比較検証する

- 目的: 精度改善を実素材と最終生成音声まで比較検証する。
- 先行: #121, #122, #123, #124, #125, #126, #127, #109, #110。
- 触るもの: `quality-gates.md`、test runner、`docs/implementation-v1-14.md`(既存)、実GPUテスト記録。
- 契約: 記載なし(比較表と release gate)。
- 完了条件: 未検証を改善確定と表示しない。低SNR・歌唱高音・複数話者で重大退行を増やさない。品質・速度・対応GPUの比較表。根拠不足の処理は既定オンにせず旧経路へ戻せる release gate。
- テスト: 実GPU・実素材=DER/JER、分類macroF1とabstain、CER/歌詞誤認、F0 RPA/オクターブ誤り、残BGM/声質劣化の層別評価。学習データ固定でトーク/歌唱の出力を比較。標準/軽量/高品質のVRAM・時間・サイズ。自動=破損、音声消失、失敗時fallback、モデル資源欠損、rollback。
- 非目標: v2 Source Profile駆動Adaptive Training、新規TTS研究。
- 解消([v1-training/implementation-plan.md](../v1-training/implementation-plan.md) の Phase 5a): #109 は A30(実GPUのSBV2 fine-tune/scratch と読み上げ試験)、#110 は A31(実GPUのDiffSinger fine-tune/scratch と歌唱試験)。
- 一部解消: 閾値は D-23 に従い Baseline 後に定める。評価方法は客観指標と試聴の併用([quality-gates.md §3](../v1-quality/quality-gates.md) の生成トーク・生成歌唱。「必ず試聴も確保」「客観指標のみでは主観的品質は確定できない」)。

## 要決定一覧

各節の判定(解消 / 一部解消 / 根拠なし)を Issue 番号つきで再掲します。

- 解消: #129 近似重複の検知方式 / #117 非公開素材の評価場所 / #118 time_transform・candidate_id / #130 採用の基準値(D-23)/ #121 閾値(D-23)/ #125 #119 を先行に加えない / #126 PR #68 との着手順(D-12)/ #128 #109・#110 の内容
- 一部解消: #129 層・分割(件数と比率は根拠なし)/ #117 失敗率の定義(分母は根拠なし)/ #122 第2encoder(導入の要否は根拠なし)/ #123 分類器の候補(ライセンス経路は D-21)/ #124 needs_review の基準(数値は根拠なし)/ #125 F0推定器(RMVPE系を優先評価、採用はD-21の後)/ #127 契約フィールド(型は根拠なし)/ #128 重大退行の閾値(D-23)と評価方法
- 根拠なし: #119 簡易診断の閾値 / #130 資料の置き場 / #120 追加モデル起動の判定主体 / #121 選択理由の可視化先 / #122 窓長とoverlap検知の手法 / #123 window長と ambiguous の閾値(暫定値は実装済み・未校正) / #124 追加ASR方式 / #126 AP/SP分類の担当Issue / #127 校正の最低ラベル量

# v1-08 実装設計: 自動補完・補正

## 対象と現在の範囲

Issue #9。回帰検証は #15。

学習入力へ適用する処理は、低信頼区間の自動除外、元音声で確認できる短い音高欠損の補完、および利用者が明示採用した生成会話候補の追加である。
生成会話候補は対象話者の既存Style-Bert-VITS2モデルが必要な実験経路で、詳細は `docs/phoneme-supplements.md` を参照する。実モデルの推論完走・補完精度・学習品質は未検証。
未学習話者のゼロショット生成、音素ラベルの自動再認識、歌唱の広い音域・発声条件への変換は未実装。
対象を記録しただけの処理や、生成候補を保存しただけの状態を補完成功とは扱わない。

## ON/OFF

`AutoCorrectionSettings.Enabled` は既定ON。`PitchCompletion.Enabled` は音高補完だけの個別設定で既定ON。
OFFでは補完ファイルを生成せず、元の音高・有声性を使い、採用済みの生成会話も追加しない。
手動除外、話者統合、分類修正はON/OFFに関係なく有効。元録音、抽出音声、保存済み共通音声データ、観測特徴は上書きしない。
生成会話は機械検証だけでなく、別画面での試聴確認と採用操作を必要とする。ジョブ計画のたびにモデルを起動して生成し直すことはしない。

## 状態と適用状況

`state` は observed / weak_observed / estimated / corrected / rejected を保持する。
`application_status` は unknown（適用情報がない旧記録）、not_required（観測の記録）、applied（実施済み）、deferred（保留）を区別する。
旧API名 `AppliedCorrections` は互換性のため残すが、保留記録も含むため利用側は適用状況を見る。
音素名を変更前後に同じ値で保存しただけの処理を「補正済み」としない。
未観測音素は話者単位で集計し、他人の観測や生成音声の採用でその話者の録音済み音素を増やさない。

## 短い音高欠損の補完

`PitchGapInterpolator` と `PitchFeatureCompletionService` を `src/process/YourSinger.Process/processing/dataset/completion/` に置く。
この処理はC#で完結し、Pythonや追加MLモデルを必要としない。
入力は歌唱区間の時刻付きF0・音量・有声性のJSON配列で、`universal_features.py` の形式を使う。
0 Hzまたは信頼度0.45未満の正のF0を候補にする。信頼できる正のF0は変更しない。

採用条件:

- 欠損は既定60ミリ秒以下。先頭・末尾から外挿しない。
- 両端とその一つ外側に60～1200 Hz、信頼度0.8以上の観測がある。
- 前後の有声性と音量が十分で、両端差2半音以下、外側との変化1半音以内。
- 同じ母音 a / i / u / e / o の範囲内で音素信頼度0.65以上。子音・無声化母音・音素境界を跨がない。
- 欠損区間の特徴音量に大きな低下がない。
- 元PCM16モノラルWAVの該当フレームの実効振幅0.008以上。
- 候補F0周期で元音声の正規化相関0.9以上。解析窓は40ミリ秒または3周期の長い方。

一つの欠損区間の全フレームが条件を満たす場合のみ対数周波数上で線形補間する。
一定の220 Hzが続く元波形で特徴が `[220, 0, 0, 220]` なら、条件通過時に `[220, 220, 220, 220]` へ補完する。
これは特徴の補完であり、録音自体の穴を合成するものではない。
補完フレームの信頼スコアは最大0.65で、集約PitchReliabilityを水増ししない。
F0平均・標準偏差、有声率、音高幅は学習用の投影で更新する。

### 制約

閾値は未校正の初期設計値であり、相関を正解確率と呼ばない。
現在の音素時刻抽出には等分割の近似が残るため、音素範囲の一致だけで採用せず元波形を併用する。
周期的な伴奏などの誤判定を完全には排除できない。実素材の精度と学習品質は別途検証する。

## 音高補完の保存とキャッシュ

```text
features/completion/short-vowel-gap-1/<入力指紋>/
├─ f0.json
├─ voicing.json
└─ manifest.json
```

入力指紋に元波形、3種類の特徴のSHA-256、区間・話者・音素情報、補完設定、アルゴリズム版を含める。
一時ディレクトリで完成させてから公開し、再利用時は内容を検証する。
元音声・特徴が途中で変われば失敗し、途中の一時ディレクトリを除去する。
後続区間の失敗時に先行して完成したキャッシュは残る場合があるが、元データと保存済み設定は書き換えない。

`metadata/auto-correction.json` に、話者、区間、開始・終了フレーム（終端を含まない）、変更前後の値、入力指紋、元と補完後のパス、手法、スコア、採用・保留理由を保存する。

## 学習入力への接続

`TrainingDatasetSnapshotService` が手動編集を投影し、`AutoCorrectionService` が音高補完と採用済み生成会話の追加を行う。
歌唱のDataset BuilderはON時に補完後F0を参照する。生成会話はトークのDataset Builderだけへ渡し、歌唱と混ぜない。
生成会話に音素時刻・F0・観測信頼度を捏造して付けない。生成物の出自は候補記録と生成専用区間IDで保持する。
観測の再抽出・分離・文字起こしは行わない。
設定・適用記録・生成区間を入力指紋へ含める。設定・入力や候補採用が変われば古いジョブは再作成を要求する。
補正処理版はv1-08.7。旧ジョブの移行は `docs/training-job-recreation.md` を参照する。

## 検証と残件

`PitchCompletionTests` は既知の正弦波・無音・雑音を使い、実値補間、条件不足の保留、原本不変、キャッシュ破損拒否、設定・内容変更、キャンセル、手動除外の維持を検証する。
`PhonemeSupplementTests` とPython候補検証テストは、差し替えたモデル応答で候補隔離・採用・OFF・原本不変・古い候補拒否を検証する。これを実話者の音素生成成功や学習品質改善の証明としない。
実Trainerの完走、外部ソフトでの推論、初回モデルがない話者の補完、誤ラベル再認識、歌唱条件付き生成は未完了。

## 参考

- Praat公式の音高解析説明: https://www.fon.hum.uva.nl/praat/manual/Sound__To_Pitch__raw_autocorrelation____.html
- 音素候補生成のAPI・モデル資料は `docs/phoneme-supplements.md` に記載。

音高補完はPraatアルゴリズムの再実装ではなく、候補周期の限定的な検証である。

## 文字起こしの自動再確認（v1-08.5）

低信頼の文字起こしを即座に別文字列へ置き換えない。
自動補正ON時に限り、ASR信頼度0.35以上0.65未満かつalignment confidence 0.35以上の観測会話・歌唱区間を再確認する。
0.35未満の区間は従来どおり外れ値として除外し、この再確認で救済しない。

同梱ASRを次の2条件で再実行する。

- beam size 5
- beam size 1

両結果をpyopenjtalkで音素化し、音素列が完全一致した場合だけ補正候補とする。
さらに次をすべて満たす必要がある。

- 2方式のうち低い方の再認識信頼度が0.72以上
- 観測ASR confidenceから0.12以上改善
- 正規化後の文字起こしが元観測と異なる
- 候補文字列・音素列・音声長が有効

条件を満たした場合、学習用投影の `Transcript`、`Phonemes`、`AsrConfidence`、`AlignmentConfidence` だけを更新する。
観測UVDは保存し直さない。
補正OFFにすると観測値へ戻る。

CorrectionRecordには次を保存する。

- state: corrected または weak_observed
- method: transcript-consensus-1
- application_status: applied または deferred
- original_value
- corrected_value
- confidence
- 採用・保留理由

手動transcript overrideがある区間は対象外とし、利用者の編集を自動補正で上書きしない。
同梱workerまたはASRモデルがない場合も処理全体を失敗させず、deferredとして観測値を保持する。
worker自体の破損や不正応答など、単なる未配置ではない異常は成功扱いにせずエラーとする。

この方式は2つの独立した認識モデルによる多数決ではなく、同じローカルASRのdecode条件違いによる整合確認である。
そのため自動補正が常に正しいことを意味しない。実素材での誤訂正率・改善率の評価は#15の実測対象とする。

## 他音素からの生成会話の話者特徴推定（v1-08.6）

Issue #9の「他音素から話者特徴を推定できる構造」に対応する。
明示的に採用された生成会話のみに、同じ話者の**別の音素を含む観測会話**から話者特徴を推定する。
生成音声に由来する値や補完結果を録音済みの観測値に昇格させない。

`SpeakerFeatureEstimator` は次の条件をすべて満たす区間だけを参照する。

- 同じ話者、Speech区間、`source_id`が`generated:`で始まらない観測区間
- ASRおよびアラインメントのconfidenceがともに0.65以上
- 個別音素のconfidenceが0.65以上で、今回の補助対象**以外**の音素を少なくとも1つ含む
- 有限値のSpeakerEmbeddingが存在し、参照区間どうしで次元が一致する
- 無声化母音 `I/U` は `i/u` とみなして補助対象から除外する

参照ベクトルを区間単位で平均し、L2正規化して**学習用投影の生成区間**へ設定する。
参照の不足・次元不一致・不正値・平均ベクトルのノルム不足・不正な候補検証値では推定を保留し、空のSpeakerEmbeddingを維持する。
観測区間や、既に話者特徴を持つ区間を上書きしない。

`CorrectionRecord` は `estimated` と `applied / deferred` を区別する。
適用時のmethodは `cross-phoneme-speaker-feature-estimation`、結果ベクトルを `result_values` に記録する。
confidenceには**生成候補の話者類似度**を記録する。これは推定が正しい確率ではない。

補完OFFではこの推定を一切適用せず、観測UVDと50音の観測回数を変更しない。
適用結果は学習入力の指紋に含まれ、旧ジョブは設定を確認して再作成する。
現時点では共通中間表現への話者特徴の付与であり、Style-Bert-VITS2やDiffSingerが埋め込みを直接条件として消費するわけではない。
本物の話者らしさが改善したことや、実モデルの学習品質改善を示すものではない。実素材での評価はIssue #15で行う。

## Python補完・補正エンジン（completion_engine、Issue #9）

この節は、学習前処理として純粋関数で「区間の状態・重み・推定・除外」を決定的に作るエンジンの契約を書きます。
実装は `src/process/YourSinger.Process/processing/ml/worker/your_singer_ml/completion_engine.py`、受け口は `src/data/YourSinger.Data/models/CompletionEngineManifest.cs` と `src/data/YourSinger.Data/processing/CompletionEngineManifestValidator.cs` です。
上の `AutoCorrectionService`（v1-08.x）とは別経路です。worker の要求 `build_completion_dataset`（`completion_dataset.py`）から呼び出せます。C#の学習入力からの呼び出しと、既存の `AutoCorrectionService` との統合は未実施です。

### 入力と出力

- 入力は区間ごとのdictです。主なキーは `segment_id`、`speaker_id`、`domain`（talk / singing）、`source_id`（`generated:` で始まれば採用済みの生成会話）、`exclusion_reason`、`asr_confidence`、`alignment_confidence`、`phonemes`（音素と信頼度）、`f0_median_hz`、`duration_s`、`condition`（発声条件）、`speaker_embedding` です。
- 信頼度は `ConfidenceValue` の記録（`confidence_contract.py`）で渡します。`measured` だけを閾値で判定し、`uncalibrated`・`unavailable`・`invalid` は値として使いません。
- 出力は `segments`（区間ごとの状態・方法・適用状況・重み係数・記録）、`training_items`（使える区間の学習候補）、`estimates`（話者ごとの推定と区間の補間の記録）、`summary`、`input_fingerprint`、`dataset_fingerprint` です。
- 入力の順序には依存しません。区間IDの昇順に正規化してから判定し、同じ入力なら指紋も結果も同じになります。

### 状態と重み係数

| 状態          | 意味                                                                 | 重み係数               |
| ------------- | -------------------------------------------------------------------- | ---------------------- |
| observed      | 観測のまま使う（未計測・未校正の信頼度を含む）                       | 1.0                    |
| weak_observed | 測定済みの信頼度が低い、または音素ラベルが低信頼で、重みを下げて残す | 0.5（0.35未満は 0.25） |
| corrected     | 外れ値の境界補正、または再確認を満たした音素ラベルの補正を適用した   | 0.75                   |
| estimated     | 推定の記録、または採用済みの生成会話（ONのみ）                       | 0.5（生成会話）        |
| rejected      | 使用適格性・値の正しさで除外した                                     | 0                      |

- 区間の状態は、記録のうち最も優先される状態（rejected > corrected > weak_observed > observed）で決めます。重み係数は記録の最小値です。
- 重み係数は後段の重み付き学習（#83 の Q/U 式）へ掛ける低減係数です。除外の代わりに使うため、低品質な区間も有用な情報が残れば学習候補に残ります。

### 除外と低重みを分ける

- **除外（rejected）**: `user_excluded`、`wrong_speaker`、`unreadable_audio`、`no_usable_voice`（使用適格性）、`invalid_value`（負・非有限の特徴値）、`no_usable_information`（音素・有効な音高・話者特徴がいずれも無い）、`extreme_outlier`（話者内の分布から極端に外れ、外れた特徴を除くと使える情報が残らない値）、`generated_disabled`（OFF時の生成会話）です。
- **低重み（weak_observed）**: 測定済みの信頼度が低い区間は除外しません。`very_low_confidence:asr` などの理由で重みだけを下げます。
- **未計測・未校正**: 信頼度が未計測・未校正・無効の場合は、除外も低重みもしません。理由コード（`confidence_unmeasured:asr` など）だけを残します。

注意(決定): 既存のC#の `AutoCorrectionService` は、測定済み信頼度が0より大きく0.35未満の区間を除外しません。weak_observed（method `low-confidence-retained`）として残し、重みは品質に応じて下げます。測定済み0は有用な情報が無い失敗として除外します。本エンジンも同じ決定に揃え、測定済み0（文字起こし・アラインメントのどちらか）を rejected（reason `no_usable_information`、method `measured-zero-confidence`）にします。0より大きく低い測定値は weak_observed です。

### ON/OFF の切替

- **ON**: 信頼度の低い区間の重み低減、音素ラベルの補正・保留、外れ値の補正と低重み保持・破棄、欠損音素の推定、少量の音素の補助推定、欠損音高の補間、採用済みの生成会話の追加を行います。
- **OFF**: 観測を優先します。使用適格性と値の正しさによる除外だけを行い、重みは全て1.0、推定・補正・生成会話の追加はしません。
- 外れ値の補正は、50音の観測が十分にあっても行います（被覆の充足で止めません）。
- ON/OFF で入力指紋は必ず変わります（`enabled` を含むため）。`dataset_difference(on, off)` は区間ごとの差（状態・方法・適用状況・重み・使用可否・除外理由・学習投影の値）と、推定記録の差を一覧にします。

### 外れ値と補正

- 対象は `f0_median_hz` と `duration_s` です。話者内の中央値とMAD（対数尺度）で頑健なzを求めます。
- 有効な値が5件未満の特徴（話者ごと）では判定しません（少量データ）。ばらつきは1半音（log2で1/12）未満にしません。
- z が3.5を超え8以下なら、中央値の境界へ戻します（`robust-outlier-correction`）。観測値は残し、補正後の値は学習投影の `projected` に入れます。
- z が8を超える極端な外れ値は、区間を無条件に破棄しません（Issue #9「低品質素材の無条件破棄を防止する」）。
  - その特徴を除いても学習に使える情報（音素・話者特徴・破棄しない音高）が残る場合は、外れた特徴だけを補正境界（z=3.5の位置）へ写し、重み係数0.25の学習候補にします（state=`corrected`、method=`robust-extreme-outlier-downweight`、reason=`extreme_outlier_downweighted:<特徴>`）。
  - 残る情報が無い場合だけ区間を破棄します（`extreme_outlier`）。長さだけ、測定済みの信頼度だけでは残る情報と数えません。
  - 破棄する特徴が2つ以上ある区間では、互いを残る情報として数えません。
- 音高の補間（`context-range-interpolation`）は、観測値ではなく学習投影の `projected` の音高で集計します。補正した極端な値が補間へ漏れないようにするためです。
- 補正の強さの記録は未校正のスコアです。確率として扱いません。

### 音素ラベルの補正と推定

- 文字起こし再確認（v1-08.5）が出した補正候補は、2方式が完全一致し、信頼度0.72以上、改善量0.12以上、かつ元と異なるラベルの場合だけ採用します（`transcript-consensus-1`）。
- 採用しなかった補正候補と、測定済みで低信頼の音素ラベルは `phoneme-label-review` として保留の記録を残し、被覆に数えません。
- 補正候補が学習入力の区間や元ラベルに無い場合は、古い候補として拒否します。
- 話者の被覆は、数えてよい音素（測定済みで閾値以上、または未計測）で判定します。
  - 0件の音素は `missing-phoneme-generation` の記録にします。他音素の参照区間（ASR・アラインメントが測定済みで閾値以上、話者特徴あり）から話者特徴を推定できれば、`cross-phoneme-speaker-feature-estimation` として適用します。参照が足りなければ保留にします。
  - 1〜2件の音素は `sparse-support-prior` として、話者の音高の中央値を補助推定します。
- 推定値は `estimates` に分けて記録し、観測の音素数や観測値を書き換えません。生成音声の音素時刻・F0を捏造しません。
- 推定の一貫性（参照と中心の余弦類似度）は未校正のスコアで、推定が正しい確率ではありません。

### 発声条件・音域の補間

- 音高が欠損した歌唱区間は、同じ話者・同じ発声条件の音高が2件以上あればその中央値（対数尺度）、無ければ話者全体の中央値で `context-range-interpolation` として記録します。
- 無声（F0=0）の区間は補間しません。補間値は学習投影へ反映せず、推定の記録として残します。

### 指紋

- `input_fingerprint`: エンジン版、ON/OFF、閾値、被覆の音素、入力の区間と補正候補の正規化済みJSONのSHA-256です。
- `dataset_fingerprint`: エンジン版、ON/OFF、学習候補（状態・重み・学習投影・話者特徴）と推定記録のSHA-256です。
- 閾値や判定規則を変えたら `ENGINE_VERSION` を上げ、旧ジョブの再作成を要求します。

### UI説明の文言

- `DESCRIPTION_ON` と `DESCRIPTION_OFF` を定数として用意しています。同じ文言を C# の `AutoCorrectionDescriptionPresenter`（`YourSinger.Process.Processing.Dataset`）が持ち、学習設定タブの「学習用データを自動補完・補正する」の下に表示します。チェックの切替に合わせて説明文も切り替わります。
- `AutoCorrectionDescriptionPresenter.Describe` は ON/OFF の文に「もとの録音ファイルは書き換えません。」を添えます（v1-12 の説明文の要件）。文言を変えるときは Python の定数と C# の定数を同じ差分で更新します。
- 文言は効果を断定しません。「本人らしさが下がる」「必ず本人に近い」などの断定は書きません。`tests/YourSinger.Process.Tests/AutoCorrectionDescriptionTests.cs` が、断定語を含まないこと・ONとOFFが別の文であること・録音を書き換えない注記があることを確認します。

### 検証（合成データ・実行済み）

- `tests/worker/test_completion_engine.py`（29件）は、架空の合成値だけを使います。状態遷移、測定済み0の保持、未計測・未校正の非除外、誤話者の除外、外れ値の補正と破棄、極端な外れ値の低重み保持と条件付き破棄、音高補間が補正後の音高を使うこと、補正は被覆が十分でも行うこと、補正候補の採否、古い候補の拒否、欠損・少数の音素の推定、音高補間、無声の非補間、ON/OFFの差分と指紋、入力順の非依存、OFF時の生成会話の除外を確認しています。
- `tests/YourSinger.Process.Tests/CompletionEngineManifestTests.cs`（5件）は、snake_case のJSONを読み、語彙違い・除外の矛盾・学習候補の不一致・OFFの補正混入を拒否することを確認しています。

### 未実施・残件

- **実素材・実モデルでの精度と学習品質は未検証**です。閾値（0.35・0.65・0.72・0.12・外れ値のz値・最小件数）は初期の未校正値です。実素材の評価は #15 で行います。
- 実モデル（Style-Bert-VITS2・DiffSinger）での推論完走、欠損音素の実生成、誤ラベルの再認識（実ASR）は、このエンジンの範囲外で未実施です。
- Pythonのworker入口（`main.py`）からの呼出し、C#の学習入力への接続、既存 `AutoCorrectionService` との統合は未実施です。
- 既存C#の0.35未満除外と本エンジンの低重み保持の方針差は、0より大きく0.35未満を低重みで保持する方針に統一して決定しました(測定値0は除外)。
- 推定した話者特徴を学習器の条件（埋め込み）として消費する経路は未接続です。
- UIへの説明文の統合は別Issueです。
- GPU・Windows・非公開データ（私的音声・歌詞）での検証はクラウド環境では実施できず、未実施です。

### C#からの呼び出し（#9）

- 受け口: `src/process/YourSinger.Process/processing/dataset/completion/CompletionDatasetService.cs`（要求の作成と実行）と `CompletionDatasetResult.cs`（応答の厳格な検証）です。worker の要求 `build_completion_dataset` を使い、既存の `MlWorkerClient` 経由で呼び出します。
- 要求へ渡す区間: 話者が確定し、内容種別が 話す（talk）または歌（singing）の区間だけです。話者が無い区間は `speaker_unassigned`、曖昧な内容は `content_ambiguous` として、理由つきで結果に残します。
- 信頼度の写し方: 測定済みは `measured` とし、校正データIDに固定値 `pipeline-measured-unrecorded` を付けます。未校正は `uncalibrated`、無効は `invalid`、未計測・旧形式は記録を作りません（未計測扱い）。
- 音素の信頼度: C#側に校正状態が無いため、`uncalibrated` として渡します。音素の値だけで除外・低重みにはしません。
- 結果の検証: 状態・重み係数（0〜1）・必須の指紋を確認し、学習候補は使用可能な区間だけを許します。不正な応答は例外にし、空の結果として扱いません。
- 既知の未接続事項（未実施）:
  - 校正データのIDは記録されていないため、固定値で区別しています。実際の校正データIDを記録する作業は別途必要です。
  - 手動除外（`user_excluded`）は、現在の学習データの修正項目に対応する項目が無いため、エンジンへ渡していません。
  - 感情・話し方（condition）は未接続のため、`unknown` として扱われます。
  - `AutoCorrectionService` の学習投影への統合は未実施です。現在の学習データは従来の判定のままです。
- 検証: `tests/YourSinger.Process.Tests/CompletionDatasetServiceTests.cs`（16件、合成値）。実際の worker と結合して、C#が作った要求を Python の補完エンジンに通し、測定済み0が rejected、0.2 が weak_observed、測定済み0.9 と未計測が observed になることを確認しました。

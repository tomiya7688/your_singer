# 話者・会話/歌唱・文字起こしの多証拠照合

## 全体設計

```text
Segmentのraw/sep/cleaned候補
  ├─ Speaker candidate（複数窓の話者embedding + 話者切替/overlap）
  ├─ Speech/Singing candidate（音響・F0・時間パターン/曲伴奏の複数特徴）
  ├─ Transcript candidate（原音・整音・分離音ASR、必要時第2方式）
  └─ Transcript phonemes（日本語正規化と辞書・ユーザー修正）
        ↓
EvidenceConsistencyEvaluator
        ↓
Speaker / Content / Text / Phoneme の仮説と来歴を保存
        ↓
用途別Dataset Builder + 補完/補正 + 必要に応じたレビュー
```

複数モデルの同意をとれば必ず正しいわけではない（同じ学習データ・同じ音声劣化で共通誤りが生じる）。**一致・不一致は観測値、正解率は検証により校正した場合だけ**表示する。

## 1. 話者識別

現在の `speaker_analysis.py` はSpeechBrain EncoderClassifierから区間embeddingを抽出し、全体クラスタとcos類似度を使う。これをv1のbaselineとして保持する。

改善方式:

1. 一つの長いsegmentをそのまま1個のembeddingにせず、VADと話者切替候補に基づく短い**重複窓**で複数のembeddingを取得。最短区間などモデルの要件はbackend定義。
2. 短区間・音楽混入・重複話者・無声のみなど、判定が困難な区間に `embedding_unreliable` を付与し、無理に単一人物を確定しない。
3. 原音からのembeddingと軽処理候補を比較し、異なる収録条件でも安定したcluster centroidを作る。高品質の代表区間をanchorにし、推定だけで人物名は付けない。
4. 第2系列のspeaker encoderが利用可能なら、**モデルごとのsimilarityとcluster margin** を保持し、同一話者候補を照合する。選んだ二つのencoderの出力次元が異なるならそのまま平均しない。
5. 音楽付き歌唱で同じ人の話し声/歌声が遠くなる（ドメイン差）ケースを別評価。歌唱/発話の類似度だけで別人と確定しない。
6. 2人同時発話・合唱・重なりを検出した場合は、その区間を単一話者の純粋音声として学習しない。分離し検証できた候補のみ採用。
7. クラスタ統合・セグメント除外のユーザー修正は最優先。再クラスタで上書きしない。

`cosine_similarity` を0〜1へclampした値は**正解確率ではない**。現行 `speaker_confidence` のschema互換を保ちつつ `score_kind=cosine_similarity_clamped`、`calibration_status=uncalibrated` を追加する。

### 話者判断・比較の例

```json
{
  "segment_id": "seg_12",
  "speaker_candidates": [
    {"speaker_id": "spk_1", "model": "encoder-A", "similarity": 0.79, "margin_to_next": 0.08},
    {"speaker_id": "spk_1", "model": "encoder-B", "similarity": 0.66, "margin_to_next": 0.03}
  ],
  "overlap_status": "unknown",
  "decision": "needs_review",
  "decision_reason": ["small_margin", "cross_domain_singing"],
  "calibration": "uncalibrated"
}
```

数値はフォーマットの**例示値**であり実際の合否閾値ではない。閾値は校正用素材で評価する。

### 1.1 実装状況（Q05 / #122）

本節は `speaker_analysis.py` の複数窓化と `SpeakerAnalysisRecord` の拡張を記述します。合成データによる単体テストだけで確認しており、Q00の話者正解での評価と実音声での確認は未実施です。

**実装したこと**

- 区間を1.5秒の窓に0.75秒ずつずらして分け、窓ごとに埋め込みを取ります（`plan_windows`）。末尾は区間の終わりに届く窓を1つ足します。
- 区間の代表ベクトルは窓埋め込みの正規化済み平均です。区間のクラスタは cos距離の平均連結（打ち切り距離0.30）で作ります。sklearn とtorchは遅延importに変え、計算部はnumpyだけで動きます。
- 次の区間は話者へ確定せず `review_candidates` に理由付きで回します。
  - `low_information`: 1.0秒未満、または窓が無い区間です。
  - `overlap_suspected`: 窓同士の最大cos距離が0.50以上の区間です。二人の重なりの疑いとして扱い、単一話者の純教師データにしません。
  - `tied_score`: 最も近い他の話者中心との距離差が0（同点）です。
  - `small_margin`: 距離差が0.02未満です。
  - `not_nearest_centroid`: 所属した話者中心が最近傍ではありません。
- 確定した区間の `assignments` には次の値を保存します。
  - `score_kind`: `cosine_similarity_clamped` です。
  - `calibration_status`: `uncalibrated` です。
  - `cluster_margin`: 最近傍他話者との距離差です。単一話者ならnullです。
  - `duration_sec`: 区間長です。
  - `confidence` は従来どおり 1 - cos距離 のclampです。正解確率ではありません。
- 旧schemaの記録は `ScoreKind` などの既定値で読みます。旧データは `cosine_similarity_clamped` と `uncalibrated` として扱われます。

**手動修正の保持（再解析時）**

- 再解析は前回の保存結果を読み、手動の区間除外を和集合で残します。
- 手動の話者統合は `MergeHistory` の `merged_segment_ids` を使って、同じ区間の集まりとして再適用します。統合先は新しい解析で最も多くの区間を持つ話者にまとめます。
- `merged_segment_ids` の無い旧統合記録は、前回の割当のうち統合先だった区間を使います。
- 統合後の合計時間は割当の `duration_sec` から求め直します。
- 実装は `SpeakerManualOverridePolicy.Apply` です。

**未実施・未決定**

- 第2 speaker encoder は導入していません。本Issueで導入するかは正本に無いためです。導入する場合は D-21 のゲートを通します。
- 閾値（0.30・0.02・0.50、窓長1.5秒）は暫定値です。Q00 の話者正解で校正していません。
- 違う話者の混入率が Baseline より悪化しないことは未検証です。talk/singing 差と別録音照合は合成ベクトルの単体テストだけで、Q00の話者正解での評価は未実施です。
- 1区間だけで構成される話者（単独クラスタ）は、自分の中心との距離が0になるため confidence が1.0、cluster_margin が最近傍他話者との距離になります。自己一致で確定して見えるため、扱いは未決定です。
- 長い区間（60秒）・別録音の同一話者・窓判定を通した重なり区間は合成ベクトルの単体テストで確認しています（`RecordingAndLongSpeakerTests`）。
- 手動の話者ごとの選択フラグ（`user_selected`）は再解析では引き継ぎません。

## 2. Speech/Singing分類

現行 `content_classification.py` はpitch比率・pitch安定性・有声持続等をルールで合成。ラップ、詠唱、語り調、揺れの少ない歌唱、伴奏付きMCでは境界が曖昧。

改善:

1. 短時間のwindowごとに `speech/singing/overlap/other` から得られる特徴を推定し、同一segment内で変化するなら**境界候補を作って再分割**。
2. 特徴は、歌唱専用分類器のスコア・F0持続/動的変化・音楽存在・語の音節持続・発声区間・ASR特徴など複数系列。音楽があるから歌唱、F0が安定するから歌唱、とは即断しない。
3. 少なくとも既存ヒューリスティック+独立系統の分類器/特徴の結果を比較できる経路にする。GPU不足時は計算可能な候補と未実行候補を区別。
4. 矛盾時は`ambiguous` と観測を保存し、用途別 `review` または利用可能な特徴だけで処理。違う用途への教師データ流用はしない。
5. **ユーザーに仕分けを強制しない。** 学習対象が十分あれば曖昧区間を保留して進む。修正した場合はその区間の下流のみ再計算。

保存契約:

```json
{
  "segment_id": "seg_12",
  "hypotheses": [
    {"model": "rule-v1", "raw_scores": {"speech": 0.42, "singing": 0.58}, "calibrated": false},
    {"model": "classifier-B", "raw_scores": {"speech": 0.70, "singing": 0.30}, "calibrated": false}
  ],
  "decision": "ambiguous",
  "reason_codes": ["hypotheses_disagree"],
  "manual_override": null
}
```

### 2.1 実装状況（Q06 / #123、基点 d730e95）

本節は `window_classifier.py` の窓判定と、前処理結果への記録を記述します。閾値はすべて暫定値で、実音声での校正は行っていません。合成信号の単体テストだけで確認しており、gold setでの誤投入率と実素材での確認は未実施です。

**実装したこと**

- 1.0秒の窓を0.5秒ずつずらし、窓ごとに `singing` / `speech` / `ambiguous` / `silence` を判定します（`classify_windows`）。特徴は既存のF0推定、有声比、トーン性、スペクトル変化量、ZCR分散です。
- 同じlabelが続く窓を区間にまとめます（`merge_windows`）。
- 前処理は原音を1回読み、診断と同じサンプルから窓判定を作って `window_segments` に保存します（`preprocessing.py`）。`schema_version` は1、`threshold_status` は `provisional_uncalibrated` です。
- 音声サンプルが読めない入力では `window_segments` は `null` です。サンプルレートが8000Hz未満の場合は `status: unavailable` と理由を残します。
- C#側は `AudioPreprocessingRecord.WindowSegments`（null既定）として読みます。旧記録には無いため `null` になります。

**未実装・未実施**

- 前処理の分岐には使っていません。判定結果は記録のみで、分離の有無や候補の選択には使いません。
- 独立系統の音響分類器と追加特徴（`score_kind`）は未実装です。判定は窓の音響特徴に対する規則だけで、F0推定は既存の関数を再利用しています。
- `mixed` の区分は未実装です。MCから歌唱への途中変化、ラップ、息声、短歌唱は、条件が矛盾する窓として `ambiguous` に入ります。
- `ContentClassificationRecord.cs` と既存の `content_classification.py` との比較・接続は未実装です。窓判定は `AudioPreprocessingRecord` にだけ保存します。
- ユーザーの修正（override）による後段だけの再処理は未実装です。
- MC＋歌唱、短歌唱、ラップ、BGM付きMC、手動overrideの実素材での確認は未実施です。gold setでのspeech⇔singingの誤投入率も未測定です。
- 既存の前処理キャッシュ（`StageVersion` は据え置き）では `window_segments` は `null` のままです。記録を作り直すには前処理を再実行してください。

## 3. トーク/歌唱文字起こし

現在の `transcription_alignment.py` のfaster-whisperをbaselineとして維持し、次を追加。

1. まず候補音声（raw/sep/cleaned）へASRをかけた結果の**文字列、各時間範囲、logprob等の生スコア、モデル版**を保持。最初は適切な2候補で比較し、曖昧区間だけ追加認識。
2. 候補間の日本語文字正規化（全半角、句読点、数字、読み変換等）を行うが、原文を壊さず `normalized_text` を別保存。
3. 漢字の読み曖昧性、歌詞の伸長母音、促音/撥音、ラップ、BGM混入を誤認しやすいケースとして記録。歌唱は特に音声認識だけで歌詞が確定したとみなさない。
4. 異なるASR backendまたは辞書/言語制約で候補が違うときは、音素列整合・音響似合い度・他の候補との合意・文脈情報を使い `best_candidate` を選ぶ。**候補一致だけを正解率として表示しない**。
5. 音が無い箇所に歌詞を「補完」して教師ラベルに追加しない。歌詞なし/不確かな部分は `needs_review` または適切な非教師の話者特徴として保持。
6. 信頼度の扱い: 現行の `avg_logprob`→sigmoidは**確率校正ではない**。この変換値を `calibrated_probability` と呼ばず、raw/logprobとcalibration statusを持つ。音響雑音帯での校正誤差を別途測る。
7. 文字起こし修正後に古いMFA整列を再利用しない。トランスクリプトのfingerprintが変わるたびにphonemization/alignを影響範囲のみ再実行する。

### 候補記録例

```json
{
  "segment_id": "seg_12",
  "hypotheses": [
    {
      "id": "asr-raw",
      "input_audio_sha256": "...",
      "model_id": "faster-whisper",
      "model_revision": "...",
      "text": "きみの声が",
      "normalized_text": "きみの声が",
      "score": {"kind": "avg_logprob", "value": -0.42, "calibrated": false}
    }
  ],
  "selected_hypothesis_id": "asr-raw",
  "selection_reasons": ["phoneme_alignment_supported"],
  "manual_override_revision": null
}
```

### 3.1 実装状況（Q07 / #124）

本節は `transcript_candidates.py` の候補保存・評価・歌詞修正の記録を記述します。CPUで動く合成データの単体テストだけで確認しており、実ASR・実音声・正解データ（#117）での文字誤り率の比較は未実施です。

**実装したこと**

- 候補は `TranscriptCandidate` に、入力種別・候補音声SHA-256・方式と版・原文・生の `avg_logprob`（`calibration_status: uncalibrated`）・単語時刻を持たせます。`candidate_id` は内容から決まり、同じ候補の重複は1件にします。
- ASR方式は `TranscriptSource` で差し替えます。`collect_candidates` は全方式を全入力に当て、失敗を候補と分けて記録します。
- 票数は「方式と版」の組で数えます。同じ方式を raw と sep に当てた場合は1票です。単語整合は票に加えません。
- 音素整合の成否と理由（`aligned` / `no_units` / `no_valid_units` / `no_phonemes` / `phoneme_mismatch`）を候補ごとに保存し、選択候補との音素差分を `mismatch_from_selected` に残します。
- `build_transcript_manifest` で候補・失敗・評価・主候補の投影（`projection`）を1つの保存用辞書にまとめます。`MANIFEST_SCHEMA_VERSION` は `transcript-manifest-1` です。
- `apply_lyric_correction` で利用者の歌詞修正を記録します。旧原文の単語時刻から `plan_reanalysis` の計画を作り、再解析が必要なときは候補ごとの音素整合を `stale`（理由 `lyric_corrected`）にします。候補音声と入力マニフェストは変更しません。

**未実装・未実施**

- 辞書制約つきのASR方式は未実装です。インターフェースだけを用意しています。
- マニフェストの実ファイル保存と、`universal_features.py` の共通UVDへの接続は未実装です。現行の前処理は単一のASR結果だけを使います。
- 「文字誤り率（CER）をbaselineと比較する」は、正解データ（#117）が無いため未実施です。`compare_with_baseline` は関数だけ用意しています。
- 実音声の低SNR・ラップ・BGM混入などでの一致率と、信頼度の校正は未測定です。

## 4. 不一致解決と影響管理

- **独立証拠の種類別**に評価。ASRと音素アラインメントが同じ誤歌詞に引きずられても二重の正解根拠にならない。
- すべての候補が不一致なら `unresolved` を認める。訓練できない/ユーザー確認が必要な理由を記録。
- `ManualOverride`、`source_hash`、音声候補hash、各model revision、選択規則versionをfingerprintへ含める。
- 完了ではない状態を完了扱いしない。モデル未搭載・精度不足・予算不足は別reason。
- 共通UVDでは主候補のみが従来フィールドへ投影され、全hypothesisは別manifestを参照する。原データ上書きは禁止。

## 5. テスト

- MC+歌唱（同一ファイル内切替）、ラップ、歌唱高音、短い話し声、話者2人重複、BGM混入、強い圧縮。
- 独立モデルが一致/不一致するケース、正しくないが一致しているケースで確率を捏造しない。
- 歌詞修正→旧音素・alignment再利用禁止、同じハッシュなら再解析不要。
- 曖昧な歌唱区間をトーク正解へ誤配分しない。
- talk/singing双方のspeaker feature sharingは、適格性と用途の根拠を検証する。
- 評価はDER/JER、分類macro-F1、文字CER/WER、歌詞文字正解率などを使い、音声合成結果までつなげて確認する（別文書 `quality-gates.md`）。

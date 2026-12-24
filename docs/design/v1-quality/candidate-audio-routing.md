# 複数音声候補・用途別入力選択

## 目的・責務

歌唱素材だけでなく会話・配信・ライブ録音も入力される。**原音を必ずDemucsへ通す**のではなく、原音・軽処理・音源分離・追加整音の候補を同じ時間基準で保存し、後段の目的ごとに使う音声を決める。

現行: `preprocessing.py` → `vocal_separation.py` → `audio_quality.py`、`AudioPreprocessingRecord`。これらへ互換性を保ちながら候補情報を追加する。

## 1. 音声候補の形式

```text
Source (immutable)
  ├── decoded_pcm（常に生成・基準時計）
  ├── raw_conditioned（必要ならDC/clip処理など、可逆性を記録）
  ├── separated_model_A（music/vocal共存時）
  ├── separated_model_B（モデル間照合の必要時）
  ├── denoised（必要時。原音/分離音それぞれの派生にできる）
  └── repaired（学習候補。元観測とは別に保持）
            ↓
     CandidateSelector(task=ASR|speaker|F0|acoustic_training|talk_training)
```

**モデル候補の初期例**: 既存Demucs htdemucs、別系統の音源分離モデル（MDX系・RoFormer系等）、音声向けノイズ抑制器。これは固定採用済み一覧ではない。配布可否・ライセンス・CPU/GPU・計測改善を確認したものだけ実際の選択肢に登録。v1では少なくとも**系統が異なる2方式の候補を生成・比較できる**ことを目標とし、特定製品名を固定要件にしない。

## 2. ワークスペース保存契約(schema 1)

保存先は`metadata/audio-candidates/<source-id>.json`です(原本`sources/`と既存の`separated/`・`cleaned/`の名前は変えません)。型、保存・検証、前処理からの記録は実装済みです。

```json
{
  "schema_version": "1",
  "source_id": "src_a",
  "source_sha256": "基準音声のSHA-256",
  "canonical_audio": { "path": "extracted/a.wav", "sample_rate": 48000, "frames": 480000 },
  "candidates": [
    {
      "candidate_id": "cand-...",
      "parent_candidate_id": null,
      "parent_audio_sha256": null,
      "method": "vocal_separation",
      "model_id": "separator-A",
      "model_revision": "locked-sha",
      "revision_status": "recorded",
      "settings_sha256": "...",
      "audio_path": "separated/a.wav",
      "audio_sha256": "...",
      "sample_rate": 44100,
      "channels": 2,
      "frames": 441000,
      "time_transform": { "offset_samples": 0, "scale_num": 160, "scale_den": 147 },
      "coverage": "full",
      "status": "valid",
      "invalid_reasons": []
    }
  ]
}
```

- 時間対応は`基準標本位置 = offset_samples + 候補標本位置 × scale_num ÷ scale_den`です。比は基準と候補の標本化周波数を約分した値です。
- `coverage`が`full`の候補は親の全区間と一致し、`slice`は親の区間内に収まる必要があります。親が無い候補は基準音声が親です。端数は基準と候補の1標本ずつまで認めます。手元の素材4件では、分離後(44.1 kHz)を48 kHzへ換算した長さと整音後の長さの差は0〜1標本でした。合成音4件(48 kHz、約3〜12秒)をDemucs 4.0.1で分離した場合、抽出音声との差は48 kHz換算で0.06〜0.96標本でした。
- 候補IDは`source_id`、親音声(無ければ基準音声)のhash、生成方法、モデル名と版、設定hash、時間対応から決めます。保存順や表示順に依存しません。
- `revision_status`は`recorded`、`legacy_unknown`(旧記録でモデル版が分からない)、`not_applicable`(モデル不使用)です。版を推測で埋めません。
- パスは作業領域からの相対パスだけを保存します。領域外、絶対パス、リンク先が領域外のものは拒否します。作業領域を複製しても記録は有効です。リンクは行き先の途中も1段ずつ確認します。検査の後で別の処理がリンクを差し替える場合は防げません(作業領域へ書ける利用者は信頼する前提です)。浮動小数のWAVは32bitか64bit、拡張形式はsubformatがPCMか浮動小数のものだけを受け付けます。
- 検証は記録も音声も書き換えず、状態と理由を返します。理由は`file_missing`、`path_not_relative`、`path_invalid`、`path_outside_workspace`、`link_outside_workspace`、`not_wav`、`unsupported_format`、`no_format`、`no_data`、`empty`、`truncated`、`partial_frame`、`unreadable`、`header_mismatch`、`hash_mismatch`、`canonical_invalid`、`id_mismatch`、`duplicate_id`、`revision_status_mismatch`、`time_transform_mismatch`、`time_range_mismatch`、`parent_missing`、`parent_hash_mismatch`、`parent_cycle`、`parent_invalid`、`digital_silence`です。
- 保存は`.lock`ファイルで排他し、固有名の一時ファイルへ書き切ってから置き換えます。追記は読込から保存まで排他する`UpdateAsync`を使います。壊れた記録は内容の不正として報告します。この記録が無い旧プロジェクトは「未作成」として扱い、`AudioPreprocessingRecord`の形式は変えません。
- 原素材と旧派生音声は消しません。無効な候補も理由と一緒に残します。
- 評価値(`metrics`)と用途別の選択(`task_decisions`)は、それを計算する後続Issue(#119、#122以降)で項目を追加します。
- 分離候補(`vocal_separation`)が完全な無音で、親に音がある場合は`digital_silence`として無効にします。完全な無音は閾値を使わずに判定できる唯一の喪失です。小さすぎる音や声の欠けの判定は、#117のBaseline測定後に基準を定めます(D-23)。

前処理(`AudioPreprocessingService`)は次のように記録します。

- 基準音声は抽出音声です。候補は抽出音声そのもの(`raw`)、分離(`vocal_separation`、親は`raw`)、整音(`denoise_normalize`、親は分離)、原音の軽整音(`raw_denoise_normalize`、親は`raw`、保存先は`cleaned_raw/`)です。区間分割の音声は候補に含めません。
- 原音の軽整音は分離より先に作ります。失敗しても前処理は続け、進捗の文言で知らせます。
- 分離以降(分離、無音の確認、整音、区間分割、品質分析)が失敗した場合、workerは`error_message`を持つ結果を返します。分離と整音のパスは空にし、原音や混合音声を代わりに入れません。前処理は作れた候補と理由を記録してから、呼び出し元へ失敗を送出します。
- 既定の出力(`cleaned_audio_path`、学習元)は、分離を通した素材では分離後の整音、会話寄りの素材では原音の軽整音です。ファイル名と項目は変えていません。原音の軽整音は比較用の候補で、用途別の選択は#121で定めます。
- 候補の記録(`candidate_manifest`)は、候補ごとに段階・版・モデルのhash・長さ・状態(valid・invalid・failed・skipped)と理由、時刻確認(ok・mismatch・not_checked)を持ちます。原音との長さの差が0.05秒を超えた候補は時刻ずれとして無効にします(暫定値)。
- 前処理の版は上げません。版を上げると既存プロジェクトの全素材でDemucsを再実行するためです。以前の成功記録を再利用する素材には原音の軽整音がなく、作り直した時点で追加します。
- 実測(2026-12-05、合成音8.0秒・48 kHz、Demucs 4.0.1、CPU版torch): 原音の軽整音の長さは原音と同じ384333標本でした。完全な無音の入力ではDemucsが失敗し(AssertionError)、原音の軽整音と理由が残りました。実際の歌唱素材では未確認です。
- workerは結果の`separation_model`で分離モデル名と版を返します。版は導入済みDemucsの版と同梱定義が挙げる重みのchecksum(例: `demucs-4.0.1:955717e8-8726e21a`)です。読み出せない場合は版を空にし、`legacy_unknown`にします。重みファイルの内容は毎回照合しません。
- 設定hashは前処理の版、段階名、段階の処理版から作ります。整音のfilterを変える場合は処理版を上げます。
- 同じ版の成功記録を再利用する場合はworkerを呼びません。記録が無ければ成果物から作り(版は`legacy_unknown`)、あれば再検証します。
- 再検証で抽出音声か成果物の内容の変化(`canonical_invalid`、`hash_mismatch`、`header_mismatch`)が分かった場合は、再利用せずworkerで作り直します。抽出音声が無い場合は作り直せないため再利用し、進捗の文言で知らせます。候補の記録を作る前に起きた変化は検出できません。
- 作り直した場合は同じIDの候補を置き換え、他の候補は残します。上書きされた音声を指す候補は無効になります。
- 記録の作成や検証に失敗しても前処理は成功のままにし、進捗の文言で知らせます。壊れた記録は上書きしません。前処理記録の形式と学習入力(整音音声)は変えていません。

実装: `AudioCandidateRecorder`、`AudioCandidateManifest`、`AudioCandidateManifestRepository`、`processing/audio/candidates/`(ID・時間対応・WAVヘッダ・パス・検証)。試験: `AudioCandidateManifestTests`、`AudioCandidateRecordingTests`、`tests/worker/test_vocal_separation_model.py`。

## 3. 候補実行ポリシー

1. デコード品質、音楽らしさ、重複話者らしさ、VAD、クリッピング等を**原音から先に評価**する。
2. 音楽が弱い明瞭な発話区間は原音候補を優先する。不要なDemucsをかけて声質を変形させない。
3. 音楽・他話者の混入がある区間は少なくとも原音と分離/抑制候補を比較する。曖昧なら第2系統モデルで候補追加。
4. **音響学習**では残BGM・声の非自然な金属音・残響と話者類似性、**ASR**では認識整合、**speaker**では異なる録音間の話者一致、**F0**では音高軌跡・voicing・オクターブ不一致を評価する。
5. 選択後にも `second_best` / `unresolved` と不一致理由を残す。候補比較不能なら `unknown`。強制で偽の高confidenceを付けない。
6. 時間・GPU制限で全候補を実行できない場合は `budget_limited` と表示し、実行済み候補だけから選んだと記録する。

素材条件による分岐を実装しました(#119)。診断は原音の音量・無音率・調性から、会話寄り・音楽混入・無音・短い素材・判定不能に分けます。会話寄りは分離を省き、原音の軽整音を既定の整音にします。無音は分離せず理由を残して失敗にします。音楽混入・短い素材・判定不能は安全側で分離を通し、原音の軽整音と分離音の両方を残します。閾値は合成音で確認した暫定値で、実素材での校正は未実施です(分岐の基準は#117のBaseline測定後に定めます。D-23)。

## 4. `music_leak` の意味を正す

現行 `audio_quality.py` の `separated RMS / raw RMS` は、**分離後に残った音楽の割合を測定していない**。主に残留エネルギーの近似であり、`music_leak` としての信頼性を確かめずに重み付けへ流すのは危険。

新しい `music_residual_proxy` は、伴奏残存を示す分類器の出力、楽器帯域/声以外の構造成分、原音と残差の比較、手動正解付き評価で校正した指標等から作る。**音楽残存と声の加工歪みを別々に保持**する。

- 真の clean vocal reference がない素材では SDR/SIR/SAR を計算済みと表示しない。
- 合成混合（クリーン歌唱 + BGM）ではground truthがあるのでSDR等を評価可能。
- 会話を歌声分離した結果の改善効果も別途測る。
- 「音楽残存が少ない」だけで声質破壊・歌詞の脱落を許容しない。

## 5. スコアと採用根拠

各候補につき `separation_utility(task)` を以下の**ベクトル**として保持（単一scoreへ即時合算しない）。

- `speech_preservation`: VAD/音節・phoneme消失の有無
- `speaker_preservation`: 話者埋め込み・音色の整合性（評価対象の別モデルも使用）
- `background_residual`: 音楽や環境音残存
- `artifacts`: 非自然な音の発生、音割れ、位相・スペクトル異常
- `task_consistency`: ASR/F0/話者推定を再計測した整合
- `resource_cost`: 推論時間/VRAMと利用プロファイル

ここからルールと校正済み指標で用途別選択。スコア統合の係数は「高品質に見える」だけで採用せず、`quality-gates.md` のgold setを使って固定する。

**実装状況（Q04・#121）**: 用途別の選択は `candidate_selection.py` で実装しました（採用条件の版 `q04-provisional-1`）。閾値と重みは暫定値で、gold set による校正は未実施です。候補ごとの判定（`candidate_verdicts`: adopt・review・alternative・exclude と `reason_codes`）と、閾値の上書き（`thresholds`、既定値は `DEFAULT_THRESHOLDS`）を追加しました。詳細は [実装パケット](../packets/accuracy-q00-q12.md) の #121 節を参照してください。

追加で次を実装しました（CPUの合成データで検証、実素材・Q00 gold setでの校正は未実施）。

- モデル版の混在（同じ指標で `model_revisions` が候補間で違う）は、score_kind の混在と同じく比較せず `invalid:model_revision_mismatch:<指標>` で除外し、`unknown` にします。
- 元音（`is_original`）が比較可能なら `fallback_candidate_id` に元音IDを入れます。判定が `supported` でない時は呼出元がこの元音を使い、元音が比較できない時は `None` にします。
- `audio_quality.to_candidate_metrics` は分離後のRMS比を `separated_energy_ratio`（score_kind `separated_rms_ratio`）として渡し、`music_residual` と `artifact` は未測定（None）にします。RMS比から残BGMの割合を主張しません。
- `AudioPreprocessingRecord`（C#）と `processing/dataset/` への保存項目の追加は、この変更では行っていません。

## 6. 誤判定・劣化への対策

- 完全な無音でないのに分離後に音声が消えた → 元音に戻し、候補を `invalid_speech_loss` と記録。
- 元音の方が声質/ASRが良い → 元音を利用。分離実行の事実と採用を分ける。
- 複数分離器が一致しない → 相互の音声を安易に足し合わせない。波形平均は位相・音色劣化の危険。
- 音量だけ高い音声を高品質扱いしない。メタデータの音量正規化・リミッター影響を考慮。
- 入力の一部だけBGM有り → **区間別**に選択可能。source全体へ単一候補を押し付けない。
- 出力の差分評価に同じモデルの判定結果を独立根拠として二重計上しない。

## 7. 回帰テスト

- 明瞭な会話のみ、BGM付き歌唱、MC+歌唱、二人同時発話、強い残響、音割れ、短い歌唱。
- time transform: raw とsepの時刻対応、44.1k↔16k、先頭・終端の境界で1frame以上のずれがないか。
- 元音、sep A、sep Bのファイル/hashが一致せず、同じ設定ならcache再利用。
- 音声が消えた候補は `invalid` で採用されない。原音が残る。
- ボーカル残存エネルギーとBGM残留を別指標にする。
- 音声候補の最適選択は、ground truthのあるデータと実学習の両方でベースライン比較する。

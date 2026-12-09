# 現行単一路線のBaseline評価

- 目的: 現行の処理を同じ入力と設定で再実行し、正解付き素材だけを指標にできるようにします(Issue #117)。
- 状態: 評価スクリプト、現行F0のBaseline、現行の歌声分離のBaselineは実装済みです。文字起こし・話者・分類のBaselineと、実素材の実GPU評価は未実行です。
- 最終確認日: 2026-12-05
- 関連: [正解付き評価データ](gold-set.md)、[品質ゲート](quality-gates.md)、[F0の測定記録](../../verification/2026-12-05-baseline-f0.md)、[分離の測定記録](../../verification/2026-12-05-baseline-separation.md)

## 構成

| ファイル                               | 役割                                                                    |
| -------------------------------------- | ----------------------------------------------------------------------- |
| `tools/quality/evaluate.py`            | gold と予測を突き合わせ、状態と指標を報告します                         |
| `tools/quality/metrics.py`             | F0・有声と文字誤り率の定義です                                          |
| `tools/quality/baseline_f0.py`         | 現行workerの自己相関F0を実行して予測を作ります(numpyが必要です)         |
| `tools/quality/baseline_separation.py` | 現行workerの歌声分離(Demucs)を実行して分離のBaseline manifestを作ります |

## 予測の形式(schema_version 1)

`run`(実行設定。空にできません)と`items`(`item_id`ごと)を持ちます。`f0`は`status`と`frames`(`time`・`voiced`・`hz`、時刻は昇順)、`transcript`は`status`と`text`です。`status`は`ok`・`failed`・`not_run`です。

`run`は、構成名、コードやモデルのrevision、設定、実行していない構成要素を持ちます。鍵の順序に依存しないSHA-256を`config_hash`として報告します。

## 状態

| 状態       | 意味                                 |
| ---------- | ------------------------------------ |
| `measured` | 正解と予測があり、指標を数えました   |
| `missing`  | 正解がありません。指標を作りません   |
| `not_run`  | 正解はありますが、予測がありません   |
| `failed`   | 実行に失敗しました。失敗率に数えます |

失敗率は`failed ÷ (measured + failed)`です。`missing`と`not_run`は分母に入れず、件数を別に示します。DERは、gold の形式に話者区間の正解が無いため常に`missing`です。

派生音声と、同じhashの2件目以降は、itemごとの結果は出しますが分割の集計に入れません。

## 指標の定義(metric_version 1)

- 時刻: 正解の各時刻に最も近い予測を当てます。差が5.1 msを超える場合は`uncovered`です。
- `raw_pitch_accuracy`: 正解が有声の点のうち、有声と予測して差が50 cent以内の割合です。
- `voicing_recall` / `voicing_precision`: 有声の判定の再現率と適合率です。
- `gross_pitch_error`: 両方が有声の点のうち、周波数の差が20%を超える割合です。
- `octave_error`: 両方が有声の点のうち、差が1オクターブの整数倍(±50 cent)の割合です。
- `cer`: NFKCにして空白と句読点を除いた文字の編集距離を、正解の文字数で割ります。

## 時刻の基準

現行の特徴は、40 msの解析窓の開始時刻を保存します。`--time-reference window_start`(既定)は現行の保存値のまま評価し、`window_center`は窓の中央として評価します。どちらを使ったかは`run`に残ります。

## 実行

```powershell
python tools/quality/build_synthetic_gold.py artifacts/quality/public-synthetic
```

```powershell
python tools/quality/baseline_f0.py artifacts/quality/public-synthetic/manifest.json artifacts/quality/predictions.json
```

```powershell
python tools/quality/evaluate.py artifacts/quality/public-synthetic/manifest.json artifacts/quality/predictions.json --output artifacts/quality/report.json
```

報告は`item_id`と数値だけを持ち、書き起こしを含めません。非公開素材の報告はGitとCIに置きません。

## 分離のBaseline

Demucsを導入したPythonで実行します。GPUや大量のメモリを使うため、共通キューの`gpu-training`で起動します。

```powershell
python tools/quality/baseline_separation.py artifacts/quality/public-synthetic/manifest.json artifacts/quality/separation.json artifacts/quality/separated
```

出力は`run`・`config_hash`・`items`・`summary`です。itemごとの`status`は`ok`・`failed`・`not_run`です。`ok`は出力のhash、標本化周波数、チャンネル数、フレーム数、入力との長さの差、完全な無音かを持ちます。Demucsが無い場合は`not_run`(`model_missing`)で、失敗率を作りません。分離の正解(伴奏の無い参照音声)がgoldの形式に無いため、SDRなどの品質指標は持ちません。

分離音声の保存先が評価音声と同じパスになる場合は、何も書かずに終了します。非公開素材のパスを表示しないように、分離中の標準出力と標準エラーは捨て、失敗は例外の型だけを残します。

Demucsは既定で入力をPythonの乱数でずらします。workerは分離中だけ乱数の種を固定し、呼び出し元の乱数の状態は戻すため、同じ入力と実行環境では出力が一致します([測定記録](../../verification/2026-12-05-separation-seed.md))。Baselineはworkerが使う種を`run`の`settings.shift_seed`に残します。

## 未実行

- Faster-Whisper、話者、分類の予測を作る入口
- 分離の品質指標と、その正解の形式
- 非公開の実素材の注釈と、実GPUでのBaseline実行
- DERの正解の形式と定義

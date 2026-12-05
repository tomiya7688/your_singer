# 歌声分離workerの乱数の種を固定した後の再現性(2026-12-05)

## 結論

workerが分離中の乱数の種を固定すると、公開合成素材3件の出力は2回の実行で一致し、固定前にBaselineツール側で種を固定した測定の出力hashとも一致しました。

## 条件

- モデル・装置・素材: [固定前の測定](2026-12-05-baseline-separation.md)と同じです(htdemucs、demucs 4.0.1、torch 2.8.0+cpu、CPU、`public-synthetic`のmanifest SHA-256の先頭`db68fe1e04e3e592`)。
- コード: `vocal_separation.py`(SHA-256の先頭`6dc7ee57ee20b4e9`)。`DemucsVocalSeparator.separate_vocals`が`random.seed(0)`を呼びます。Baselineツールは種を固定しません。
- 方法: [Baseline評価](../design/v1-quality/baseline-evaluation.md)の分離のコマンドを、共通キューの`gpu-training`で2回実行しました。

## 結果(合成素材)

3件が`ok`、失敗0件で、2回のBaseline manifestは全体が一致しました(`config_hash`の先頭`747a018a6ca91e3f`)。

| item           | 出力のSHA-256(先頭) | 固定前の測定の種固定時 |
| -------------- | ------------------- | ---------------------- |
| tone_speech_a  | `866c7467c8562403`  | 一致                   |
| tone_singing_b | `085454f3fa8735fd`  | 一致                   |
| tone_speech_c  | `edfcb23ddbc46bed`  | 一致                   |

## 考えたことと限界

- `shifts`は1のままで、ずらし量が入力に依存しない値になる点だけが変わります。分離の方式は同じため、前処理の版(`StageVersion`)は上げていません。固定前に作った出力は、同じ方式の別の実行結果として再利用します。
- 偽のDemucsを使う試験で、出力が一致し、呼び出し元の乱数の状態が変わらないことを確認しています。
- 実歌声、GPU、別の装置やスレッド数での一致は未確認です。

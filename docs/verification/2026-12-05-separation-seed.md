# 歌声分離workerの乱数の種(230)を固定した後の再現性(2026-12-05)

## 結論

workerは分離中だけ乱数の種を`DEMUCS_RANDOM_SEED`(230)に固定します。公開合成素材3件の出力は、2回の実行でhashが一致し、Baselineのmanifestも全体が一致しました。Baselineの`settings.shift_seed`は、workerが使った値(230)を記録しています。

## 条件

- モデル・装置・素材: htdemucs、demucs 4.0.1、torch 2.8.0+cpu、CPU。公開合成素材`public-synthetic`のmanifest SHA-256の先頭は`db68fe1e04e3e592`です。
- コード: `vocal_separation.py`(SHA-256の先頭`cdc84ac8386a9320`)。`DemucsVocalSeparator.separate_vocals`が分離の直前に種230を設定し、終了後(失敗時も)に呼び出し元の乱数の状態を戻します。
- 方法: [Baseline評価](../design/v1-quality/baseline-evaluation.md)の分離のコマンドを、共通キューの`gpu-training`で2回実行しました。

## 結果(合成素材)

3件が`ok`、失敗0件、完全な無音0件で、2回のBaseline manifestは全体が一致しました(`config_hash`の先頭`5b9b522aadf43a32`)。

| item           | 出力のSHA-256(先頭) | 2回目 |
| -------------- | ------------------- | ----- |
| tone_speech_a  | `b267995fbb962b3d`  | 一致  |
| tone_singing_b | `d1acfcf1b84b3130`  | 一致  |
| tone_speech_c  | `fe71d59801d753ff`  | 一致  |

## 考えたことと限界

- 種0で固定していた以前の測定の出力hash(`866c7467c8562403`など)は、現在のworkerの出力とは別物です。種を230に変えたため、その値は現在の挙動の根拠に使いません。
- `shifts`は1のままです。ずらし量だけが入力に依存しない値になるため、分離の方式は変えていません。前処理の版(`StageVersion`)は上げていません。
- 偽のDemucsを使う試験で、同じ入力は同じ出力になり、呼び出し元の乱数の状態が変わらないことを確認しています(`tests/worker/test_vocal_separation.py`)。
- 実歌声、GPU、別の装置やスレッド数での一致は未確認です。

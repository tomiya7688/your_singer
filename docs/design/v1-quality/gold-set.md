# 正解付き評価データの形式と分割の検証

- 目的: 精度評価に使う正解ラベルの形式と、gold・validation・holdoutの分割を検証できるようにします(Issue #129)。
- 状態: 形式・検証ツール・公開用の合成データは実装済みです。非公開の実素材への注釈は未実施です。
- 最終確認日: 2026-12-05
- 関連: [品質ゲート](quality-gates.md)、[fixture](../../../tests/fixtures/quality/README.md)、[v1品質の入口](README.md)

## 問題と目標

同じ録音の別codec版や整音版がholdoutへ入ると、未学習の素材で評価したことになりません。推定結果を正解として保存すると、モデルの誤りを正解にしてしまいます。この2つを、評価を実行する前に機械的に止めます。既存モデルは実行しません。

## manifestの形式(schema_version 1)

manifestは1つのJSONです。集合は`set_id`と`set_version`で識別します。内容を変えたら`set_version`を上げます。未知の項目は拒否します。

| 項目                                   | 内容                                                                               |
| -------------------------------------- | ---------------------------------------------------------------------------------- |
| `item_id` / `source_id` / `session_id` | 素材の識別子、素材源(同じ録音・同じ動画)、収録session                              |
| `phrase_group` / `speaker_id`          | 同じ曲・フレーズの識別子と話者。不明は`null`です                                   |
| `content`                              | `speech` / `singing` / `mixed` / `unknown`                                         |
| `strata`                               | `clear_speech` / `bgm_live` / `mc_singing` / `overlap` / `compressed` / `low_data` |
| `split`                                | `gold` / `validation` / `holdout`                                                  |
| `visibility`                           | `public_synthetic` / `private`                                                     |
| `audio`                                | manifestからの相対パス、`sha256`、長さ、元のcodec、派生の種類、派生元の`item_id`   |
| `annotations`                          | `transcript` / `reading` / `f0` / `boundaries` の4種類                             |

注釈は`status`・`source`・`value`を持ちます。

- `status`は`annotated`・`unknown`(未注釈)・`not_annotatable`(注釈できない)です。`annotated`以外は`value`と`source`を`null`にします。
- `source`は`human`か`synthetic_truth`だけです。推定結果は正解にできません。
- F0の点は`time`・`voiced`・`hz`です。有声は正のHz、無声と不明は`null`です。0 Hzは書きません。
- 境界は`start`・`end`・`label`です。音声の長さを超える時刻は失敗です。

音声は16bit PCMのWAVです。ほかのcodecの素材はWAVへ復号し、元のcodecを`codec`に残します。

## 分割の検証

次のいずれかでつながる素材を1つのgroupにします。groupが2つ以上の分割にあれば失敗です。

- 同じ`source_id`、`session_id`、`phrase_group`
- 同じ音声hash、`derived_from`の派生元
- 音声指紋の一致

音声指紋(`envelope-zcr-corr-v1`)は、50 msごとの対数音量と零交差率の並びです。短い方をずらしながら相関を取り、両方が0.97以上の位置があれば一致とします。音量と標本化周波数の違いに影響されにくい方式です。

2秒未満の素材や、定常音のように揺れが無い素材は判定できません。分割をまたぐ判定不能の組があると、結果は`insufficient_evidence`で、合格にしません。

### 採用した理由と限界

標準ライブラリだけで動き、CIでモデルや追加依存が要らないため採用しました。外部の指紋ライブラリは、配布とライセンスの確認が増えるため採用していません。

- 一方がもう一方を含まない部分的な重なり、強い雑音の追加、速度や音高の変更は検知を保証しません。系統の項目を正しく記録することが先です。
- しきい値は合成素材の試験で確認した値です。実素材では未校正です。
- 全組を比べる純Pythonの実装です。長い素材が多い集合での所要時間は未測定です。

## 層と件数

層と分割ごとの件数を報告します。最低件数の根拠は正本に無いため、`policy.minimum_per_stratum`で指定します(省略時は1)。満たない層は`insufficient_evidence`と表示します。層の不足だけでは検証を失敗にしません。

## 実行と終了コード

```powershell
python tools/quality/gold_set.py <manifest.json> [--public-only]
```

| 終了コード | 意味                             |
| ---------- | -------------------------------- |
| 0          | 合格                             |
| 1          | 形式・hash・分割の問題があります |
| 2          | manifestを読めません             |
| 3          | 重複の判定の根拠が足りません     |

## 非公開素材の扱い

非公開素材とその注釈は、Gitの無視対象(`artifacts/`など)に置きます。`--public-only`は非公開の素材を含む集合を拒否します。問題の説明は`item_id`だけを示し、書き起こしやパスは含めません。`item_id`には人名を使いません。

## テスト

`python -m unittest discover -s tests/quality`で、形式、hash変更、派生と近似重複の分割漏れ、判定不能、非公開素材の拒否、公開manifestの再生成一致を確認します。

## 未決事項

- 非公開の実素材の収集と人手の注釈
- 実素材での指紋しきい値の確認
- 層ごとの最低件数と分割比率の値

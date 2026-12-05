# 正解付き評価データのfixture

[正解付き評価データの形式と分割の検証](../../../docs/design/v1-quality/gold-set.md)に従う公開用の合成データです。

- `public-synthetic.manifest.json`: 合成素材の正解と分割です。音声はGitに入れず、次のコマンドで再生成します。

```powershell
python tools/quality/build_synthetic_gold.py artifacts/quality/public-synthetic
```

```powershell
python tools/quality/gold_set.py artifacts/quality/public-synthetic/manifest.json --public-only
```

- `baseline-public-synthetic.json`: 修正前の現行F0を上の合成素材に当てたBaseline記録です([現行単一路線のBaseline](../../../docs/design/v1-quality/gold-baseline.md))。比較用に残し、現在の基準ではありません。
- `baseline-public-synthetic-f0-period-fix.json`: 基音の整数分の1の誤りを直した後のBaseline記録です。現在の基準で、上の記録を置き換えます(#125・#223)。

非公開の実素材と、その注釈は、このフォルダにもGitにも置きません。

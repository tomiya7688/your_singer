# Pythonのpip・証明書bundle管理

## 目的

配布物の構築に使うPythonで、古いpipや古いCA bundle(certifi)が混ざらないようにします。
証明書インシデント対応(#48)で、次の最低版を全ての構築経路に要求します。

| パッケージ | 最低版     | 用途                                                                                                           |
| ---------- | ---------- | -------------------------------------------------------------------------------------------------------------- |
| pip        | 26.2.2     | 依存の取得                                                                                                     |
| certifi    | 2026.10.19 | pipやPython製ツールが参照するCA bundle                                                                         |
| uv         | 0.13.4     | `tools/dev/setup_trainer_runtimes.sh` が開発用venvの作成・依存導入に使います(起動時に版を確認して未満なら停止) |
| sigstore   | 4.5.1      | 現在は使用していません                                                                                         |

sigstoreは、リポジトリ内のスクリプト・CI・lockのいずれにも登場しないことを確認済みです(未使用)。uvは開発用スクリプトで使うため、上の最低版以上を要求します。

## 確認方法

構築に使うPythonで次を実行します。

```powershell
python -I tools/verify_python_trust.py
```

実行中のPythonの版、pipとcertifiの版、`certifi.where()`が指すCA bundleの実ファイル、bundle内のemSign/eMudhra系の認証局を表示します。
最低版を満たさない場合は終了コード1で終わります。

## 反映先

- `tools/diffsinger-training-requirements.lock.txt` と `tools/style-bert-vits2-training-requirements.lock.txt`: pipとcertifiの版を固定します。
- `tools/build_diffsinger_runtime.ps1` と `tools/build_style_bert_vits2_runtime.ps1`: 他の依存を取得する前にpip 26.2.2へ更新し、構築後に`verify_python_trust.py`で検証します。
- `tools/build_ml_worker.ps1` と worker の `pyproject.toml`: pipとcertifiを最低版以上にし、構築後に検証します。
- `.github/workflows/build.yml`、`package-worker.yml`: CI上のPythonとMFA用Conda環境を最低版へ更新し、検証します。
- `tools/dev/check.ps1`: ローカル検証用のvenvを最低版で作ります。

## 実際に参照するCA bundleの扱い

最低版のcertifiでも、bundleにはemSign/eMudhra系のroot証明書が残っています(2026.10.19 と 2026.10.23 で確認)。
certifiのbundleは「発行日以降の証明書だけを信頼しない」といった部分的な不信頼を表せないため、`verify_python_trust.py`は、これらを失敗にせず記録だけ行います。
問題対象の証明書チェーンが実際に信頼されないことの確認は、対象チェーンが特定できた時点で、その証明書を使ったTLS接続で別途確認してください。

## 構築済みの成果物

`artifacts/` 配下の構築済みruntimeは、本変更より前に作られたものは最低版を満たしません。再構築すると、更新後のスクリプトで最低版になります。

## 確認記録(#48・2026-12-05・クラウド環境のLinux)

| 対象                                             | 確認内容                                  | 結果                                                                                                              |
| ------------------------------------------------ | ----------------------------------------- | ----------------------------------------------------------------------------------------------------------------- |
| システムPython `/usr/local/bin/python3`(3.13.18) | `python3 -I tools/verify_python_trust.py` | pip 26.3、certifi 2026.11.20、終了コード0。CA bundle `/usr/local/lib/python3.13/site-packages/certifi/cacert.pem` |
| 同 ユーザー領域 `/root/.local`                   | pip・certifi・uv の導入                   | pip 26.3、certifi 2026.11.20、uv 0.13.13                                                                          |
| `artifacts/sbv2-venv`                            | `-I tools/verify_python_trust.py`         | pip 26.2.2、certifi 2026.10.19、終了コード0                                                                       |
| `artifacts/sbv2-venv-work`                       | 中身の確認                                | venvではなく requirements.txt のみ。確認対象外                                                                    |
| Dockerfile・配布用の別runtime                    | 検索                                      | 見つからず。確認対象外                                                                                            |
| sigstore                                         | リポジトリ内の使用箇所の検索              | 未使用。導入されていない                                                                                          |

- 未実施: 問題対象の emSign/eMudhra 系チェーンが、実利用環境で実際に信頼されないことの確認。bundle には emSign Root CA - G1 が残っています。対象チェーンを使うTLS接続での確認が必要で、この環境では行っていません。
- 未実施: CI(GitHub Actions)での実行確認。ローカルでの確認だけです。
- 注: システム側の pip は Debian 管理のため、`--break-system-packages` で上書きしています。この環境の一時的な導入です。

## 再確認記録(#48・2026-12-23・クラウド環境のLinux)

前回記録の後に同じ環境を再確認した結果です。更新は行わず、確認のみを行いました。

| 対象                                             | 確認内容                                  | 結果                                                                                                                                                                                           |
| ------------------------------------------------ | ----------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| システムPython `/usr/local/bin/python3`(3.13.18) | `python3 -I tools/verify_python_trust.py` | 終了コード1。pip 24.0(最低版 26.2.2 未満)、certifi 2026.10.18(最低版 2026.10.19 未満)。CA bundle `/usr/local/lib/python3.13/site-packages/certifi/cacert.pem`。bundle内のemSign/eMudhra系は0件 |
| 同 uv                                            | `uv --version`                            | uv 0.11.32(最低版 0.13.4 未満)。`setup_trainer_runtimes.sh` は起動時に停止する                                                                                                                 |
| 同 sigstore                                      | `pip show sigstore`                       | 未導入                                                                                                                                                                                         |

- 未対応: システムPythonのpip・certifi・uvの更新は、この環境の変更になるため行っていません。更新するまで、この環境のverifyは終了コード1のままです。
- 未実施: 問題対象の emSign/eMudhra 系チェーンを使うTLS接続での確認。bundleに該当が無いことは確認済みですが、実接続での信頼判定は行っていません。
- 未実施: CI(GitHub Actions)での実行確認。

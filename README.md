# your_singer

## ローカル素材フォルダ

開発時はリポジトリ直下の `local-projects/settings.json` に `trainingFolder` を設定すると、素材フォルダ選択画面の初期位置に使います。値には既存フォルダの絶対パスを指定してください。設定が無い場合やフォルダが見つからない場合は通常の選択画面を開きます。

`local-projects/` は Git 管理外です。音声素材と学習済み重みはリポジトリ外に保管してください。設定ファイルや実素材を GitHub へ追加しないでください。

ノイズを含む動画・音声素材から、対象話者の **歌唱モデル** と **トークモデル** を自動構築することを目指すプロジェクトです。

単一の綺麗な収録データセットを前提にせず、配信アーカイブ、動画、録音、音声ファイルなどのまとまった素材群から、音声抽出・分離・話者識別・区間分割・品質判定・学習用データ生成までを行い、既存の音声合成ソフトで利用できるモデルとして出力します。

> 現在は **開発段階** です。設計と仕様を固めながら、処理段階ごとの実装を `main` へ統合している途中で、**エンドツーエンドで実素材からモデルを作れる状態ではありません**。公開リリースもまだありません。

## 実装状況(2026-11-07 時点)

「実装」は `main` にソースとテストがあることを指します。合成fixture・単体テストの成功は、実際の雑多な素材や実GPUでモデルが生成できることを意味しません。

| 処理段階                                               | 状況                                                                  | 根拠・補足                                                                                       |
| ------------------------------------------------------ | --------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------ |
| 入力(フォルダ走査・指紋)、FFmpeg前処理                 | 実装(実素材での網羅検証は未)                                          | `processing/media/`、`processing/audio/`、`processing/project/`                                  |
| 話者分類・話者選択の補正                               | 実装(試作水準)                                                        | `processing/speaker/`                                                                            |
| 音素・MFA測定(日本語)                                  | 実装(worker連携)。実モデルでの精度は未検証                            | `processing/ml/worker`、[forced-alignment.md](docs/forced-alignment.md)                          |
| 共通dataset・カバレッジ診断・補完候補・重み方針        | 実装                                                                  | `processing/dataset/`、[phoneme-completion-candidates.md](docs/phoneme-completion-candidates.md) |
| 学習戦略の計画・モード解決・事前検証・実行記録の検証   | 実装(契約と単体テストまで。実学習での検証は未)                        | `processing/training/`                                                                           |
| 歌唱(DiffSinger系)学習入力・学習実行・出力検証         | 一部実装。重み付きサンプリングなどは未統合のPRあり。実GPU学習は未検証 | `processing/singing/`、[diffsinger-acoustic-input.md](docs/diffsinger-acoustic-input.md)         |
| トーク(Style-Bert-VITS2系)学習入力・学習実行・出力検証 | 一部実装。実GPU学習・実読み上げ検証は未                               | `processing/talk/`、[talk-trainer-bundle.md](docs/talk-trainer-bundle.md)                        |
| Exporter                                               | 実装(出力形式の検証まで。外部ソフトでの再生確認は未)                  | `processing/export/`                                                                             |
| GUI                                                    | 試作(Avalonia)。学習前診断・学習実行の画面接続は一部未                | `src/ui/YourSinger.App`                                                                          |
| 配布(ZIP・検証用ハッシュ・署名)                        | 構築手順は実装。公開リリース・正式署名は未                            | [release-signing.md](docs/release-signing.md)、`.github/workflows/package-worker.yml`            |

`main` に未統合の機能はオープンなPRにだけ存在し、完成済みとは扱いません([PR一覧](https://github.com/tomiya7688/your_singer/pulls))。

### 検証と制約

- CI(`.github/workflows/build.yml`)で、.NETのビルドと回帰テスト、Pythonワーカーの単体テスト、文書の照合を実行します。ローカルでは `pwsh tools/dev/check.ps1` で同じ検査ができます。
- 実GPUでの学習、実素材からの一連の生成、外部ソフトでの読み込み確認は、現時点で検証済みと言えません。
- 次に必要な作業は [実装Issue一覧](docs/design/v1-training/README.md) と [ロードマップ](docs/roadmap.md) を参照してください。

## 目標

v1 では、次の一連の処理を一つのソフトで完結させることを目標とします。

```text
動画 / 音声素材
    ↓
音声抽出・前処理
    ↓
ノイズ / BGM / 他話者の分離
    ↓
話者検出・話者選択
    ↓
発話 / 歌唱区間の分類
    ↓
音素・F0・タイミング等の解析
    ↓
品質チェック・必要に応じた補完 / 補正
    ↓
共通内部データセット
    ├─→ 歌唱モデル
    └─→ トークモデル
```

## v1 の基本方針

- **歌唱モデルとトークモデルの両方を生成可能**にする
- 片方だけ、または両方を選択して生成できる
- 入力は単一ファイルにも対応するが、**フォルダ入力を主用途として設計**する
- フォルダ配下の対応メディアを再帰的に読み込む
- フォルダ全体を一つの素材ライブラリ / プロジェクトとして扱う
- 複数話者が検出された場合、ユーザーが学習対象話者を選択できる
- 同じ人物が複数クラスタに分かれた場合は話者クラスタを統合できる
- 誤検出された区間は個別に除外できる
- 複数の話者を選択し、それぞれ別モデルとして生成することも想定する
- 日本語の50音・音素カバレッジを学習前に診断する
- データ不足は原則として学習禁止条件にせず、品質上の注意として表示する
- 不足・不安定な発音や声質の **補完 / 補正機能をON/OFF可能**にする
- 補完 / 補正は **デフォルトON** とする
- 低品質でも価値のある音声区間は一律除外せず、品質・学習上の価値に応じた重みで利用する
- トーク／歌唱の素材をユーザーが事前に仕分ける必要はない
- Fine-tuningだけでなく、歌唱／トーク双方で新規学習にも対応する
- 学習後の実音声生成・互換性・品質検証を重視する
- **出力目的と声の質感プリセットを選び**、会話/歌唱の量・多様性・品質から適切な学習方法を自動選択・組み合わせる
- クラシックな電子的音声から自然で高表現な声まで、プリセットは実現可能なBackend能力と対応づける
- 第三者開発者・Modユーザーが質感プリセットと学習戦略を追加できる拡張基盤を用意する
- ON時は欠損補完だけでなく、外れ値抑制、誤認識補正、特徴推定、条件間整合なども行う想定
- OFF時は、可能な限り観測された学習データを優先する
- 初期出力は独自形式よりも、**既存ソフトで読める一般的な形式への対応を優先**する
- 将来的には、スクリプトで声色や発声特性を時間変化させられる独自形式にも対応できる構造にする

## 初期出力候補

### 歌唱

第一候補として **OpenUtau / DiffSinger 系互換形式**を想定します。

### トーク

第一候補として **Style-Bert-VITS2 系互換形式**を想定します。

具体的な互換範囲、必要ファイル、学習方式は実装着手前に各プロジェクトの現行仕様を確認し、`docs/` 内の仕様として固定します。

## 入力

単一ファイルまたはフォルダを指定できます。UI上はフォルダ指定を主導線にします。

想定する代表的な入力形式:

- 動画: `mp4`, `mkv`, `webm`, `mov`, `avi`, `m4v`
- 音声: `wav`, `flac`, `mp3`, `m4a`, `ogg`, `opus`

実際のデコード可能範囲は FFmpeg 等のバックエンドに委ねる方針です。

## 話者選択

素材全体を横断して話者クラスタリングを行います。

```text
video01.mp4 → Speaker A / B
video02.mp4 → Speaker A / C
video03.mp4 → Speaker A

        ↓ 全体で統合

Speaker 01  91分
Speaker 02   7分
Speaker 03  16分
```

ユーザーは各話者を試聴して、モデル化する話者を選択できます。

## 50音・音素カバレッジ

ユーザー向けには「50音がどの程度揃っているか」を表示しますが、内部では単なる文字数ではなく、音素単位の出現量・文脈・発声条件も評価します。

例:

```text
50音カバレッジ: 43 / 46

不足:
ぬ / ぺ / ぽ

出現量が少ない:
ぎ / りょ / ふ

⚠ 一部の発音データが不足しています。
学習は続行できますが、該当する発音で品質が不安定になる可能性があります。
```

拗音、濁音、半濁音、促音、撥音、長音、外来語系の拡張音素なども別途評価対象にします。

歌唱モデルでは音素だけでなく、音域、母音伸長、高低音域での発声、子音→母音遷移なども品質診断に利用する予定です。

## 補完 / 補正

補完 / 補正機能はユーザーがON/OFFできます。**デフォルトはON**です。

### ON（推奨）

- 欠損音素の推定
- 少量データの補助
- 外れ値の抑制 / 破棄
- 誤ラベル・誤認識の補正
- 他の音や発声条件からの特徴推定
- 音素間・音域間・文脈間の特徴整合

単に「足りない音を人工的に作る」だけではありません。素材が汚い、偏っている、一部だけ発声が崩れている場合には、補正によって **ONの方が元話者の特徴に近づく可能性もあります**。

### OFF

推定による修正を最小限にし、観測された学習データを可能な限り優先します。十分に整った高品質な学習データがある場合や、素材に含まれる発声傾向を強く残したい場合に選択できます。

したがって、ON/OFFは単純な「高品質 / 低忠実度」「低品質 / 高忠実度」という関係ではありません。素材品質によって結果は変わります。

## 共通内部データセット

歌唱用・トーク用に前処理を完全二重化せず、一度解析した結果を共通中間形式に保存し、そこから各Exporter / Trainerへ渡します。

```text
project/
├─ sources/
├─ extracted/
├─ separated/
├─ cleaned/
├─ segments/
├─ rejected/
├─ metadata/
│  ├─ segments.jsonl
│  ├─ speakers.json
│  └─ styles.json
└─ features/
   ├─ phonemes/
   ├─ f0/
   ├─ energy/
   ├─ speaker/
   └─ style/
```

各セグメントには、元ファイル、話者ID、文字起こし、音素、F0、品質スコア、speech / singing分類などを保持します。

## 再解析の最小化

フォルダ前提のため、同じ素材ライブラリにファイルが追加された場合に全件を解析し直さない設計を目指します。

ファイルごとに次のような情報を保持します。

- path
- size
- modified time
- content hash
- analysis version

変更・追加されたファイルだけ再解析し、既存解析結果を再利用できるようにします。

## 将来構想

v1では既存形式への出力を優先しますが、内部はExporterを差し替え可能にします。

```text
exporters/
├─ diffsinger/
├─ style_bert_vits2/
└─ custom/
```

将来の独自形式では、モデル本体だけでなくランタイム制御とスクリプト層を持たせ、例えば以下のような声色変化を扱えることを想定しています。

```text
0.0s  voice = normal
2.4s  timbre = soft
4.0s  breathiness = 0.7
6.2s  formant = +0.15
8.0s  style = whisper
```

この独自形式は将来機能であり、v1の必須範囲には含めません。

また、v1.0.0後は元データの品質・種類・発声条件等をSource Profileとして解析し、将来的に素材に応じて学習データの重み・補完強度・sampling等を変えるAdaptive Trainingへ発展させる方針です。詳細は [バージョンロードマップ](docs/roadmap.md) を参照してください。

## ドキュメント

- [v1仕様](docs/spec-v1.md)
- [処理パイプライン](docs/pipeline.md)
- [内部データ設計](docs/data-model.md)
- [日本語音素境界の実測・配布資源](docs/forced-alignment.md)
- [DiffSingerの音響学習入力](docs/diffsinger-acoustic-input.md)
- [トーク学習用Trainerの同梱・構築](docs/talk-trainer-bundle.md)
- [モデル出力・互換形式](docs/model-outputs.md)
- **[学習システムの基本・詳細設計（正本）](docs/design/v1-training/learning-system-design.md)**
- [学習戦略・Mod Provider詳細契約](docs/design/v1-training/learning-strategy-protocol.md)
- [学習方式・重み付きデータ活用・品質検証](docs/training-strategy.md)
- [v1学習の詳細設計・実装Issue一覧](docs/design/v1-training/README.md)
- [質感プリセットの分類と音声合成方式](docs/design/v1-training/texture-preset-taxonomy.md)
- **[プリセットごとに学習方法を変える設計](docs/design/v1-training/preset-recipe-selection.md)**
- **[DiffSinger内部でも多様な質感を作る設計](docs/design/v1-training/diffsinger-preset-realization.md)**
- [素材傾向から学習方法を選ぶ設計](docs/design/v1-training/data-profile-strategy-selection.md)
- [学習戦略の第三者/Mod登録](docs/design/v1-training/strategy-plugin-api.md)
- [技術アーキテクチャ / 配布設計](docs/architecture.md)
- [バージョンロードマップ](docs/roadmap.md)
- [ライセンス方針](docs/license-policy.md)
- [将来構想](docs/future-format.md)

## 技術構成

v1 は以下を基本構成とします。

- メインアプリ: **C# / .NET / Avalonia**
- MLバックエンド: **Python / PyTorch**
- 設計: **UPD Commander Base Design + OOP**
- AI開発支援: **ai-context-reducer**
- ユーザーは Python / .NET Runtime を別途インストールしない
- 公開起動ポイントは原則 **YourSinger.exe 1箇所**
- 内部 worker / exe / DLL が複数存在することは許容する
- 学習はローカルGPUを基本前提とし、High Quality / Balanced / Lightweight 等のモデルプロファイルを切り替え可能にする
- oop-design-checker は任意の補助ツールであり、必須条件ではない

詳細は [技術アーキテクチャ / 配布設計](docs/architecture.md) を参照してください。

## 現在の優先順位

1. 仕様の固定
2. フォルダ中心の入力・プロジェクト管理
3. 音声抽出 / 分離 / 話者クラスタリング
4. 話者選択UI
5. 音声区間解析と品質診断
6. 共通内部データセット生成
7. 歌唱モデル出力
8. トークモデル出力
9. 両モデルの一括生成
10. キャッシュ・差分再解析

詳細はIssueと `docs/` を参照してください。

## 配布物の検証

配布物(`YourSinger-windows-x64.zip`)は、GitHub Releaseの1ファイルの上限(2GiB)のため、`YourSinger-windows-x64.zip.001`、`.002` のように分割して配布します。ダウンロード後に、次の手順で結合して真正性を確認できます。現在は開発段階のため、公開リリースはまだありません。

1. すべての分割ファイルと `SHA256SUMS` を同じフォルダーに置き、PowerShellで、そのフォルダーを開いて番号順に結合します。

   ```powershell
   $zip = Join-Path $PWD.Path "YourSinger-windows-x64.zip"
   $out = [IO.File]::Create($zip)
   Get-ChildItem .\YourSinger-windows-x64.zip.0* | Sort-Object Name | ForEach-Object {
     $in = [IO.File]::OpenRead($_.FullName); $in.CopyTo($out); $in.Dispose()
   }
   $out.Dispose()
   ```

2. `SHA256SUMS` で、結合したZIPと各分割ファイルのSHA-256を照合します。

   ```powershell
   Get-Content .\SHA256SUMS | ForEach-Object {
     $hash, $name = $_ -split ' \*'
     [pscustomobject]@{ File = $name; Match = ((Get-FileHash $name -Algorithm SHA256).Hash.ToLower() -eq $hash) }
   }
   ```

   `SHA256SUMS` には `<ハッシュ> *<ファイル名>` の形式で、ZIP全体と各分割ファイルの行が書かれています。すべての行が `Match = True` になることを確認してください。`False` の場合は、ダウンロードし直してください。

3. [GitHub CLI](https://cli.github.com/) で、このリポジトリのワークフローが生成したことを検証します。

   ```powershell
   gh auth login   # 初回のみ。GitHubにログインしていない場合に必要です
   gh attestation verify .\YourSinger-windows-x64.zip --repo tomiya7688/your_singer --signer-workflow tomiya7688/your_singer/.github/workflows/package-worker.yml
   gh attestation verify .\SHA256SUMS --repo tomiya7688/your_singer --signer-workflow tomiya7688/your_singer/.github/workflows/package-worker.yml
   ```

   公開リリースの配布物は、さらに生成元のタグまで固定して検証できます(`v1.0.0` の部分は取得した版に置き換えます)。

   ```powershell
   gh attestation verify .\YourSinger-windows-x64.zip --repo tomiya7688/your_singer --signer-workflow tomiya7688/your_singer/.github/workflows/package-worker.yml --source-ref refs/tags/v1.0.0
   ```

   検証に失敗した配布物は実行しないでください。

4. 公開リリースでは、`YourSinger.exe` などの自社製バイナリにSignPath Foundationの有効なAuthenticode署名とtimestampが付きます。署名の有無と署名者は、ファイルのプロパティの「デジタル署名」タブで確認でき、PowerShellでは次のように確認できます。署名者に `SignPath Foundation` が含まれ、`Status` が `Valid` であることを確認してください(公開リリースはまだありません)。

   ```powershell
   Get-AuthenticodeSignature .\YourSinger.exe | Format-List Status, SignerCertificate
   ```

   SignPath Foundationの承認が下りるまでの間、プレリリースの配布物は自己署名(`CN=Tomiya7688`)です。この場合、Windowsは発行元を「不明」と表示し、`Status` は `Valid` になりません。代わりに、署名者が `CN=Tomiya7688` で、証明書のthumbprintがReleaseの説明に書かれた値と一致することを確認してください。

   ```powershell
   (Get-AuthenticodeSignature .\YourSinger.exe).SignerCertificate | Format-List Subject, Thumbprint
   ```

## コード署名ポリシー

無料のコード署名は[SignPath.io](https://signpath.io)が提供し、証明書は[SignPath Foundation](https://signpath.org)が発行します(申請の承認後に有効になります。現在は未承認です)。署名するのは、このリポジトリのGitHub Actionsが公開タグから構築した、自社製のバイナリだけです。

- 役割: コミッター・レビュアー・承認者は、リポジトリオーナーの [tomiya7688](https://github.com/tomiya7688) です。
- 署名の依頼は、`main` に含まれるコミットのタグ `v*` から、GitHub-hostedのrunnerで構築した成果物に対してだけ行います。
- 署名の過程でSignPathへ送るのは、ソースから構築した自社製のexe/dllだけです。利用者のデータは扱いません。

## ライセンス

Your Singer 本体は **Apache License 2.0** で提供します。

**Your Singer を使ってあなたが生成したモデルは、あなたのものです。**
Your Singer プロジェクトは、生成した歌唱モデル・トークモデル・学習済み重み等について、Your Singer 本体のライセンスを理由として権利を主張しません。

ただし、入力データ、ベースモデル、pretrained model、第三者ライブラリ等には、それぞれ別の権利・ライセンス条件が適用される場合があります。

詳細は [ライセンス方針](docs/license-policy.md) を参照してください。

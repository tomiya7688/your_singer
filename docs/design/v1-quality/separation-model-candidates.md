# 第2音声分離モデルの候補と配布条件

## 要約

- 目的: 第2の歌声分離モデルを採用する前に、Demucs htdemucsと方式が異なる候補の権利・配布・実行条件を固定します(Issue #130)。
- 状態: 候補の調査は行いました。採用可能と言える候補はまだありません。重みの再配布・商用条件、revision、SHA-256、GPU要件の多くが未確認です。
- 最終確認日: 2026-12-10
- 関連: [v1精度向上の設計入口](README.md)、[現行分離のBaseline](baseline-evaluation.md)、[候補音声の生成と用途別選択](candidate-audio-routing.md)

## 結論

| 候補                        | 方式                       | 結論                                 | 理由                                                                   |
| --------------------------- | -------------------------- | ------------------------------------ | ---------------------------------------------------------------------- |
| MDX-Net(UVR-MDX-NET-Voc_FT) | TFC-TDF U-Net              | 採否未決(候補)。配布条件の確認が必要 | コードのライセンス(MIT)は確認対象。重みの再配布・商用条件が未確認      |
| BS-RoFormer(Viperx 1297)    | 周波数帯と時間軸の注意機構 | 候補止まり                           | 重みのライセンス・再配布・商用条件、revision、SHA-256、GPU要件が未確認 |

どちらも、重みのライセンスを確認するまで同梱しません。コードのMITは重みに適用されるとは限りません。

## 候補の詳細

### MDX-Net(UVR-MDX-NET-Voc_FT)

- 方式: Demucsのハイブリッドtransformerと異なり、TFC-TDF U-Net方式です。
- コード: 推論実装は[Ultimate Vocal Remover GUI](https://github.com/Anjok07/ultimatevocalremovergui)にあり、MITと表明されています。
- 重み: 配布元の[ONNX重みのミラー](https://huggingface.co/aaatmy/uvr-mdx-net-onnx)にあります。UVR開発者の学習分はUVRのMIT表明に基づき、クレジットが必要とされています。**再配布・商用利用の明示条件は未確認です。**
- 検証値: 調査報告では、ミラーにSHA-256の一覧があるとされています。原典では未照合で、本リポジトリでも照合していません。
- 実行: ONNXで推論でき、44.1 kHzステレオなどの前後処理が必要です。
- GPU: NVIDIA GTX 1060 6GBが最低、8GB推奨とされています(UVRの案内による。未検証)。
- オフライン配布: モデルと依存物を同梱すれば初回の取得は不要です。

### BS-RoFormer(Viperx 1297)

- 方式: 周波数帯と時間軸の注意機構を使います。
- コード: [lucidrains/BS-RoFormer](https://github.com/lucidrains/BS-RoFormer)はMITです。
- 重み: [配布元の例](https://huggingface.co/1Mohammad/model_bs_roformer/tree/main)にありますが、**重みのライセンス・再配布・商用条件は未確認です。**
- 検証値・revision: 公開のSHA-256と固定revisionは未確認です。
- 実行: Python/PyTorchで推論します。Windowsでの実行可否は実装によります。必要なGPU/VRAMは未確認です。

## 調査の方法と限界

- 上の内容は、読み取り専用の調査担当(Codex CLI、medium)が公開情報から集めた結果です。本文の根拠URLは調査担当が示したもので、この作業では原典を開いて照合していません。
- 原典の照合には、配布元サイトへの取得が必要です。取得は大きさと取得元を示して許可を得てから行います。
- Demucs以外の方式で、正解付きの歌声+BGMでBaselineと比べた品質・声質保持・速度・VRAMは、まだ測っていません(Issue #130の手順3)。

## 追加調査（2026-12-10）

Hugging Faceの公開情報を読み、重みの配布条件を再確認しました。結論は変わらず、**採用できる候補はまだありません**。

- **MDX-Net（UVR-MDX-NET-Voc_FT）**: 配布元のミラー（`aaatmy/uvr-mdx-net-onnx`）のNOTICEは、UVRのREADMEにある「MIT」の表明を根拠にしています。ただし、重みに別のライセンス文は無いと明記しています。Kim_Vocal_2は、作者がissueで与えた許可であり、正式なライセンスではないと明記しています。
- **BS-RoFormer（Viperx 1297）**: 配布元のミラーに license の記載がありません。
- **Mel-Band RoFormer（ZFTurbo vocals_v1）**: MLX変換版（`mlx-community/mel-roformer-zfturbo-vocals-v1-mlx`）はMITですが、そのMITの著作権者は変換・梱包の作者です。元の重みの条件は確認できません。元のリリース（GitHub）へは取得できませんでした。
- **ライセンスタグ付きのミラー（diarizeapp、Pragmaticl、Livum など）**: タグは利用者のアップロードによるもので、元の作者の条件を示すものではありません。

よって、ライセンスの表記だけでは採用の条件（1）を満たしません。ダウンロード用スクリプトにしても、採用の条件（1）を満たさない限り採用はできません。

## 取得の方法（2026-12-10）

利用者の方針に従い、配布条件が明示されていない重みも同梱せず、初回に取得して使います。

- 取得の処理は `worker/your_singer_ml/separation_weights.py` にあります。取得元のrevisionとSHA-256を固定し、一致したものだけを使います。不一致のファイルは削除します。
- 前処理（`preprocess_audio`）の開始時に、重みが無い・一致しない場合だけ取得します。取得に失敗しても例外にせず、`separation_weights` に状態を残して既存の分離経路を続けます。
- 取得先は `worker/models/separation/`（git無視）。`YOURSINGER_SEPARATION_WEIGHTS` で変更できます。
- 分離の推論（MDX-Net）は、まだ前処理に組み込んでいません。取得だけが先に入っています。

## 採用の条件

候補を採用するかの判断は、[精度改善の採用ゲート](quality-gates.md)の「候補を採用する条件」に従います。このうち分離モデルに特に関係する点は次のとおりです。

1. 重みの再配布・商用利用の条件が明示され、不明な場合は採用しない。コードのライセンスで代用しない。
2. VRAM(軽量・標準・高品質の各プロファイル)・時間・CPU fallbackが、製品の実行上限に収まること。上限を超える場合も、制約をUIに明示できれば採用できる([採用ゲート](quality-gates.md)の4)。
3. Windowsのオフライン配布で、初回の自動ダウンロードを要求しない。
4. 正解付き素材でBaselineと比べ、採否の根拠を[検証記録](../../verification/README.md)に残す。採否の基準は[採用ゲート](quality-gates.md)の「候補を採用する条件」に従う。ゲートを通過するまでモデルを配布物へ入れない(D-21)。
5. 資源hash(`weights_sha256`)は、採用を判断する前に対象の重みで確認する(D-21)。

採用すると判断した後に、実装で同梱するモデルについて`model_revision`、`resource_lock`、`license`を決めて記録します。

## 未確認事項

- MDX-Netの重みの再配布・商用条件。原典での公開有無と、SHA-256の値の照合。
- BS-RoFormerの重みのライセンス、revision、SHA-256、GPU要件。
- 両候補の実素材での分離品質、声質保持、速度、VRAM。
- 候補の追加(他の方式)の調査。

## 次の作業

1. 配布元ページを閲覧し、ライセンスと検証値の記載を確認する。閲覧は許可を要さない。重みファイルのダウンロードは、取得元と大きさを示して許可を得てから行う。
2. 採用候補が残れば、Baselineと同じ正解付き素材で比べる(#130の手順3)。
3. 採用条件を満たす候補が出た後で、`model_revision` などを決めて記録し、実装に進める。

## 推論の組み込み（2026-12-10）

**要約**: MDX-Net（Kim_Vocal_2・Voc_FT）の推論を前処理に組み込みました。既定の分離器は従来どおり Demucs です。環境変数 `YOURSINGER_VOCAL_SEPARATOR` を `mdx-kim` または `mdx-voc` にすると MDX-Net を使います。

- 実装: `worker/your_singer_ml/mdx_separation.py`。ONNX は CPU で読み込み、30秒の区間に分けて推論し、前後2秒を線形に重ねて連結します。音声の読込は ffmpeg、書出しは標準の `wave`（PCM16・ステレオ・44.1kHz）で、新しい音声ライブラリは増やしていません。
- 依存: `onnxruntime==1.29.0` を worker の `pyproject.toml` に固定しました。
- 選択と退避: 重みが無い場合は理由（`separation_fallback`）を結果に残して Demucs へ戻します。未知の名前は `ValueError` にします。推論の失敗は握りつぶしません。
- 出力の記録: 前処理の履歴の版は `mdx-net-v1:<名前>`、`separation_model` に `model_id`・`model_revision`・`sha256` を入れます。

**確認した結果**（同じ混合音を前処理の入口 `_separate_vocals` で通した結果）:

| 素材                          | 組み込み経路（Kim_Vocal_2） | 評価スクリプト（Kim_Vocal_2） |
| ----------------------------- | --------------------------- | ----------------------------- |
| 配信風（Velvet Curtain）      | 23.16 dB                    | 23.16 dB                      |
| 配信風（Whisper To A Scream） | 17.39 dB                    | 17.39 dB                      |

MUSDB18 の全曲（前回の評価）: Voc_FT は 6.78 dB・8.74 dB、Kim_Vocal_2 は 7.00 dB・8.76 dB。混合のままは −5.16 dB・−8.04 dB です。

**Demucs との比較は未実施**: Demucs の学習済み重みの取得先（dl.fbaipublicfiles.com）が、この環境の proxy で拒否されました。そのため、既定を MDX に切り替える判断材料がまだありません。既定は Demucs のままです。

**未確認**:

- 実 GPU での動作。
- 実際の配信者の音源での評価。
- 2 モデルの組み合わせ（アンサンブル）。

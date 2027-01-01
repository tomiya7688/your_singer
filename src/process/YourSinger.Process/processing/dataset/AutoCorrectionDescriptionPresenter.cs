namespace YourSinger.Process.Processing.Dataset;

// {
//   責務: [AutoCorrectionDescriptionPresenter: 自動補完・補正のON/OFFを、効果を断定しない日本語の説明文にする]
//   処理: [1: ONとOFFで別の文を返す 2: 記録と推定の違いが分かる文にする]
//   補足: [
//     文言は Python の補完エンジン（your_singer_ml/completion_engine.py の DESCRIPTION_ON /
//     DESCRIPTION_OFF）と同じ内容にそろえる。変えるときは両方を同じ差分で更新する。
//     「ONは本人らしさが下がる」「OFFは必ず本人に近い」のような断定は書かない。
//   ]
// }
public static class AutoCorrectionDescriptionPresenter
{
    // ONの説明。補正・推定した学習データを使うことと、録音の値と異なり得ることを書く。
    public const string OnDescription =
        "自動補完・補正をONにすると、欠損や不自然な観測値を補正・推定した学習データを使います。" +
        "補正や推定は録音そのものではないため、結果が録音の値と異なる場合があります。";

    // OFFの説明。観測データを優先することと、素材によっては偏りを受けやすくなることを書く。
    public const string OffDescription =
        "自動補完・補正をOFFにすると、観測データを優先して使い、補正や推定を含めません。" +
        "データ量や音域によっては、学習結果が観測の偏りを受けやすくなる場合があります。";

    // ON/OFFのどちらでも、もとの録音を書き換えないことを添える（v1-12 の説明文の要件）。
    public const string SourceKeptNote = "もとの録音ファイルは書き換えません。";

    // {
    //   責務: [Describe: ON/OFFの指定に合う説明文を、録音を書き換えない注記つきで返す]
    //   引数: [enabled: 自動補完・補正の有効指定]
    //   戻り値: [description: 画面に出す説明文]
    // }
    public static string Describe(bool enabled) =>
        (enabled ? OnDescription : OffDescription) + SourceKeptNote;
}

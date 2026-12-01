using System.Text.Json;

namespace YourSinger.Process.Processing.Talk;

// {
//   責務: [StyleBertVits2StyleCatalog: 書き出したStyle-Bert-VITS2モデルの config.json から、感情別スタイルの名前を読み取り、合成の感情指定につなぐ]
//   処理: [1: data.style2id のキーを読む 2: 標準の平常スタイル「Neutral」を感情から除く 3: 感情+強さの指定を EmotionStyleSelector で選択に変える]
//   補足: [感情名の置き換えはしない。config.json が読めない・形が違うときは理由を示して失敗にし、感情なしへ黙って戻さない。実モデルでの合成は未確認]
// }
public static class StyleBertVits2StyleCatalog
{
    // 標準の平常スタイル名。感情ラベルではないため、利用可能な感情には含めない。
    public const string NeutralStyleName = "Neutral";

    // {
    //   責務: [ReadEmotionStyles: config.json の style2id から、感情別スタイルの名前を返す]
    //   引数: [configPath: 書き出したモデルの config.json の絶対パス]
    //   戻り値: [Neutral を除いたスタイル名の一覧(キーの並び順)]
    //   エラー: [ファイルが無い・JSONが不正・data.style2id が無いか形が違うとき InvalidOperationException]
    // }
    public static IReadOnlyList<string> ReadEmotionStyles(string configPath)
    {
        if (string.IsNullOrWhiteSpace(configPath) || !File.Exists(configPath))
            throw new InvalidOperationException($"config.jsonがありません: {configPath}");
        try
        {
            using var document = JsonDocument.Parse(File.ReadAllText(configPath));
            if (!document.RootElement.TryGetProperty("data", out var data) ||
                data.ValueKind != JsonValueKind.Object ||
                !data.TryGetProperty("style2id", out var style2id) ||
                style2id.ValueKind != JsonValueKind.Object)
                throw new InvalidOperationException("config.jsonに data.style2id がありません。");
            return style2id
                .EnumerateObject()
                .Select(p => p.Name)
                .Where(name => !string.Equals(name, NeutralStyleName, StringComparison.Ordinal))
                .ToList();
        }
        catch (JsonException ex)
        {
            throw new InvalidOperationException($"config.jsonを解析できません: {ex.Message}", ex);
        }
    }

    // {
    //   責務: [Select: モデルが持つ感情別スタイルに対して、感情+強さの指定から使うスタイルと重みを決める]
    //   引数: [configPath: 書き出したモデルの config.json, request: 感情+強さの指定(null可)]
    //   戻り値: [選択結果。指定なし・強さ0は Applied=false]
    //   エラー: [ReadEmotionStyles と EmotionStyleSelector.Select に同じ]
    // }
    public static EmotionStyleSelection Select(string configPath, EmotionRequest? request)
    {
        // 指定なし・強さ0・強さ未指定のときは config を読まず、従来と同じ結果にする。
        if (request is null || string.IsNullOrWhiteSpace(request.Emotion) || request.Strength is null or 0)
            return EmotionStyleSelector.NotApplied;
        return EmotionStyleSelector.Select(ReadEmotionStyles(configPath), request);
    }
}

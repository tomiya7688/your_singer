using System.Text.Json;
using YourSinger.Process.Processing.Ml.Bridge;

namespace YourSinger.Process.Processing.Singing;

// {
//   責務: [ModelCatalogItem: ML workerのモデルカタログ1件を表示用に保持する]
//   フィールド: [Id: 識別子, Role: 役割, DisplayName: 表示名, Source: 配布元, LicenseLabel: 表示用ライセンス, LicenseStatus: 明示の有無, CommercialUse: 商用可否, Notes: 補足]
//   補足: [正本はPythonのmodel_catalog.py。C#側に内容を持たない]
// }
public sealed record ModelCatalogItem(
    string Id, string Role, string DisplayName, string Source,
    string LicenseLabel, string LicenseStatus, string CommercialUse, string Notes);

// {
//   責務: [ModelCatalogService: ML workerのlist_modelsでモデルカタログを取得する]
//   フィールド: [workerClient: 問い合わせ先のML worker]
// }
public sealed class ModelCatalogService(MlWorkerClient workerClient)
{
    // {
    //   責務: [ListAsync: モデルカタログの全件を取得する]
    //   戻り値: [カタログの項目リスト]
    //   エラー: [worker失敗・応答形式の不正は例外として伝わる]
    // }
    public async Task<IReadOnlyList<ModelCatalogItem>> ListAsync(CancellationToken cancellationToken = default) =>
        Parse(await workerClient.SendAsync("list_models", new { }, cancellationToken));

    // {
    //   責務: [Parse: list_modelsの応答(result)をモデル項目のリストにする]
    //   引数: [result: models配列を持つJSON]
    //   戻り値: [項目リスト]
    //   エラー: [models配列が無い場合は InvalidDataException]
    // }
    public static IReadOnlyList<ModelCatalogItem> Parse(JsonElement result)
    {
        if (result.ValueKind != JsonValueKind.Object || !result.TryGetProperty("models", out var models) ||
            models.ValueKind != JsonValueKind.Array)
            throw new InvalidDataException("モデル一覧の応答形式が不正です。");
        var options = new JsonSerializerOptions { PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower };
        return models.EnumerateArray()
            .Select(x => x.Deserialize<ModelCatalogItem>(options) ?? throw new InvalidDataException("モデル一覧の項目が不正です。"))
            .ToList();
    }
}

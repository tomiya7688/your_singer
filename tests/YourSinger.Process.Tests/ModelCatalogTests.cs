using System.Text.Json;
using YourSinger.Process.Processing.Singing;

namespace YourSinger.Process.Tests;

// ModelCatalogService.Parse が worker の応答からモデル項目を作ることを確認する。
public sealed class ModelCatalogTests
{
    [Fact]
    public void Parse_BuildsItemsFromWorkerResponse()
    {
        using var doc = JsonDocument.Parse("""
            {"models":[{"id":"a","role":"vocoder","display_name":"名前A","source":"src",
            "license_label":"MIT","license_status":"licensed","commercial_use":"allowed","notes":"n"}]}
            """);
        var item = Assert.Single(ModelCatalogService.Parse(doc.RootElement));
        Assert.Equal("a", item.Id);
        Assert.Equal("名前A", item.DisplayName);
        Assert.Equal("MIT", item.LicenseLabel);
    }
}

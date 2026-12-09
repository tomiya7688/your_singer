using YourSinger.Process.Processing.Talk;

namespace YourSinger.Process.Tests;

// 書き出したモデルの感情別スタイルの読み取りと選択を確認する。実モデルでの合成は別(未確認)。
public sealed class StyleBertVits2StyleCatalogTests : IDisposable
{
    private readonly string _dir = Directory.CreateTempSubdirectory("ys-sbv2-style-").FullName;

    public void Dispose() => Directory.Delete(_dir, true);

    private string WriteConfig(string json)
    {
        var path = Path.Combine(_dir, "config.json");
        File.WriteAllText(path, json);
        return path;
    }

    private const string ConfigWithEmotions =
        """{"data":{"style2id":{"Neutral":0,"嬉しい":1,"怒り":2}}}""";

    [Fact]
    public void ReadEmotionStyles_ExcludesNeutral()
    {
        var styles = StyleBertVits2StyleCatalog.ReadEmotionStyles(WriteConfig(ConfigWithEmotions));
        Assert.Equal(["嬉しい", "怒り"], styles);
    }

    [Fact]
    public void Select_PicksStyleAndWeight()
    {
        var selection = StyleBertVits2StyleCatalog.Select(WriteConfig(ConfigWithEmotions), new("怒り", 0.6));
        Assert.Equal(new EmotionStyleSelection(true, "怒り", 0.6), selection);
    }

    [Fact]
    public void Select_UnknownEmotion_Throws()
    {
        var path = WriteConfig(ConfigWithEmotions);
        Assert.Throws<InvalidOperationException>(() => StyleBertVits2StyleCatalog.Select(path, new("悲しい", 0.5)));
    }

    [Fact]
    public void Select_NoRequestOrZeroStrength_DoesNotReadConfig()
    {
        var missing = Path.Combine(_dir, "none.json");
        Assert.False(StyleBertVits2StyleCatalog.Select(missing, null).Applied);
        Assert.False(StyleBertVits2StyleCatalog.Select(missing, new("嬉しい", 0)).Applied);
        Assert.False(StyleBertVits2StyleCatalog.Select(missing, new(null, 0.8)).Applied);
    }

    [Theory]
    [InlineData("{not json")]
    [InlineData("""{"data":{}}""")]
    public void ReadEmotionStyles_BadConfig_Throws(string json)
    {
        var path = WriteConfig(json);
        Assert.Throws<InvalidOperationException>(() => StyleBertVits2StyleCatalog.ReadEmotionStyles(path));
    }

    [Fact]
    public void ReadEmotionStyles_MissingFile_Throws() =>
        Assert.Throws<InvalidOperationException>(() =>
            StyleBertVits2StyleCatalog.ReadEmotionStyles(Path.Combine(_dir, "none.json")));
}

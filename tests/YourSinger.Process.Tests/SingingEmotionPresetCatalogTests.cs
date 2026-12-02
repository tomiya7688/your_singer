using YourSinger.Process.Processing.Singing;

namespace YourSinger.Process.Tests;

// モデルが宣言する感情名の読み取りと、判定への接続を確認する。実モデルでの生成は別(未確認)。
public sealed class SingingEmotionPresetCatalogTests : IDisposable
{
    private readonly string _root = Directory.CreateTempSubdirectory("ys-sing-preset-").FullName;

    public void Dispose() => Directory.Delete(_root, true);

    private void Write(string json) =>
        File.WriteAllText(Path.Combine(_root, SingingEmotionPresetCatalog.FileName), json);

    private void AddVariance()
    {
        var dir = Directory.CreateDirectory(Path.Combine(_root, "dsvariance")).FullName;
        File.WriteAllText(Path.Combine(dir, "variance.onnx"), "x");
    }

    private static SingingEmotionSpec CurveSpec(string emotion) =>
        new(null, [new(emotion, [new(0, 1)])]);

    [Fact]
    public void NoFile_MeansNoPresets() => Assert.Empty(SingingEmotionPresetCatalog.Read(_root));

    [Fact]
    public void Read_ReturnsDeclaredNamesInOrder()
    {
        Write("""{"emotions":["嬉しい","怒り"]}""");
        Assert.Equal(["嬉しい", "怒り"], SingingEmotionPresetCatalog.Read(_root));
    }

    [Theory]
    [InlineData("{not json")]
    [InlineData("""{"emotions":"嬉しい"}""")]
    [InlineData("""{"other":[]}""")]
    [InlineData("""{"emotions":[""]}""")]
    [InlineData("""{"emotions":[1]}""")]
    [InlineData("""{"emotions":["嬉しい","嬉しい"]}""")]
    public void Read_BadFile_Throws(string json)
    {
        Write(json);
        Assert.Throws<InvalidOperationException>(() => SingingEmotionPresetCatalog.Read(_root));
    }

    [Fact]
    public void Decide_UsesDeclaredNames()
    {
        AddVariance();
        Write("""{"emotions":["嬉しい"]}""");
        Assert.True(SingingEmotionPresetCatalog.Decide(_root, CurveSpec("嬉しい")).Applied);
        Assert.False(SingingEmotionPresetCatalog.Decide(_root, CurveSpec("怒り")).Applied);
    }

    [Fact]
    public void Decide_WithoutDeclaration_RejectsCurves_ButBarStillWorks()
    {
        AddVariance();
        Assert.False(SingingEmotionPresetCatalog.Decide(_root, CurveSpec("嬉しい")).Applied);
        Assert.True(SingingEmotionPresetCatalog.Decide(_root, new SingingEmotionSpec(0.4)).Applied);
    }

    [Fact]
    public void Decide_BarOnly_DoesNotReadTheDeclaration()
    {
        AddVariance();
        Write("{broken");
        Assert.True(SingingEmotionPresetCatalog.Decide(_root, new SingingEmotionSpec(0.4)).Applied);
    }
}

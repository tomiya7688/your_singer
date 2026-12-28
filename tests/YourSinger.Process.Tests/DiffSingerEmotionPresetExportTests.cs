using YourSinger.Data.Models;
using YourSinger.Process.Processing.Singing;

namespace YourSinger.Process.Tests;

// DiffSinger書き出しが、感情カーブに対応する感情名を emotion_presets.json として宣言することを確認する。曲線の中身・実モデルは別(未確認)。
public sealed class DiffSingerEmotionPresetExportTests
{
    private static CancellationToken Token => TestProject.Token;

    private static string Fixture(string root, string relativePath, string contents)
    {
        var path = Path.Combine(root, relativePath);
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.WriteAllText(path, contents);
        return path;
    }

    private static DiffSingerExportRequest Request(
        TestProject project, bool withVariance, IReadOnlyList<string>? presets)
    {
        var root = Path.Combine(project.Workspace.RootPath, "trainer-output");
        string? variance = null;
        if (withVariance)
        {
            variance = Path.Combine(root, "variance");
            Fixture(variance, "dsconfig.yaml", "linguistic: linguistic.onnx\nvariance: variance.onnx\n");
            Fixture(variance, "phonemes.txt", "a\n");
            Fixture(variance, "linguistic.onnx", "fixture");
            Fixture(variance, "variance.onnx", "fixture");
            Fixture(variance, "dsdict.yaml", "a: [a]\n");
        }

        var vocoder = Path.Combine(root, "vocoder");
        Fixture(vocoder, "vocoder.yaml", "model: vocoder.onnx\n");
        Fixture(vocoder, "vocoder.onnx", "fixture");
        return new DiffSingerExportRequest
        {
            SingerName = "テスト歌手",
            SpeakerId = "spk_a",
            AcousticModelPath = Fixture(root, "acoustic.onnx", "fixture"),
            DurationModelPath = Fixture(root, "dur.onnx", "fixture"),
            DurationLinguisticModelPath = Fixture(root, "linguistic.onnx", "fixture"),
            DurationDictionaryPath = Fixture(root, "dsdict.yaml", "a: [a]\n"),
            VarianceDirectory = variance,
            VocoderDirectory = vocoder,
            Phonemes = ["a"],
            EmotionPresets = presets
        };
    }

    [Fact]
    public async Task Declared_PresetsAreWritten_AndReadBackAndUsableByTheGate()
    {
        using var project = new TestProject();
        var result = await new DiffSingerExporter().ExportAsync(
            project.Workspace, Request(project, true, ["嬉しい", "怒り"]), Token);

        Assert.Equal(["嬉しい", "怒り"], SingingEmotionPresetCatalog.Read(result.OutputDirectory));
        var spec = new SingingEmotionSpec(null, [new("怒り", [new(0, 0.5)])]);
        Assert.True(SingingEmotionPresetCatalog.Decide(result.OutputDirectory, spec).Applied);
    }

    [Fact]
    public async Task NoPresets_WritesNoFile_SoCurvesAreNotAvailable()
    {
        using var project = new TestProject();
        var result = await new DiffSingerExporter().ExportAsync(project.Workspace, Request(project, true, null), Token);

        Assert.False(File.Exists(Path.Combine(result.OutputDirectory, SingingEmotionPresetCatalog.FileName)));
        Assert.Empty(SingingEmotionPresetCatalog.Read(result.OutputDirectory));
    }

    [Fact]
    public async Task PresetsWithoutVariance_AreRejected()
    {
        using var project = new TestProject();
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            new DiffSingerExporter().ExportAsync(project.Workspace, Request(project, false, ["嬉しい"]), Token));
    }

    [Theory]
    [InlineData("")]
    [InlineData(" ")]
    public async Task BlankPresetName_IsRejected(string name)
    {
        using var project = new TestProject();
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            new DiffSingerExporter().ExportAsync(project.Workspace, Request(project, true, [name]), Token));
    }

    [Fact]
    public async Task DuplicatePresetName_IsRejected()
    {
        using var project = new TestProject();
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            new DiffSingerExporter().ExportAsync(project.Workspace, Request(project, true, ["嬉しい", "嬉しい"]), Token));
    }
}

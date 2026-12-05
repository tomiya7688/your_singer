using YourSinger.Data.Models;
using YourSinger.Process.Processing.Singing;

namespace YourSinger.Process.Tests;

public sealed class DiffSingerExportTests
{
    private static CancellationToken Token => TestProject.Token;

    [Fact]
    public async Task ExportProducesOpenUtauVoicebankStructureAcceptedByValidator()
    {
        using var project = new TestProject();
        var trainerOutput = Path.Combine(project.Workspace.RootPath, "trainer-output");
        var acoustic = WriteFixture(trainerOutput, "acoustic.onnx", "synthetic model fixture");
        var duration = WriteFixture(trainerOutput, "dur.onnx", "synthetic model fixture");
        var linguistic = WriteFixture(trainerOutput, "linguistic.onnx", "synthetic model fixture");
        var dictionary = WriteFixture(trainerOutput, "dsdict.yaml", "a: [a]\n");
        var vocoder = Path.Combine(trainerOutput, "vocoder");
        WriteFixture(vocoder, "vocoder.yaml", "model: vocoder.onnx\n");
        WriteFixture(vocoder, "vocoder.onnx", "synthetic model fixture");

        var result = await new DiffSingerExporter().ExportAsync(project.Workspace, new DiffSingerExportRequest
        {
            SingerName = "テスト歌手",
            SpeakerId = "spk_a",
            AcousticModelPath = acoustic,
            DurationModelPath = duration,
            DurationLinguisticModelPath = linguistic,
            DurationDictionaryPath = dictionary,
            VocoderDirectory = vocoder,
            Phonemes = ["a", "k"]
        }, Token);

        Assert.Equal(DiffSingerExporter.TargetOpenUtauVersion, result.OpenUtauVersion);
        Assert.Empty(new DiffSingerExportValidator().Validate(result.OutputDirectory));
        Assert.All(new[]
        {
            "character.yaml",
            "dsconfig.yaml",
            "phonemes.txt",
            "acoustic.onnx",
            Path.Combine("dsdur", "dsconfig.yaml"),
            Path.Combine("dsdur", "phonemes.txt"),
            Path.Combine("dsdur", "dsdict.yaml"),
            Path.Combine("dsdur", "linguistic.onnx"),
            Path.Combine("dsdur", "dur.onnx"),
            Path.Combine("dsvocoder", "vocoder.yaml"),
            Path.Combine("dsvocoder", "vocoder.onnx")
        }, relative => Assert.True(File.Exists(Path.Combine(result.OutputDirectory, relative)), relative));
    }

    // {
    //   責務: [DeletingRequiredSubModelIsReported: 実エクスポート結果から必要サブモデルを欠くと検証器が報告することを確認する]
    //   引数: [relative: 削除する出力内の相対パス, expectedFragment: 報告文に含まれるべき語]
    //   処理: [1: 正常に書き出した声庫を作る 2: 指定ファイルを削除する 3: 検証器がそのファイルを必須不足として報告することを確認する]
    //   補足: [欠損のままの声庫を完成として扱わないための回帰テスト]
    // }
    [Theory]
    [InlineData("acoustic.onnx", "acoustic.onnx")]
    [InlineData("dsdur/dur.onnx", "dur.onnx")]
    [InlineData("dsdur/linguistic.onnx", "linguistic.onnx")]
    [InlineData("dsvocoder/vocoder.yaml", "vocoder.yaml")]
    public async Task MissingRequiredSubModelIsReportedByValidator(string relative, string expectedFragment)
    {
        using var project = new TestProject();
        var outputDirectory = await ExportVoicebankAsync(project);
        File.Delete(Path.Combine(outputDirectory, relative));

        var errors = new DiffSingerExportValidator().Validate(outputDirectory);

        Assert.Contains(errors, error => error.Contains(expectedFragment, StringComparison.Ordinal));
    }

    // {
    //   責務: [EmptyPhonemeListIsReported: 音素一覧が空の声庫を検証器が不合格にすることを確認する]
    //   処理: [1: 正常な声庫を作る 2: phonemes.txt を空白だけにする 3: 空の音素一覧として報告されることを確認する]
    // }
    [Fact]
    public async Task EmptyPhonemeListIsReportedByValidator()
    {
        using var project = new TestProject();
        var outputDirectory = await ExportVoicebankAsync(project);
        File.WriteAllText(Path.Combine(outputDirectory, "phonemes.txt"), "  \n\n");

        var errors = new DiffSingerExportValidator().Validate(outputDirectory);

        Assert.Contains(errors, error => error.Contains("phonemes.txtが空です", StringComparison.Ordinal));
    }

    // {
    //   責務: [ExportVoicebankAsync: 検証用の正常な声庫を書き出し、出力フォルダを返す]
    //   引数: [project: テスト用プロジェクト]
    //   戻り値: [書き出した声庫の出力フォルダ]
    //   副作用: [テスト用ワークスペースの下へ合成モデルのフィクスチャを書く]
    // }
    private static async Task<string> ExportVoicebankAsync(TestProject project)
    {
        var trainerOutput = Path.Combine(project.Workspace.RootPath, "trainer-output");
        var acoustic = WriteFixture(trainerOutput, "acoustic.onnx", "synthetic model fixture");
        var duration = WriteFixture(trainerOutput, "dur.onnx", "synthetic model fixture");
        var linguistic = WriteFixture(trainerOutput, "linguistic.onnx", "synthetic model fixture");
        var dictionary = WriteFixture(trainerOutput, "dsdict.yaml", "a: [a]\n");
        var vocoder = Path.Combine(trainerOutput, "vocoder");
        WriteFixture(vocoder, "vocoder.yaml", "model: vocoder.onnx\n");
        WriteFixture(vocoder, "vocoder.onnx", "synthetic model fixture");

        var result = await new DiffSingerExporter().ExportAsync(project.Workspace, new DiffSingerExportRequest
        {
            SingerName = "テスト歌手",
            SpeakerId = "spk_a",
            AcousticModelPath = acoustic,
            DurationModelPath = duration,
            DurationLinguisticModelPath = linguistic,
            DurationDictionaryPath = dictionary,
            VocoderDirectory = vocoder,
            Phonemes = ["a", "k"]
        }, Token);
        return result.OutputDirectory;
    }

    private static string WriteFixture(string root, string relativePath, string contents)
    {
        var path = Path.Combine(root, relativePath);
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.WriteAllText(path, contents);
        return path;
    }
}

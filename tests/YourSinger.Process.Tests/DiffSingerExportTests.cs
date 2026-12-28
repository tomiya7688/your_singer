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
            "character.txt",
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
    //   責務: [CharacterTxtIsWrittenWithNameAndDeclaredUtf8Encoding: OpenUtauが声庫を検出するcharacter.txtと読込エンコーディング宣言を確認する]
    //   処理: [1: 正常な声庫を書き出す 2: character.txt が name= のUTF-8 1行であることを確認する 3: character.yaml が utf-8 を宣言することを確認する]
    //   補足: [character.txt が無いと OpenUtau 0.1.565 は声庫を検出しない]
    // }
    [Fact]
    public async Task CharacterTxtIsWrittenWithNameAndDeclaredUtf8Encoding()
    {
        using var project = new TestProject();
        var outputDirectory = await ExportVoicebankAsync(project);

        var characterTxt = File.ReadAllText(Path.Combine(outputDirectory, "character.txt"), new System.Text.UTF8Encoding(false));
        Assert.Equal("name=テスト歌手" + Environment.NewLine, characterTxt);

        var characterYaml = File.ReadAllText(Path.Combine(outputDirectory, "character.yaml"));
        Assert.Contains("text_file_encoding: utf-8", characterYaml);
        Assert.Contains("singer_type: diffsinger", characterYaml);
    }

    // {
    //   責務: [CharacterTxtNameIsKeptOnOneLine: 改行を含む歌手名が character.txt を壊さないことを確認する]
    //   処理: [1: 改行を含む歌手名で書き出す 2: character.txt が name=A B の1行になることを確認する]
    // }
    [Fact]
    public async Task CharacterTxtNameIsKeptOnOneLine()
    {
        using var project = new TestProject();
        var outputDirectory = await ExportVoicebankAsync(project, "A\r\nB");

        Assert.Equal(["name=A B"], File.ReadAllLines(Path.Combine(outputDirectory, "character.txt")));
    }

    // {
    //   責務: [MissingCharacterTxtIsReportedByValidator: character.txt が無い声庫を検証器が不合格にすることを確認する]
    //   処理: [1: 正常な声庫を作る 2: character.txt を削除する 3: 必須不足として報告されることを確認する]
    // }
    [Fact]
    public async Task MissingCharacterTxtIsReportedByValidator()
    {
        using var project = new TestProject();
        var outputDirectory = await ExportVoicebankAsync(project);
        File.Delete(Path.Combine(outputDirectory, "character.txt"));

        var errors = new DiffSingerExportValidator().Validate(outputDirectory);

        Assert.Contains("必須ファイルがありません: character.txt", errors);
    }

    // {
    //   責務: [CharacterTxtWithoutNameIsReportedByValidator: name= が空の character.txt を検証器が不合格にすることを確認する]
    //   処理: [1: 正常な声庫を作る 2: name= の無い character.txt に置き換える 3: 報告されることを確認する]
    // }
    [Fact]
    public async Task CharacterTxtWithoutNameIsReportedByValidator()
    {
        using var project = new TestProject();
        var outputDirectory = await ExportVoicebankAsync(project);
        File.WriteAllText(Path.Combine(outputDirectory, "character.txt"), "author=someone" + Environment.NewLine);

        var errors = new DiffSingerExportValidator().Validate(outputDirectory);

        Assert.Contains("character.txtに空でない 'name=' がありません。", errors);
    }

    // {
    //   責務: [CharacterYamlWithoutUtf8IsReportedByValidator: 文字コード宣言の無い character.yaml を検証器が不合格にすることを確認する]
    //   処理: [1: 正常な声庫を作る 2: text_file_encoding の無い character.yaml に置き換える 3: 報告されることを確認する]
    // }
    [Fact]
    public async Task CharacterYamlWithoutUtf8IsReportedByValidator()
    {
        using var project = new TestProject();
        var outputDirectory = await ExportVoicebankAsync(project);
        File.WriteAllText(
            Path.Combine(outputDirectory, "character.yaml"),
            "name: 'テスト歌手'" + Environment.NewLine + "singer_type: diffsinger" + Environment.NewLine);

        var errors = new DiffSingerExportValidator().Validate(outputDirectory);

        Assert.Contains("character.yamlに 'text_file_encoding: utf-8' がありません。", errors);
    }

    [Fact]
    public async Task MissingVocoderModelWeightIsReportedByValidator()
    {
        using var project = new TestProject();
        var outputDirectory = await ExportVoicebankAsync(project);
        File.Delete(Path.Combine(outputDirectory, "dsvocoder", "vocoder.onnx"));

        var report = new DiffSingerExportValidator().ValidateDetailed(outputDirectory);

        Assert.False(report.IsMinimalCompatible);
        Assert.Contains(report.Errors, e => e.Contains("Vocoderモデル", StringComparison.Ordinal));
    }

    [Fact]
    public async Task ConfigVersionMismatchIsReportedByValidator()
    {
        using var project = new TestProject();
        var outputDirectory = await ExportVoicebankAsync(project);
        File.WriteAllText(
            Path.Combine(outputDirectory, "character.yaml"),
            "name: 'テスト歌手'\nsinger_type: diffsinger\ntext_file_encoding: utf-8\nversion: legacy-v0\n");

        var errors = new DiffSingerExportValidator().Validate(outputDirectory);

        Assert.Contains(errors, e => e.Contains("versionが未対応です", StringComparison.Ordinal));
    }

    [Fact]
    public async Task MissingOptionalPitchAndVarianceMarksIncompleteCompatibility()
    {
        using var project = new TestProject();
        var outputDirectory = await ExportVoicebankAsync(project);

        var report = new DiffSingerExportValidator().ValidateDetailed(outputDirectory);

        Assert.True(report.IsMinimalCompatible);
        Assert.False(report.IsFullCompatible);
        Assert.Equal(["dspitch", "dsvariance"], report.MissingOptionalSubmodels);
        Assert.Equal("音響+duration", report.CompositionLabel);
        Assert.NotNull(report.VocoderSha256);
    }

    [Fact]
    public async Task MissingPitchOnnxInsidePitchDirectoryIsReported()
    {
        using var project = new TestProject();
        var outputDirectory = await ExportVoicebankAsync(project);
        var pitchDir = Path.Combine(outputDirectory, "dspitch");
        Directory.CreateDirectory(pitchDir);
        File.WriteAllText(Path.Combine(pitchDir, "dsconfig.yaml"), "linguistic: linguistic.onnx\npitch: pitch.onnx\n");
        File.WriteAllText(Path.Combine(pitchDir, "phonemes.txt"), "a\n");
        File.WriteAllBytes(Path.Combine(pitchDir, "linguistic.onnx"), [1, 2]);
        File.WriteAllText(Path.Combine(pitchDir, "dsdict.yaml"), "a: [a]\n");

        var errors = new DiffSingerExportValidator().Validate(outputDirectory);

        Assert.Contains(errors, e => e.Contains("pitch.onnx", StringComparison.Ordinal));
    }

    // {
    //   責務: [ExportVoicebankAsync: 検証用の正常な声庫を書き出し、出力フォルダを返す]
    //   引数: [project: テスト用プロジェクト]
    //   戻り値: [書き出した声庫の出力フォルダ]
    //   副作用: [テスト用ワークスペースの下へ合成モデルのフィクスチャを書く]
    // }
    private static async Task<string> ExportVoicebankAsync(TestProject project, string singerName = "テスト歌手")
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
            SingerName = singerName,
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

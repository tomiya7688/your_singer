using System.Text;
using System.Text.Encodings.Web;
using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;

namespace YourSinger.Process.Processing.Singing;

public sealed class DiffSingerExporter
{
    public const string TargetOpenUtauVersion = "0.1.565";

    public Task<DiffSingerExportResult> ExportAsync(
        ProjectWorkspace workspace,
        DiffSingerExportRequest request,
        CancellationToken cancellationToken = default)
    {
        ValidateRequest(request);

        var outputDirectory = Path.Combine(
            workspace.RootPath,
            "exports",
            Sanitize(request.SpeakerId),
            "singing",
            Sanitize(request.SingerName));

        Directory.CreateDirectory(outputDirectory);

        var generated = new List<string>();
        CopyFile(request.AcousticModelPath, Path.Combine(outputDirectory, "acoustic.onnx"), generated);
        CopyFile(request.DurationModelPath, Path.Combine(outputDirectory, "dsdur", "dur.onnx"), generated);
        CopyFile(request.DurationLinguisticModelPath, Path.Combine(outputDirectory, "dsdur", "linguistic.onnx"), generated);
        CopyFile(request.DurationDictionaryPath, Path.Combine(outputDirectory, "dsdur", "dsdict.yaml"), generated);

        if (!string.IsNullOrWhiteSpace(request.PitchDirectory))
            CopyDirectory(request.PitchDirectory, Path.Combine(outputDirectory, "dspitch"), generated);

        if (!string.IsNullOrWhiteSpace(request.VarianceDirectory))
            CopyDirectory(request.VarianceDirectory, Path.Combine(outputDirectory, "dsvariance"), generated);

        WriteEmotionPresets(request, outputDirectory, generated);

        CopyDirectory(request.VocoderDirectory, Path.Combine(outputDirectory, "dsvocoder"), generated);

        var phonemes = request.Phonemes
            .Where(x => !string.IsNullOrWhiteSpace(x))
            .Distinct(StringComparer.Ordinal)
            .ToArray();

        WriteText(
            Path.Combine(outputDirectory, "phonemes.txt"),
            string.Join(Environment.NewLine, phonemes) + Environment.NewLine,
            generated);

        WriteCharacterTxt(request.SingerName, outputDirectory, generated);

        WriteText(
            Path.Combine(outputDirectory, "character.yaml"),
            $"name: {YamlScalar(request.SingerName)}{Environment.NewLine}" +
            $"singer_type: diffsinger{Environment.NewLine}" +
            $"text_file_encoding: utf-8{Environment.NewLine}" +
            $"version: your_singer-v1{Environment.NewLine}",
            generated);

        WriteText(
            Path.Combine(outputDirectory, "dsconfig.yaml"),
            "phonemes: phonemes.txt\n" +
            "acoustic: acoustic.onnx\n" +
            "vocoder: dsvocoder\n" +
            "predict_dur: true\n",
            generated);

        var durationDirectory = Path.Combine(outputDirectory, "dsdur");
        Directory.CreateDirectory(durationDirectory);
        WriteText(
            Path.Combine(durationDirectory, "phonemes.txt"),
            string.Join(Environment.NewLine, phonemes) + Environment.NewLine,
            generated);
        WriteText(
            Path.Combine(durationDirectory, "dsconfig.yaml"),
            "phonemes: phonemes.txt\n" +
            "linguistic: linguistic.onnx\n" +
            "dur: dur.onnx\n" +
            "predict_dur: true\n",
            generated);

        var result = new DiffSingerExportResult
        {
            OutputDirectory = outputDirectory,
            OpenUtauVersion = TargetOpenUtauVersion,
            GeneratedFiles = generated
        };
        return Task.FromResult(result);
    }

    private static void ValidateRequest(DiffSingerExportRequest request)
    {
        RequireFile(request.AcousticModelPath, "acoustic model");
        RequireFile(request.DurationModelPath, "duration model");
        RequireFile(request.DurationLinguisticModelPath, "duration linguistic model");
        RequireFile(request.DurationDictionaryPath, "duration dictionary");

        ValidateOptionalPredictorDirectory(request.PitchDirectory, "dspitch");
        ValidateOptionalPredictorDirectory(request.VarianceDirectory, "dsvariance");

        if (!Directory.Exists(request.VocoderDirectory))
            throw new DirectoryNotFoundException($"vocoder directoryがありません: {request.VocoderDirectory}");
        RequireFile(Path.Combine(request.VocoderDirectory, "vocoder.yaml"), "vocoder config");

        if (request.Phonemes.Count == 0)
            throw new InvalidOperationException("phoneme定義がありません。");
        ValidateEmotionPresets(request);
    }

    // {
    //   責務: [ValidateEmotionPresets: 感情名の宣言を検査する]
    //   引数: [request: 書き出し要求]
    //   戻り値: [なし]
    //   エラー: [感情名が空・重複、または variance が無いのに宣言があるとき InvalidOperationException]
    // }
    private static void ValidateEmotionPresets(DiffSingerExportRequest request)
    {
        var presets = request.EmotionPresets;
        if (presets is null || presets.Count == 0)
            return;
        if (string.IsNullOrWhiteSpace(request.VarianceDirectory))
            throw new InvalidOperationException(
                "感情名を宣言するには variance モデルが必要です(variance が無いモデルは感情カーブを使えません)。");
        if (presets.Any(string.IsNullOrWhiteSpace))
            throw new InvalidOperationException("感情名は空でない文字列にしてください。");
        if (presets.Distinct(StringComparer.Ordinal).Count() != presets.Count)
            throw new InvalidOperationException("感情名が重複しています。");
    }

    // {
    //   責務: [WriteEmotionPresets: 対応する感情名を emotion_presets.json に書き出す]
    //   引数: [request: 書き出し要求(検査済み), outputDirectory: 出力先, generated: 生成物の記録]
    //   戻り値: [なし。宣言が無ければ何も書かない(書かない=感情カーブ非対応)]
    // }
    private static void WriteEmotionPresets(
        DiffSingerExportRequest request, string outputDirectory, List<string> generated)
    {
        if (request.EmotionPresets is not { Count: > 0 } presets)
            return;
        var json = JsonSerializer.Serialize(
            new { emotions = presets },
            new JsonSerializerOptions { WriteIndented = true, Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping });
        WriteText(Path.Combine(outputDirectory, SingingEmotionPresetCatalog.FileName), json + "\n", generated);
    }

    private static void ValidateOptionalPredictorDirectory(string? path, string label)
    {
        if (string.IsNullOrWhiteSpace(path))
            return;
        if (!Directory.Exists(path))
            throw new DirectoryNotFoundException($"{label} directoryがありません: {path}");

        RequireFile(Path.Combine(path, "dsconfig.yaml"), $"{label} config");
        RequireFile(Path.Combine(path, "phonemes.txt"), $"{label} phoneme definition");
        RequireFile(Path.Combine(path, "linguistic.onnx"), $"{label} linguistic model");
        RequireFile(Path.Combine(path, "dsdict.yaml"), $"{label} dictionary");
    }

    private static void RequireFile(string path, string label)
    {
        if (!File.Exists(path))
            throw new FileNotFoundException($"{label}がありません。", path);
    }

    private static void CopyFile(string source, string destination, List<string> generated)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
        File.Copy(source, destination, overwrite: true);
        generated.Add(destination);
    }

    private static void CopyDirectory(string source, string destination, List<string> generated)
    {
        Directory.CreateDirectory(destination);
        foreach (var file in Directory.EnumerateFiles(source, "*", SearchOption.AllDirectories))
        {
            var relative = Path.GetRelativePath(source, file);
            var target = Path.Combine(destination, relative);
            Directory.CreateDirectory(Path.GetDirectoryName(target)!);
            File.Copy(file, target, overwrite: true);
            generated.Add(target);
        }
    }

    // {
    //   責務: [WriteCharacterTxt: OpenUtauが声庫を検出するcharacter.txtをUTF-8で書き出す]
    //   処理: [name行を1行に整形し、character.yamlのtext_file_encoding: utf-8で読み方を宣言する]
    //   引数: [singerName: 歌手名, outputDirectory: 出力先, generated: 生成物の記録]
    //   戻り値: [なし]
    //   副作用: [outputDirectory/character.txt を作成し generated へ追加する]
    //   補足: [OpenUtau 0.1.565 は character.txt を見つけて声庫を登録し、宣言が無いと shift_jis で読む]
    // }
    private static void WriteCharacterTxt(string singerName, string outputDirectory, List<string> generated)
    {
        // 改行を含む名前は1行のname=にできないため、空白へ置き換える。
        var singleLineName = string.Join(
            " ",
            singerName.Split(['\r', '\n'], StringSplitOptions.RemoveEmptyEntries)).Trim();
        WriteText(
            Path.Combine(outputDirectory, "character.txt"),
            $"name={singleLineName}{Environment.NewLine}",
            generated);
    }

    private static void WriteText(string path, string content, List<string> generated)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        File.WriteAllText(path, content, new UTF8Encoding(false));
        generated.Add(path);
    }

    private static string Sanitize(string value)
    {
        foreach (var invalid in Path.GetInvalidFileNameChars())
            value = value.Replace(invalid, '_');
        return value;
    }

    private static string YamlScalar(string value) =>
        "'" + value.Replace("'", "''", StringComparison.Ordinal) + "'";
}

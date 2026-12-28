using System.Security.Cryptography;

namespace YourSinger.Process.Processing.Singing;

public sealed class DiffSingerExportValidator
{
    public IReadOnlyList<string> Validate(string root) => ValidateDetailed(root).Errors;

    // {
    //   責務: [ValidateDetailed: OpenUtau 0.1.565 基準で必須・任意サブモデル・版・Vocoderを検査し構造化結果を返す]
    // }
    public DiffSingerExportValidationReport ValidateDetailed(string root)
    {
        var errors = new List<string>();

        RequireNonEmptyFile(root, "character.txt", errors);
        RequireNonEmptyFile(root, "character.yaml", errors);
        RequireNonEmptyFile(root, "dsconfig.yaml", errors);
        RequireNonEmptyFile(root, "phonemes.txt", errors);
        RequireNonEmptyFile(root, "acoustic.onnx", errors);
        RequireNonEmptyFile(root, Path.Combine("dsdur", "dsconfig.yaml"), errors);
        RequireNonEmptyFile(root, Path.Combine("dsdur", "phonemes.txt"), errors);
        RequireNonEmptyFile(root, Path.Combine("dsdur", "linguistic.onnx"), errors);
        RequireNonEmptyFile(root, Path.Combine("dsdur", "dur.onnx"), errors);
        RequireNonEmptyFile(root, Path.Combine("dsdur", "dsdict.yaml"), errors);
        RequireNonEmptyFile(root, Path.Combine("dsvocoder", "vocoder.yaml"), errors);

        ValidateCharacterFiles(root, errors);
        ValidateRootDsConfig(root, errors);
        var vocoderSha256 = ValidateVocoderWeights(root, errors);

        var hasPitch = ValidatePredictorDirectory(root, "dspitch", "pitch:", "pitch.onnx", errors);
        var hasVariance = ValidatePredictorDirectory(root, "dsvariance", "variance:", "variance.onnx", errors);

        if (File.Exists(Path.Combine(root, SingingEmotionPresetCatalog.FileName)) && !hasVariance)
            errors.Add("emotion_presets.jsonがありますが、dsvarianceが存在しません。");

        var phonemes = Path.Combine(root, "phonemes.txt");
        if (File.Exists(phonemes) && File.ReadLines(phonemes).All(string.IsNullOrWhiteSpace))
            errors.Add("phonemes.txtが空です。");

        var provided = new List<string>();
        if (File.Exists(Path.Combine(root, "acoustic.onnx"))) provided.Add("acoustic");
        if (File.Exists(Path.Combine(root, "dsdur", "dur.onnx"))) provided.Add("dsdur");
        if (vocoderSha256 is not null) provided.Add("dsvocoder");
        if (hasPitch) provided.Add("dspitch");
        if (hasVariance) provided.Add("dsvariance");

        var missingOptional = new List<string>();
        if (!hasPitch) missingOptional.Add("dspitch");
        if (!hasVariance) missingOptional.Add("dsvariance");

        var composition = (hasPitch || hasVariance)
            ? "音響+duration+pitch/variance"
            : "音響+duration";

        return new DiffSingerExportValidationReport(
            errors,
            provided,
            missingOptional,
            errors.Count == 0,
            errors.Count == 0 && missingOptional.Count == 0,
            composition,
            vocoderSha256);
    }

    private static void ValidateRootDsConfig(string root, List<string> errors)
    {
        var rootConfig = Path.Combine(root, "dsconfig.yaml");
        if (!File.Exists(rootConfig)) return;
        var config = File.ReadAllText(rootConfig);
        foreach (var key in new[] { "phonemes:", "acoustic:", "vocoder:" })
        {
            if (!config.Contains(key, StringComparison.Ordinal))
                errors.Add($"dsconfig.yamlに必須key '{key.TrimEnd(':')}' がありません。");
        }
    }

    private static string? ValidateVocoderWeights(string root, List<string> errors)
    {
        var vocoderDir = Path.Combine(root, "dsvocoder");
        if (!Directory.Exists(vocoderDir)) return null;
        var candidates = new[] { Path.Combine(vocoderDir, "vocoder.onnx"), Path.Combine(vocoderDir, "model.ckpt") };
        var weightFile = candidates.FirstOrDefault(path => File.Exists(path) && new FileInfo(path).Length > 0);
        if (weightFile is null)
        {
            errors.Add("dsvocoderに有効なVocoderモデル(vocoder.onnxまたはmodel.ckpt)がありません。");
            return null;
        }
        return Convert.ToHexStringLower(SHA256.HashData(File.ReadAllBytes(weightFile)));
    }

    // {
    //   責務: [ValidateCharacterFiles: OpenUtauが声庫を検出・読込するcharacter.txt/character.yamlの必須項目と版を検査する]
    // }
    private static void ValidateCharacterFiles(string root, List<string> errors)
    {
        var characterTxt = Path.Combine(root, "character.txt");
        if (File.Exists(characterTxt))
        {
            var hasName = File.ReadLines(characterTxt).Any(line =>
            {
                var trimmed = line.Trim();
                return trimmed.StartsWith("name=", StringComparison.Ordinal)
                    && trimmed["name=".Length..].Trim().Length > 0;
            });
            if (!hasName)
                errors.Add("character.txtに空でない 'name=' がありません。");
        }

        var characterYaml = Path.Combine(root, "character.yaml");
        if (!File.Exists(characterYaml)) return;
        var text = File.ReadAllText(characterYaml);
        if (!text.Contains("text_file_encoding: utf-8", StringComparison.Ordinal))
            errors.Add("character.yamlに 'text_file_encoding: utf-8' がありません。");
        var versionLine = File.ReadLines(characterYaml)
            .Select(x => x.Trim())
            .FirstOrDefault(x => x.StartsWith("version:", StringComparison.Ordinal));
        if (versionLine is not null && !versionLine.EndsWith(DiffSingerSubmodelSpec.ExpectedCharacterYamlVersion, StringComparison.Ordinal))
            errors.Add($"character.yamlのversionが未対応です: {versionLine}");
    }

    private static bool ValidatePredictorDirectory(
        string root,
        string directoryName,
        string modelKey,
        string modelFileName,
        List<string> errors)
    {
        var directory = Path.Combine(root, directoryName);
        if (!Directory.Exists(directory))
            return false;

        var before = errors.Count;
        RequireNonEmptyFile(root, Path.Combine(directoryName, "dsconfig.yaml"), errors);
        RequireNonEmptyFile(root, Path.Combine(directoryName, "phonemes.txt"), errors);
        RequireNonEmptyFile(root, Path.Combine(directoryName, "linguistic.onnx"), errors);
        RequireNonEmptyFile(root, Path.Combine(directoryName, "dsdict.yaml"), errors);
        RequireNonEmptyFile(root, Path.Combine(directoryName, modelFileName), errors);

        var configPath = Path.Combine(directory, "dsconfig.yaml");
        if (File.Exists(configPath))
        {
            var config = File.ReadAllText(configPath);
            if (!config.Contains(modelKey, StringComparison.Ordinal))
                errors.Add($"{directoryName}/dsconfig.yamlに'{modelKey.TrimEnd(':')}'がありません。");
            if (!config.Contains("linguistic:", StringComparison.Ordinal))
                errors.Add($"{directoryName}/dsconfig.yamlに'linguistic'がありません。");
        }
        return errors.Count == before;
    }

    private static void RequireNonEmptyFile(string root, string relative, List<string> errors)
    {
        var full = Path.Combine(root, relative);
        if (!File.Exists(full))
            errors.Add($"必須ファイルがありません: {relative}");
        else if (new FileInfo(full).Length == 0)
            errors.Add($"必須ファイルが空です: {relative}");
    }
}

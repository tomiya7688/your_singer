namespace YourSinger.Process.Processing.Singing;

public sealed class DiffSingerExportValidator
{
    public IReadOnlyList<string> Validate(string root)
    {
        var errors = new List<string>();

        RequireFile(root, "character.txt", errors);
        RequireFile(root, "character.yaml", errors);
        RequireFile(root, "dsconfig.yaml", errors);
        RequireFile(root, "phonemes.txt", errors);
        RequireFile(root, "acoustic.onnx", errors);
        RequireFile(root, Path.Combine("dsdur", "dsconfig.yaml"), errors);
        RequireFile(root, Path.Combine("dsdur", "phonemes.txt"), errors);
        RequireFile(root, Path.Combine("dsdur", "linguistic.onnx"), errors);
        RequireFile(root, Path.Combine("dsdur", "dur.onnx"), errors);
        RequireFile(root, Path.Combine("dsdur", "dsdict.yaml"), errors);
        RequireFile(root, Path.Combine("dsvocoder", "vocoder.yaml"), errors);

        ValidateCharacterFiles(root, errors);

        var rootConfig = Path.Combine(root, "dsconfig.yaml");
        if (File.Exists(rootConfig))
        {
            var config = File.ReadAllText(rootConfig);
            foreach (var key in new[] { "phonemes:", "acoustic:", "vocoder:" })
            {
                if (!config.Contains(key, StringComparison.Ordinal))
                    errors.Add($"dsconfig.yamlに必須key '{key.TrimEnd(':')}' がありません。");
            }
        }

        ValidatePredictorDirectory(root, "dspitch", "pitch:", errors);
        ValidatePredictorDirectory(root, "dsvariance", "variance:", errors);

        var phonemes = Path.Combine(root, "phonemes.txt");
        if (File.Exists(phonemes) && File.ReadLines(phonemes).All(string.IsNullOrWhiteSpace))
            errors.Add("phonemes.txtが空です。");

        return errors;
    }

    // {
    //   責務: [ValidateCharacterFiles: OpenUtauが声庫を検出・読込するcharacter.txt/character.yamlの必須項目を検査する]
    //   引数: [root: 声庫のルート, errors: 検査結果の追記先]
    //   戻り値: [なし]
    //   エラー: [character.txt に空でない name= が無い、character.yaml に text_file_encoding: utf-8 が無いとき errors へ追加]
    //   補足: [character.txt が無い場合の欠落は呼び出し元の RequireFile が報告するため、ここでは内容だけ検査する]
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
        if (File.Exists(characterYaml)
            && !File.ReadAllText(characterYaml).Contains("text_file_encoding: utf-8", StringComparison.Ordinal))
            errors.Add("character.yamlに 'text_file_encoding: utf-8' がありません。");
    }

    private static void ValidatePredictorDirectory(
        string root,
        string directoryName,
        string modelKey,
        List<string> errors)
    {
        var directory = Path.Combine(root, directoryName);
        if (!Directory.Exists(directory))
            return;

        RequireFile(root, Path.Combine(directoryName, "dsconfig.yaml"), errors);
        RequireFile(root, Path.Combine(directoryName, "phonemes.txt"), errors);
        RequireFile(root, Path.Combine(directoryName, "linguistic.onnx"), errors);
        RequireFile(root, Path.Combine(directoryName, "dsdict.yaml"), errors);

        var configPath = Path.Combine(directory, "dsconfig.yaml");
        if (File.Exists(configPath))
        {
            var config = File.ReadAllText(configPath);
            if (!config.Contains(modelKey, StringComparison.Ordinal))
                errors.Add($"{directoryName}/dsconfig.yamlに'{modelKey.TrimEnd(':')}'がありません。");
            if (!config.Contains("linguistic:", StringComparison.Ordinal))
                errors.Add($"{directoryName}/dsconfig.yamlに'linguistic'がありません。");
        }
    }

    private static void RequireFile(string root, string relative, List<string> errors)
    {
        if (!File.Exists(Path.Combine(root, relative)))
            errors.Add($"必須ファイルがありません: {relative}");
    }
}

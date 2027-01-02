using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Process.Processing.Talk;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Processing.Export;

// {
//   責務: [TalkModelExportService: 学習が完了したトークジョブの成果物を、Style-BERT-VITS2の書き出し形式へまとめる]
//   処理: [1: ジョブの用途と状態を確かめる 2: 実行記録の相対パスを学習出力ディレクトリで解決する 3: config.json からモデル名を読む 4: 書き出す]
//   補足: [
//     成果物は学習時の実行記録(RunVerification.Artifacts)の config / style_vectors / model_weights を使う。
//     記録のパスは学習出力ディレクトリ(training/style-bert-vits2/<jobId>/trainer)からの相対パス。
//     学習が完了していない・成果物が欠けている・パスが出力先の外を指す場合は書き出さず、日本語の理由で失敗にする。
//   ]
// }
public sealed class TalkModelExportService
{
    public const string ConfigKind = "config";
    public const string StyleVectorsKind = "style_vectors";
    public const string ModelWeightsKind = "model_weights";

    private readonly StyleBertVits2Exporter _exporter = new();

    // {
    //   責務: [ExportAsync: ジョブの成果物をプロジェクトの exports フォルダへ書き出す]
    //   引数: [workspace: 作業領域, job: 学習が完了したトークジョブ, cancellationToken: 取消]
    //   戻り値: [result: 書き出し先と作成したファイル]
    //   エラー: [BuildRequest の失敗・成果物の検証失敗は InvalidOperationException]
    // }
    public async Task<StyleBertVits2ExportResult> ExportAsync(
        ProjectWorkspace workspace,
        TrainingJobRecord job,
        CancellationToken cancellationToken = default)
    {
        var request = BuildRequest(workspace, job);
        return await _exporter.ExportAsync(workspace, request, cancellationToken);
    }

    // {
    //   責務: [BuildRequest: ジョブの実行記録から書き出し要求を作る]
    //   引数: [workspace: 作業領域, job: 対象のジョブ]
    //   戻り値: [request: Style-BERT-VITS2の書き出し要求]
    //   エラー: [トーク以外・未完了・成果物の欠落・パス不正・モデル名が読めない時は InvalidOperationException]
    // }
    public static StyleBertVits2ExportRequest BuildRequest(ProjectWorkspace workspace, TrainingJobRecord job)
    {
        if (job.Target != TrainingTarget.Talk)
            throw new InvalidOperationException("トーク学習のジョブだけを書き出せます。");
        if (job.State != TrainingJobState.Succeeded)
            throw new InvalidOperationException(
                $"学習が完了したジョブだけを書き出せます(このジョブは{StateLabel(job.State)})。");

        var outputDirectory = TrainingOutputDirectory(workspace, job.JobId);
        var artifacts = job.RunVerification?.Artifacts ?? [];
        var config = ResolveArtifact(artifacts, outputDirectory, ConfigKind, "config.json", job.JobId);
        var styles = ResolveArtifact(artifacts, outputDirectory, StyleVectorsKind, "style_vectors.npy", job.JobId);
        var weights = ResolveArtifact(artifacts, outputDirectory, ModelWeightsKind, ".safetensorsのモデル", job.JobId);

        return new StyleBertVits2ExportRequest
        {
            ModelName = ReadModelName(config, job.JobId),
            SpeakerId = job.SpeakerId,
            ConfigJsonPath = config,
            ModelWeightsPath = weights,
            StyleVectorsPath = styles
        };
    }

    // {
    //   責務: [TrainingOutputDirectory: トーク学習の出力ディレクトリを返す]
    //   引数: [workspace: 作業領域, jobId: ジョブID]
    //   戻り値: [path: training/style-bert-vits2/<jobId>/trainer]
    //   エラー: [jobId がパスに使えない時は InvalidOperationException]
    // }
    public static string TrainingOutputDirectory(ProjectWorkspace workspace, string jobId)
    {
        string component;
        try
        {
            component = TrainingInputDirectory.RequireComponent(jobId);
        }
        catch (InvalidDataException exception)
        {
            throw new InvalidOperationException("ジョブIDにパスとして使えない文字があります。", exception);
        }
        return Path.Combine(workspace.RootPath, "training", "style-bert-vits2", component, "trainer");
    }

    // {
    //   責務: [ResolveArtifact: 実行記録から指定の種類の成果物を選び、学習出力ディレクトリの実パスにする]
    //   引数: [artifacts: 実行記録の成果物, outputDirectory: 学習出力ディレクトリ, kind: 成果物の種類, label: 画面に出す名前, jobId: ジョブID]
    //   戻り値: [path: 成果物の実パス]
    //   エラー: [該当が無い・相対パスでない・出力先の外を指す場合は InvalidOperationException]
    // }
    private static string ResolveArtifact(
        IReadOnlyList<TrainingRunArtifact> artifacts,
        string outputDirectory,
        string kind,
        string label,
        string jobId)
    {
        var found = artifacts.FirstOrDefault(x => string.Equals(x.Kind, kind, StringComparison.Ordinal));
        if (found is null)
        {
            var kinds = artifacts.Count == 0
                ? "記録はありません"
                : string.Join(" / ", artifacts.Select(x => x.Kind).Distinct(StringComparer.Ordinal));
            throw new InvalidOperationException(
                $"ジョブ {jobId} の実行記録に{label}({kind})がありません。記録にある成果物: {kinds}。");
        }
        if (Path.IsPathRooted(found.Path) || found.Path.Split('/', '\\').Contains(".."))
            throw new InvalidOperationException(
                $"ジョブ {jobId} の成果物のパスが相対パスではありません: {found.Path}");
        var root = Path.GetFullPath(outputDirectory);
        var prefix = root.EndsWith(Path.DirectorySeparatorChar) ? root : root + Path.DirectorySeparatorChar;
        var full = Path.GetFullPath(found.Path, root);
        if (!full.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException(
                $"ジョブ {jobId} の成果物が学習出力ディレクトリの外を指しています: {found.Path}");
        return full;
    }

    // {
    //   責務: [ReadModelName: config.json から学習したモデル名を読む]
    //   引数: [configPath: config.json のパス, jobId: ジョブID]
    //   戻り値: [modelName: config.json の model_name]
    //   エラー: [ファイルが無い・JSONが読めない・model_name が無い場合は InvalidOperationException]
    // }
    private static string ReadModelName(string configPath, string jobId)
    {
        if (!File.Exists(configPath))
            throw new InvalidOperationException($"ジョブ {jobId} の config.json が見つかりません: {configPath}");
        try
        {
            using var document = JsonDocument.Parse(File.ReadAllText(configPath));
            if (document.RootElement.ValueKind == JsonValueKind.Object &&
                document.RootElement.TryGetProperty("model_name", out var name) &&
                name.ValueKind == JsonValueKind.String &&
                name.GetString() is { Length: > 0 } modelName)
                return modelName;
        }
        catch (JsonException exception)
        {
            throw new InvalidOperationException($"config.json を解析できません: {exception.Message}", exception);
        }
        throw new InvalidOperationException($"config.json に model_name がありません: {configPath}");
    }

    // {
    //   責務: [StateLabel: ジョブの状態を日本語で返す]
    // }
    private static string StateLabel(TrainingJobState state) => state switch
    {
        TrainingJobState.Pending => "待機中",
        TrainingJobState.Running => "実行中",
        TrainingJobState.Succeeded => "完了",
        TrainingJobState.Failed => "失敗",
        _ => "中止"
    };
}

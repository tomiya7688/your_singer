using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Processing.Singing;

// { 責務: [DiffSingerVarianceOptions: Variance学習時の予測対象フラグ] }
public sealed record DiffSingerVarianceOptions(
    bool PredictEnergy = false,
    bool PredictBreathiness = true,
    bool PredictVoicing = false,
    bool PredictTension = false);

// { 責務: [DiffSingerVarianceBinarizeResult: Pitch/Variance binarizationの結果] }
public sealed record DiffSingerVarianceBinarizeResult(string ConfigPath, string BinaryDataDirectory, int ItemCount);

// {
//   責務: [DiffSingerVarianceBinarizeService: Pitch/Variance入力から設定を作成し公式binarizationを実行する]
// }
public sealed class DiffSingerVarianceBinarizeService(MlWorkerClient workerClient)
{
    public async Task<DiffSingerVarianceBinarizeResult> BinarizeAsync(
        ProjectWorkspace workspace,
        TrainingJobRecord job,
        string trainerRoot,
        string stage,
        DiffSingerVarianceOptions? options = null,
        CancellationToken cancellationToken = default)
    {
        if (job.Target != TrainingTarget.Singing)
            throw new InvalidOperationException("歌唱jobのみPitch/Varianceをbinarizationできます。");
        if (stage is not ("pitch" or "variance"))
            throw new ArgumentException($"未対応の学習stageです: {stage}", nameof(stage));
        var opts = options ?? new DiffSingerVarianceOptions();
        if (opts.PredictEnergy && opts.PredictBreathiness && opts.PredictVoicing)
            throw new InvalidOperationException("Energy・Breathiness・Voicingの同時有効化は禁止されています。");

        var jobId = TrainingInputDirectory.RequireComponent(job.JobId);
        var jobDirectory = Path.GetFullPath(Path.Combine(workspace.RootPath, "training", "diffsinger", jobId));
        var result = await workerClient.SendAsync("binarize_diffsinger_variance", new
        {
            trainer_root = trainerRoot,
            project_root = workspace.RootPath,
            job_id = jobId,
            speaker_id = job.SpeakerId,
            stage,
            options = new
            {
                predict_energy = opts.PredictEnergy,
                predict_breathiness = opts.PredictBreathiness,
                predict_voicing = opts.PredictVoicing,
                predict_tension = opts.PredictTension
            }
        }, cancellationToken);

        var prefix = jobDirectory + Path.DirectorySeparatorChar;
        if (!result.TryGetProperty("config_path", out var config) || config.GetString() is not { } path ||
            !Path.GetFullPath(path).StartsWith(prefix, StringComparison.OrdinalIgnoreCase) ||
            !File.Exists(path))
            throw new InvalidDataException($"{stage}学習設定の保存先がjob領域内にありません。");
        if (!result.TryGetProperty("binary_data_dir", out var binary) || binary.GetString() is not { } binaryPath ||
            !Path.GetFullPath(binaryPath).StartsWith(prefix, StringComparison.OrdinalIgnoreCase) ||
            !result.TryGetProperty("item_count", out var items) || !items.TryGetInt32(out var itemCount))
            throw new InvalidDataException($"{stage} binarizationの結果が不正です。");
        return new DiffSingerVarianceBinarizeResult(Path.GetFullPath(path), Path.GetFullPath(binaryPath), itemCount);
    }
}

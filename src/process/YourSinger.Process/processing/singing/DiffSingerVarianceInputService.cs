using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Processing.Singing;

// { 責務: [DiffSingerVarianceNote: Pitch/Variance学習入力の音符1件] }
public sealed record DiffSingerVarianceNote(string Lyric, int Midi, double DurationSec);

// { 責務: [DiffSingerVarianceItem: Pitch/Variance学習入力の1区間分] }
public sealed record DiffSingerVarianceItem(
    string SegmentId,
    IReadOnlyList<double> F0Hz,
    IReadOnlyList<DiffSingerVarianceNote> Notes,
    IReadOnlyList<string> Phonemes,
    IReadOnlyList<double> Durations);

// { 責務: [DiffSingerVarianceInputResult: Pitch/Variance入力生成の結果] }
public sealed record DiffSingerVarianceInputResult(string InputDirectory, int AcceptedCount, int HeldCount);

// {
//   責務: [DiffSingerVarianceInputService: 実測F0・ノート情報からPitch/Variance学習用入力を生成する]
//   補足: [F0不正・空ノートは推測値で埋めず保留または失敗とする]
// }
public sealed class DiffSingerVarianceInputService(MlWorkerClient workerClient)
{
    public async Task<DiffSingerVarianceInputResult> PrepareAsync(
        ProjectWorkspace workspace,
        TrainingJobRecord job,
        string stage,
        IReadOnlyList<DiffSingerVarianceItem> items,
        CancellationToken cancellationToken = default)
    {
        if (job.Target != TrainingTarget.Singing)
            throw new InvalidOperationException("歌唱jobのみPitch/Variance入力を生成できます。");
        if (stage is not ("pitch" or "variance"))
            throw new ArgumentException($"未対応の学習stageです: {stage}", nameof(stage));
        var jobId = TrainingInputDirectory.RequireComponent(job.JobId);
        var result = await workerClient.SendAsync("prepare_diffsinger_variance", new
        {
            project_root = workspace.RootPath,
            job_id = jobId,
            stage,
            items = items.Select(x => new
            {
                segment_id = x.SegmentId,
                f0_hz = x.F0Hz,
                notes = x.Notes.Select(n => new { lyric = n.Lyric, midi = n.Midi, duration_sec = n.DurationSec }).ToArray(),
                phonemes = x.Phonemes,
                durations = x.Durations
            }).ToArray()
        }, cancellationToken);

        var inputDir = result.GetProperty("input_dir").GetString()
            ?? throw new InvalidDataException($"{stage}入力ディレクトリが返りませんでした。");
        var accepted = result.GetProperty("accepted_count").GetInt32();
        var held = result.GetProperty("held_count").GetInt32();
        return new DiffSingerVarianceInputResult(Path.GetFullPath(inputDir), accepted, held);
    }
}

using YourSinger.Data.Models;
using YourSinger.Data.Processing;

namespace YourSinger.Process.Processing.Training;

// {
//   責務: [TrainingLogLocator: 学習ジョブが書き出す trainer ログの場所を、作業領域とジョブから求める]
//   処理: [1: 用途に応じて候補パスを作る 2: 実在するものだけを更新時刻の新しい順に並べる]
//   補足: [
//     ログの場所は worker が決めており、training/<backend>/<jobId>/... の下の trainer.log に書かれる。
//     jobId が不正な時は候補を作らず空を返す（パスを組み立てる前に例外にしない）。
//   ]
// }
public static class TrainingLogLocator
{
    public const string LogFileName = "trainer.log";

    // {
    //   責務: [Candidates: このジョブが書き出す学習ログの候補パスを、表示の優先順に返す]
    //   引数: [workspace: 作業領域, job: 対象の学習ジョブ]
    //   戻り値: [paths: 候補パス。実在は問わない。jobId が使えない時は空]
    // }
    public static IReadOnlyList<string> Candidates(ProjectWorkspace workspace, TrainingJobRecord job)
    {
        string jobId;
        try
        {
            jobId = TrainingInputDirectory.RequireComponent(job.JobId);
        }
        catch (InvalidDataException)
        {
            return [];
        }

        var paths = new List<string>();
        if (job.Target.HasFlag(TrainingTarget.Singing))
        {
            // 音響を先頭にし、続けて追加で学習する submodel の順に並べる。
            foreach (var stage in new[] { "trainer", "trainer-duration", "trainer-pitch", "trainer-variance" })
                paths.Add(Path.Combine(workspace.RootPath, "training", "diffsinger", jobId, stage, LogFileName));
        }
        if (job.Target.HasFlag(TrainingTarget.Talk))
        {
            paths.Add(Path.Combine(workspace.RootPath, "training", "style-bert-vits2", jobId, "trainer", LogFileName));
        }
        return paths;
    }

    // {
    //   責務: [Existing: 実在する学習ログだけを、更新時刻の新しい順に返す]
    //   引数: [workspace: 作業領域, job: 対象の学習ジョブ]
    //   戻り値: [paths: 実在するログのパス。無ければ空]
    // }
    public static IReadOnlyList<string> Existing(ProjectWorkspace workspace, TrainingJobRecord job) =>
        Candidates(workspace, job)
            .Where(File.Exists)
            .Select(path => (Path: path, WrittenAt: File.GetLastWriteTimeUtc(path)))
            .OrderByDescending(x => x.WrittenAt)
            .Select(x => x.Path)
            .ToArray();
}

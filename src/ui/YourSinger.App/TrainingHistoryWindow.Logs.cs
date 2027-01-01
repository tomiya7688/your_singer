using Avalonia.Threading;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Training;

namespace YourSinger.App;

// { 責務: [TrainingHistoryWindow(学習ログ): 選択または実行中のジョブの学習ログの末尾を表示し、実行中は自動で更新する] }
public sealed partial class TrainingHistoryWindow
{
    private readonly DispatcherTimer _logTimer = new() { Interval = TimeSpan.FromSeconds(2) };
    // 学習中のジョブ。実行中は選択を変えてもこのジョブのログを表示する。
    private string? _activeLogJobId;

    // {
    //   責務: [InitializeTrainingLog: ログの自動更新を始める準備をする(画面を作った直後に1回呼ぶ)]
    //   処理: [1: 2秒ごとに末尾を読み直す 2: 画面を閉じたら止める]
    // }
    private void InitializeTrainingLog()
    {
        _logTimer.Tick += (_, _) => RefreshTrainingLog();
        Closed += (_, _) => _logTimer.Stop();
    }

    // {
    //   責務: [BeginTrainingLog: 学習を始めたジョブのログを表示対象にし、自動更新を始める]
    //   引数: [jobId: 学習を始めたジョブの識別子]
    // }
    private void BeginTrainingLog(string jobId)
    {
        _activeLogJobId = jobId;
        _logTimer.Start();
        RefreshTrainingLog();
    }

    // {
    //   責務: [EndTrainingLog: 学習が終わったので自動更新を止め、最後の内容を表示する]
    // }
    private void EndTrainingLog()
    {
        _activeLogJobId = null;
        _logTimer.Stop();
        RefreshTrainingLog();
    }

    // {
    //   責務: [RefreshTrainingLog: 表示対象のジョブの学習ログの末尾を画面に出す]
    //   処理: [
    //     1: 表示対象のジョブを決める(実行中はそのジョブ、それ以外は選択中のバッチの最後のジョブ)
    //     2: 実在するログを探し、無ければ「まだありません」と出す
    //     3: 最新のログの末尾を読み、読めない時はその旨を出す
    //   ]
    //   副作用: [学習ログ欄と、その下のパス表示だけを変える]
    // }
    private void RefreshTrainingLog()
    {
        if (_workspace is not { } workspace)
            return;
        if (ResolveLogJob() is not { } job)
        {
            TrainingLogBox.Text = string.Empty;
            TrainingLogPathText.Text = string.Empty;
            return;
        }
        var existing = TrainingLogLocator.Existing(workspace, job);
        if (existing.Count == 0)
        {
            TrainingLogBox.Text = "（このジョブの学習ログはまだありません。学習を始めるとここに表示します）";
            TrainingLogPathText.Text = string.Empty;
            return;
        }
        var latest = existing[0];
        TrainingLogBox.Text = TrainingLogTail.ReadLastLines(latest) ?? "（学習ログを読めませんでした）";
        var others = existing.Count > 1 ? $"／ほかのログ {existing.Count - 1}件" : string.Empty;
        TrainingLogPathText.Text =
            $"{latest}（末尾 {TrainingLogTail.DefaultMaxLines} 行・2秒ごとに更新{others}）";
    }

    // {
    //   責務: [ResolveLogJob: ログを表示するジョブを決める]
    //   処理: [1: 学習中のジョブがあればそれを使う(バッチを切り替えても実行中のログを出す) 2: 無ければ選択中のバッチの最後のジョブを使う]
    //   戻り値: [job: 対象のジョブ。選べない時は null]
    // }
    private TrainingJobRecord? ResolveLogJob()
    {
        if (_activeLogJobId is { } activeId &&
            (BatchList.ItemsSource as IEnumerable<BatchRow>)
                ?.SelectMany(row => row.Batch.Jobs)
                .FirstOrDefault(job => job.JobId == activeId) is { } active)
            return active;
        return (BatchList.SelectedItem as BatchRow)?.Batch.Jobs.LastOrDefault();
    }
}

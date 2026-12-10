using Avalonia.Interactivity;

namespace YourSinger.App;

public sealed partial class MainWindow
{
    private bool _trainingHistoryOpen;

    private async void OnOpenTrainingHistoryClick(object? sender, RoutedEventArgs e) => await OpenTrainingHistoryAsync(null);

    // { 責務: [OpenTrainingHistoryAsync: 学習履歴画面を開く。startBatchIdがあれば読込後にそのバッチの待機中ジョブを学習する] 
    //   引数: [startBatchId: 開始するバッチID(通常の表示では null)] }
    private async Task OpenTrainingHistoryAsync(string? startBatchId)
    {
        if (_trainingHistoryOpen) return;
        _trainingHistoryOpen = true;
        try
        {
            var history = new TrainingHistoryWindow(_workspace, startBatchId);
            await history.ShowDialog(this);
            if (history.LastRecreatedBatchId is { } batchId)
                StatusText.Text = $"新しい学習ジョブを作成しました。学習は開始していません。{batchId}";
        }
        catch (Exception)
        {
            StatusText.Text = "学習履歴を開けませんでした。プロジェクトの保存先を確認してください。";
        }
        finally { _trainingHistoryOpen = false; }
    }
}

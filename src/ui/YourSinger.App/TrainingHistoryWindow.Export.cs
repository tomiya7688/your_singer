using Avalonia.Interactivity;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Export;

namespace YourSinger.App;

// { 責務: [TrainingHistoryWindow(書き出し): 選択したバッチの完了済みジョブをモデルの書き出し形式へまとめる] }
public sealed partial class TrainingHistoryWindow
{
    // 歌唱の書き出しは、学習成果物が checkpoint のみで ONNX への変換がまだ無いため、実行せず理由を返す。
    private const string SingingExportUnavailable =
        "歌唱の書き出しはまだできません。学習成果物が学習途中の重み(checkpoint)のみで、OpenUtau用のONNXへの変換が未実装です。";

    // {
    //   責務: [OnExportBatchClick: 選択中のバッチの完了済みジョブを書き出す]
    //   処理: [
    //     1: 選択中のバッチから完了済みジョブを取り出す
    //     2: トークは TalkModelExportService で書き出し、歌唱は理由を並べる
    //     3: 1件ごとの結果(書き出し先・理由)を状態欄にまとめる。1件の失敗で他を止めない
    //   ]
    //   副作用: [プロジェクトの exports 配下にファイルを作る。学習や素材は変更しない]
    // }
    private async void OnExportBatchClick(object? sender, RoutedEventArgs e) => await RunAsync(async token =>
    {
        if (_workspace is not { } workspace || BatchList.SelectedItem is not BatchRow row)
            return;
        var jobs = row.Batch.Jobs.Where(job => job.State == TrainingJobState.Succeeded).ToArray();
        if (jobs.Length == 0)
        {
            HistoryStatusText.Text = "書き出せる完了済みのジョブがありません。学習が完了してから書き出してください。";
            return;
        }

        var lines = new List<string>();
        foreach (var job in jobs)
        {
            token.ThrowIfCancellationRequested();
            var label = $"{(job.Target == TrainingTarget.Singing ? "歌唱" : "トーク")}({job.SpeakerId})";
            if (job.Target != TrainingTarget.Talk)
            {
                lines.Add($"{label}: {SingingExportUnavailable}");
                continue;
            }
            try
            {
                HistoryStatusText.Text = $"{label}を書き出しています…";
                var result = await new TalkModelExportService().ExportAsync(workspace, job, token);
                lines.Add($"{label}: {result.OutputDirectory} に {result.GeneratedFiles.Count}ファイルを書き出しました(Style-BERT-VITS2 {result.TargetVersion})。");
            }
            catch (InvalidOperationException exception)
            {
                lines.Add($"{label}: 書き出せませんでした: {exception.Message}");
            }
        }
        HistoryStatusText.Text = string.Join("\n", lines);
    });

    // {
    //   責務: [UpdateExportAvailability: 選択中のバッチに完了済みジョブがある時だけ書き出しボタンを有効にする]
    //   引数: [batch: 選択中のバッチ。null なら無効]
    // }
    private void UpdateExportAvailability(TrainingJobBatch? batch) =>
        ExportBatchButton.IsEnabled = !_busy && batch is not null &&
            batch.Jobs.Any(job => job.State == TrainingJobState.Succeeded);
}

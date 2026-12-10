using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Platform.Storage;

namespace YourSinger.App;

// { 責務: [MainWindow(一括操作): フォルダを選ぶだけで、読込・解析・学習ジョブ作成までを1操作で進める] }
public sealed partial class MainWindow
{
    // {
    //   責務: [OnOneClickTrainClick: フォルダを選び、読込・解析・ジョブ作成を続けて行い、学習画面を開く]
    //   処理: [
    //     1: 素材フォルダを選ぶ
    //     2: 読込(ImportAsync)と解析(AnalyzeAsync)を行う。読込に失敗したら止める
    //     3: 話者一覧を更新し、既定で選ばれた話者がいなければ、ジョブは作らず話者の選択を促す
    //     4: 選ばれた話者の学習ジョブを作成し、そのバッチを指定して学習画面を開く。学習画面は待機中ジョブを順に学習する
    //   ]
    //   引数: [sender: 押されたボタン, e: クリックの引数]
    //   補足: [話者の選択は既存の既定をそのまま使い、勝手に全話者を選ばない。学習の開始は学習画面の既存の開始処理を使う]
    // }
    private async void OnOneClickTrainClick(object? sender, RoutedEventArgs e)
    {
        var folders = await StorageProvider.OpenFolderPickerAsync(new FolderPickerOpenOptions
        {
            Title = "学習する素材フォルダを選択",
            AllowMultiple = false
        });

        if (folders.FirstOrDefault()?.TryGetLocalPath() is not { } path)
            return;

        // 読込に失敗した場合に、前のプロジェクトの結果で続けないよう先に消す。
        _manifest = null;
        await ImportAsync(path, Path.GetFileName(path));
        if (_manifest is null)
            return;

        await AnalyzeAsync();
        await RefreshAsync();

        if (!_speakerChecks.Values.Any(check => check.IsChecked == true))
        {
            StatusText.Text = "学習する話者が選ばれていません。話者を選んで「選択話者の学習ジョブを作成」を押してください。";
            return;
        }

        var batchId = await CreateJobsAsync();
        if (batchId is null)
            return;

        await OpenTrainingHistoryAsync(batchId);
    }
}

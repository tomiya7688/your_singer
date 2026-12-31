using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Platform.Storage;
using YourSinger.Data.Models;

namespace YourSinger.App;

// { 責務: [MainWindow(一括操作): フォルダを選ぶだけで、読込・解析・学習ジョブ作成までを1操作で進める] }
public sealed partial class MainWindow
{
    // {
    //   責務: [OnOneClickTrainClick: フォルダを選び、読込・解析・ジョブ作成を続けて行い、学習画面を開く]
    //   処理: [
    //     1: 素材フォルダを選ぶ
    //     2: 読込(ImportAsync)と解析(AnalyzeAsync)を行う。読込に失敗したら止める
    //     3: 話者一覧を更新する。既定で選ばれた話者がいなければ、発話量が最も多い1人を自動で選ぶ。それも決められなければ、ジョブは作らず話者の選択を促す
    //     4: 選ばれた話者の学習ジョブを作成し、そのバッチを指定して学習画面を開く。学習画面は待機中ジョブを順に学習する
    //   ]
    //   引数: [sender: 押されたボタン, e: クリックの引数]
    //   補足: [既定の話者が選ばれている時は、その選択をそのまま使う。既定が無い時だけ、発話量が最も多い1人を選ぶ。全話者は選ばない。学習の開始は学習画面の既存の開始処理を使う]
    // }
    private async void OnOneClickTrainClick(object? sender, RoutedEventArgs e)
    {
        var folders = await StorageProvider.OpenFolderPickerAsync(new FolderPickerOpenOptions
        {
            Title = "学習する素材フォルダを選択",
            SuggestedStartLocation = await LocalTrainingFolder.GetSuggestedAsync(StorageProvider),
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
            var mostSpoken = await FindMostSpokenSpeakerAsync();
            if (mostSpoken is null || !_speakerChecks.TryGetValue(mostSpoken.SpeakerId, out var mostSpokenCheck))
            {
                StatusText.Text = "学習する話者が選ばれていません。話者を選んで「選択話者の学習ジョブを作成」を押してください。";
                return;
            }

            mostSpokenCheck.IsChecked = true;
            StatusText.Text = $"発話量が最も多い話者（{mostSpoken.DisplayName}）を自動で選びました";
        }

        var batchId = await CreateJobsAsync();
        if (batchId is null)
            return;

        await OpenTrainingHistoryAsync(batchId);
    }

    // {
    //   責務: [FindMostSpokenSpeakerAsync: 話者解析の記録から、使用可能な発話時間が最も長い話者を1人選ぶ]
    //   処理: [
    //     1: 作業フォルダが無ければ、選ばない(null)
    //     2: 話者解析の記録を読む。記録が無い、または話者が0人なら、選ばない(null)
    //     3: UsableDurationSec の大きい順に並べ、同じ長さなら SpeakerId の昇順で先頭の話者を返す
    //   ]
    //   引数: []
    //   戻り値: [選ばれた話者の記録。選べない時は null]
    //   副作用: [話者解析の記録を読むだけで、画面や保存内容は変えない]
    //   補足: [選んだ話者のチェックを入れる処理は呼び出し元で行う。読込の例外は握りつぶさず、呼び出し元へ伝える]
    // }
    private async Task<SpeakerRecord?> FindMostSpokenSpeakerAsync()
    {
        if (_workspace is null)
            return null;

        var record = await _speakerRepository.LoadAsync(_workspace);
        if (record is null || record.Speakers.Count == 0)
            return null;

        return record.Speakers
            .OrderByDescending(speaker => speaker.UsableDurationSec)
            .ThenBy(speaker => speaker.SpeakerId, StringComparer.Ordinal)
            .First();
    }
}

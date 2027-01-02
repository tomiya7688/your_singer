using Avalonia.Interactivity;

namespace YourSinger.App;

public sealed partial class MainWindow
{
    private readonly SamplePlayer _samplePlayer = new();

    // {
    //   責務: [InitializePlayback: 画面を閉じた時に再生を止めて資源を片付ける(画面を作った直後に1回呼ぶ)]
    // }
    private void InitializePlayback() => Closed += (_, _) => _samplePlayer.Dispose();

    // {
    //   責務: [OnPlayRepresentativeClick: 選択した話者の代表サンプルをアプリ内で再生する]
    //   処理: [1: 代表サンプルのパスを求める 2: アプリ内の再生器で再生する 3: 失敗は状態欄に日本語で出す]
    // }
    private async void OnPlayRepresentativeClick(object? sender, RoutedEventArgs e) =>
        await RunUiActionAsync(async () =>
        {
            if (await ResolveRepresentativeSampleAsync() is not { } path)
                return;
            _samplePlayer.Play(path);
            StatusText.Text = $"代表サンプルを再生しています: {Path.GetFileName(path)}";
        }, "代表サンプルを再生できませんでした。");

    // {
    //   責務: [OnStopPlaybackClick: アプリ内の再生を止める]
    // }
    private void OnStopPlaybackClick(object? sender, RoutedEventArgs e)
    {
        if (_samplePlayer.PlayingPath is not { } path)
        {
            StatusText.Text = "再生中の音声はありません。";
            return;
        }
        _samplePlayer.Stop();
        StatusText.Text = $"再生を止めました: {Path.GetFileName(path)}";
    }

    // {
    //   責務: [ResolveRepresentativeSampleAsync: 選択した話者の代表サンプルのパスを返す]
    //   戻り値: [path: 代表サンプルの実パス。選べない・見つからない時は null(理由を状態欄に出す)]
    // }
    private async Task<string?> ResolveRepresentativeSampleAsync()
    {
        if (_workspace is null)
            return null;

        var speakerId = _speakerChecks.FirstOrDefault(x => x.Value.IsChecked == true).Key;
        if (speakerId is null)
        {
            StatusText.Text = "代表サンプルを確認する話者を選択してください。";
            return null;
        }

        var speakers = await _speakerRepository.LoadAsync(_workspace);
        var representativeId = speakers?.Speakers
            .FirstOrDefault(x => x.SpeakerId == speakerId)?
            .RepresentativeSegmentIds.FirstOrDefault();

        var dataset = await _datasetRepository.LoadAsync(_workspace);
        var path = dataset?.Segments
            .FirstOrDefault(x => x.SegmentId == representativeId)?
            .AudioPath;

        if (string.IsNullOrWhiteSpace(path) || !File.Exists(path))
        {
            StatusText.Text = "代表サンプル音声が見つかりません。";
            return null;
        }
        return path;
    }
}

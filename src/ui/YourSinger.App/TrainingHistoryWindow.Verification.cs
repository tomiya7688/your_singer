using System.Diagnostics;
using Avalonia.Interactivity;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Training;

namespace YourSinger.App;

public sealed partial class TrainingHistoryWindow
{
    private readonly SamplePlayer _samplePlayer = new();

    // {
    //   責務: [SampleRow: 試聴ボックスの1項目(ジョブ名つきの試験音声)]
    //   フィールド: [JobId: 対象ジョブ, Sample: 試験音声]
    // }
    private sealed record SampleRow(string JobId, VerificationSample Sample)
    {
        public override string ToString() => $"{JobId} / {Sample.Label}" + (TrainingVerificationPresenter.IsPlayable(Sample) ? "" : "(再生不可)");
    }

    // {
    //   責務: [DescribeVerification: ジョブ一式の検証状態の行を作り、試聴の選択肢を更新する]
    //   処理: [各ジョブの verification.json を読み、工程別の状態と試験音声を表示用の行にする]
    //   引数: [batch: 選択中のジョブ一式]
    //   戻り値: [text: 詳細欄へ足す日本語テキスト]
    //   副作用: [VerificationSampleCombo の項目を置き換える]
    // }
    private string DescribeVerification(TrainingJobBatch batch)
    {
        var rows = new List<SampleRow>();
        var text = new List<string>();
        foreach (var job in batch.Jobs)
        {
            TrainingVerificationLoad load = _workspace is null
                ? new(VerificationLoadStatus.Missing, null, null, "")
                : TrainingVerificationStore.Load(_workspace, job.JobId);
            var samples = TrainingVerificationStore.Samples(load);
            rows.AddRange(samples.Select(s => new SampleRow(job.JobId, s)));
            text.Add($"【{job.JobId} の学習後の検証】");
            text.AddRange(TrainingVerificationPresenter.Describe(job.State, load, samples));
        }
        VerificationSampleCombo.ItemsSource = rows;
        VerificationSampleCombo.SelectedItem = rows.FirstOrDefault(r => TrainingVerificationPresenter.IsPlayable(r.Sample));
        OpenSampleButton.IsEnabled = VerificationSampleCombo.SelectedItem is SampleRow;
        PlaySampleButton.IsEnabled = VerificationSampleCombo.SelectedItem is SampleRow row
            && TrainingVerificationPresenter.IsPlayable(row.Sample);
        StopSampleButton.IsEnabled = _samplePlayer.IsPlaying;
        return string.Join("\n", text);
    }

    private void OnSampleSelectionChanged(object? sender, Avalonia.Controls.SelectionChangedEventArgs e)
    {
        var playable = VerificationSampleCombo.SelectedItem is SampleRow row
            && TrainingVerificationPresenter.IsPlayable(row.Sample);
        OpenSampleButton.IsEnabled = VerificationSampleCombo.SelectedItem is SampleRow;
        PlaySampleButton.IsEnabled = playable;
    }

    private void OnOpenSampleClick(object? sender, RoutedEventArgs e)
    {
        if (VerificationSampleCombo.SelectedItem is not SampleRow row || !TrainingVerificationPresenter.IsPlayable(row.Sample)) return;
        try
        {
            // アプリ内の再生器が対応しない形式もあるため、OSの既定プレイヤーで開く導線も残す。
            System.Diagnostics.Process.Start(new ProcessStartInfo(row.Sample.FullPath) { UseShellExecute = true });
            HistoryStatusText.Text = $"試験音声を開きました: {row.Sample.Label}";
        }
        catch (Exception exception) when (exception is System.ComponentModel.Win32Exception or InvalidOperationException)
        {
            HistoryStatusText.Text = $"試験音声を開けませんでした。ファイルは次の場所にあります。\n{row.Sample.FullPath}";
        }
    }

    // {
    //   責務: [OnPlaySampleClick: 選択した試験音声をアプリ内で再生する]
    //   処理: [1: 再生できる試験音声か確かめる 2: アプリ内の再生器で再生する 3: 失敗は状態欄に日本語で出す]
    // }
    private void OnPlaySampleClick(object? sender, RoutedEventArgs e)
    {
        if (VerificationSampleCombo.SelectedItem is not SampleRow row || !TrainingVerificationPresenter.IsPlayable(row.Sample))
            return;
        try
        {
            _samplePlayer.Play(row.Sample.FullPath);
            StopSampleButton.IsEnabled = _samplePlayer.IsPlaying;
            HistoryStatusText.Text = $"試験音声を再生しています: {row.Sample.Label}";
        }
        catch (Exception exception) when (exception is InvalidOperationException or FileNotFoundException or
            NAudio.MmException or IOException)
        {
            HistoryStatusText.Text = $"試験音声をアプリ内で再生できませんでした: {exception.Message}";
        }
    }

    // {
    //   責務: [OnStopSampleClick: アプリ内の再生を止める]
    // }
    private void OnStopSampleClick(object? sender, RoutedEventArgs e)
    {
        _samplePlayer.Stop();
        StopSampleButton.IsEnabled = false;
        HistoryStatusText.Text = "再生を止めました。";
    }
}

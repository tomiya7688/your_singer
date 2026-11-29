using Avalonia.Interactivity;
using YourSinger.Process.Processing.Talk;

namespace YourSinger.App;

public sealed partial class MainWindow
{
    private async void OnPreviewEmotionStylesClick(object? sender, RoutedEventArgs e)
    {
        if (_workspace is null)
            return;

        if (!int.TryParse(EmotionMinCountBox.Text?.Trim(), out var min) || min < 1)
        {
            EmotionPlanText.Text = "最小区間数は1以上の整数にしてください。";
            return;
        }
        var speakerId = _speakerChecks.FirstOrDefault(x => x.Value.IsChecked == true).Key;
        if (speakerId is null)
        {
            EmotionPlanText.Text = "話者を選択してください。";
            return;
        }

        await RunUiActionAsync(async () =>
        {
            var dataset = await _datasetRepository.LoadAsync(_workspace);
            var classification = await _classificationRepository.LoadAsync(_workspace);
            if (dataset is null || classification is null)
            {
                EmotionPlanText.Text = "解析結果がまだありません。";
                return;
            }
            var speakers = await _speakerRepository.LoadAsync(_workspace);
            var excluded = speakers?.ExcludedSegmentIds ?? [];
            var plan = new EmotionStylePlanner().Plan(
                dataset.Segments, classification, speakerId, min, false, excluded);
            EmotionPlanText.Text = EmotionStylePlanSummary.Describe(plan);
        }, "感情別スタイルの作成見込みの確認に失敗しました。");
    }
}

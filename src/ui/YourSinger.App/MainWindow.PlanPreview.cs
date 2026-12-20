using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using Avalonia.Interactivity;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Dataset;
using YourSinger.Process.Processing.Training;

namespace YourSinger.App;

// {
//   責務: [MainWindow.PlanPreview: 作成済みジョブの素材量と、選んだ質感・初期化モードでの推奨学習計画を学習タブに表示する]
//   フィールド: [_planPreviewJobs: 直近に作成したジョブ(表示の対象)]
//   補足: [計画の判断は TrainingPlanPreview(既存のプランナー)に任せ、ここは入力の取り出しと表示だけを行う]
// }
public sealed partial class MainWindow
{
    private IReadOnlyList<TrainingJobRecord> _planPreviewJobs = [];

    // {
    //   責務: [OnShowPlanPreviewClick: 推奨学習計画の表示を更新する]
    //   処理: [ジョブが無ければ案内を出す。あれば ShowPlanPreviewAsync を実行する]
    // }
    private async void OnShowPlanPreviewClick(object? sender, RoutedEventArgs e) => await ShowPlanPreviewAsync();

    // {
    //   責務: [ShowPlanPreviewAsync: 各ジョブの素材量を数え、画面の質感・初期化モードでの推奨計画を表示する]
    //   処理: [1: ジョブごとに棚卸しを作る 2: 用途に対応する質感選択と画面の初期化モードを渡す 3: 内容分類が無い話者は理由を示す]
    //   エラー: [棚卸しを作れない話者は例外にせず、理由の行にする]
    // }
    private async Task ShowPlanPreviewAsync()
    {
        if (_workspace is null || _planPreviewJobs.Count == 0)
        {
            PlanPreviewText.Text = "先に「選択話者の学習ジョブを作成」を押してください。素材量と推奨計画はジョブ作成後に表示します。";
            return;
        }

        var provider = new SpeakerInventoryProvider(
            new AutoCorrectionService(_datasetRepository, _autoCorrectionRepository), _classificationRepository);
        var lines = new List<string>();
        foreach (var job in _planPreviewJobs)
        {
            lines.Add($"■ {job.SpeakerId} / {TargetLabel(job.Target)}");
            try
            {
                var inventory = await provider.BuildAsync(_workspace, job);
                var combo = job.Target == TrainingTarget.Singing ? SingingTextureCombo : TalkTextureCombo;
                var choice = SelectedTexture(combo, job.Target == TrainingTarget.Singing ? _singingTextures : _talkTextures);
                var options = BuildPlanOptions(combo);
                lines.AddRange(TrainingPlanPreview.Describe(
                    TrainingPlanContext.Current, job.Target, choice?.PresetId, choice?.Version, inventory,
                    options?.Mode ?? TrainingMode.Auto));
            }
            catch (InvalidOperationException exception)
            {
                lines.Add("素材量を数えられません: " + exception.Message);
            }
        }
        PlanPreviewText.Text = string.Join("\n", lines);
    }
}

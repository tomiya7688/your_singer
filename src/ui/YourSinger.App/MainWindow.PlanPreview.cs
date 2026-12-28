using System;
using System.Collections.Generic;
using System.Linq;
using System.Threading.Tasks;
using Avalonia.Platform.Storage;
using Avalonia.Interactivity;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Dataset;
using YourSinger.Process.Processing.Training;

namespace YourSinger.App;

// {
//   責務: [MainWindow.PlanPreview: 作成済みジョブの素材量と、選んだ質感・初期化モードでの推奨学習計画を学習タブに表示する]
//   フィールド: [_planPreviewJobs: 直近に作成したジョブ(表示の対象), _referenceAudioPath: 任意で選んだ参考音声(表示のみ。ジョブには保存しない)]
//   補足: [計画の判断は TrainingPlanPreview(既存のプランナー)に任せ、ここは入力の取り出しと表示だけを行う]
// }
public sealed partial class MainWindow
{
    private IReadOnlyList<TrainingJobRecord> _planPreviewJobs = [];
    private string? _referenceAudioPath;

    // {
    //   責務: [OnSelectReferenceAudioClick: 任意の参考音声を1件選び、画面に表示する]
    //   副作用: [_referenceAudioPath と ReferenceAudioText を更新する。ジョブ・IPCには渡さない]
    // }
    private async void OnSelectReferenceAudioClick(object? sender, RoutedEventArgs e)
    {
        var files = await StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions
        {
            Title = "同じ話者の参考音声を選択(wav)",
            AllowMultiple = false,
            FileTypeFilter = [new FilePickerFileType("WAV音声") { Patterns = ["*.wav"] }]
        });
        if (files.FirstOrDefault()?.TryGetLocalPath() is { } path)
        {
            _referenceAudioPath = path;
            ReferenceAudioText.Text = System.IO.Path.GetFileName(path) + "(同じ話者の参考音声。ジョブ作成時に複製・保存されます)";
        }
    }

    // { 責務: [OnClearReferenceAudioClick: 参考音声の選択を外す] }
    private void OnClearReferenceAudioClick(object? sender, RoutedEventArgs e)
    {
        _referenceAudioPath = null;
        ReferenceAudioConsentCheckBox.IsChecked = false;
        ReferenceAudioText.Text = "未選択(任意です)";
    }

    // {
    //   責務: [OnShowPlanPreviewClick: 推奨学習計画の表示を更新する]
    //   処理: [ジョブが無ければ案内を出す。あれば ShowPlanPreviewAsync を実行する]
    // }
    private async void OnShowPlanPreviewClick(object? sender, RoutedEventArgs e) => await ShowPlanPreviewAsync();

    // {
    //   責務: [ShowPlanPreviewAsync: 各ジョブの素材量を数え、画面の質感・初期化モードでの推奨計画を表示する]
    //   処理: [0: ジョブ作成前は、チェックした話者の現在の素材から仮のジョブ(表示専用・保存しない)を作って対象にする 1: ジョブごとに棚卸しを作る 2: 用途に対応する質感選択と画面の初期化モードを渡す 3: 内容分類が無い話者は理由を示す]
    //   エラー: [棚卸しを作れない話者は例外にせず、理由の行にする]
    // }
    private async Task ShowPlanPreviewAsync()
    {
        if (_workspace is null)
        {
            PlanPreviewText.Text = "先にプロジェクトを開いてください。";
            return;
        }

        var jobs = _planPreviewJobs.Count > 0 ? _planPreviewJobs : BuildProvisionalJobs();
        if (jobs.Count == 0)
        {
            PlanPreviewText.Text = "話者をチェックしてください。ジョブ作成前でも、チェックした話者の素材量と推奨計画を表示します。";
            return;
        }

        var provider = new SpeakerInventoryProvider(
            new AutoCorrectionService(_datasetRepository, _autoCorrectionRepository), _classificationRepository);
        var lines = new List<string>();
        foreach (var job in jobs)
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
        lines.Add(TrainingPlanPreview.DescribeReferenceAudio(_referenceAudioPath));
        PlanPreviewText.Text = string.Join("\n", lines);
    }

    // {
    //   責務: [BuildProvisionalJobs: ジョブ作成前の表示用に、チェックした話者の仮ジョブを作る]
    //   戻り値: [jobs: 話者・用途・補正設定だけを持つ表示専用のジョブ(保存しない)]
    // }
    private IReadOnlyList<TrainingJobRecord> BuildProvisionalJobs() => _speakerChecks
        .Where(x => x.Value.IsChecked == true)
        .Select(x => new TrainingJobRecord
        {
            JobId = "preview-" + x.Key,
            SpeakerId = x.Key,
            Target = TargetFromIndex(_speakerTargets[x.Key].SelectedIndex),
            AutoCorrectionEnabled = AutoCorrectionCheckBox.IsChecked != false,
            DatasetFingerprint = "preview"
        })
        .ToArray();
}

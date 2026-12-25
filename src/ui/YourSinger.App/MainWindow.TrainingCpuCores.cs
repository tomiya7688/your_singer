using System;
using System.Collections.Generic;
using System.Globalization;
using System.Linq;
using System.Threading.Tasks;
using Avalonia.Controls;
using YourSinger.Data.Models;

namespace YourSinger.App;

public sealed partial class MainWindow
{
    private const string DefaultCpuCoresChoice = "全コア（既定）";
    private IReadOnlyList<int?> _trainingCpuCoreChoices = [];
    private bool _applyingTrainingCpuCores;

    // {
    //   責務: [ApplyTrainingCpuCores: 保存済みのCPUコア数指定を学習設定の選択へ反映する]
    //   引数: [manifest: 読み込み済みのプロジェクト(null なら未読込として無効化する)]
    //   処理: [1: 先頭に「全コア（既定）」、続けて1から論理コア数までを並べる 2: 保存値が範囲外でも項目へ加え、黙って既定へ戻さない 3: 保存値を選択する]
    //   副作用: [TrainingCpuCoresCombo の項目・選択・有効状態を変える。保存は行わない]
    // }
    private void ApplyTrainingCpuCores(ProjectManifest? manifest)
    {
        var saved = manifest?.TrainingCpuCores;
        var choices = new List<int?> { null };
        choices.AddRange(Enumerable.Range(1, Environment.ProcessorCount).Select(x => (int?)x));
        if (saved is { } value && !choices.Contains(value))
            choices.Add(value);
        _trainingCpuCoreChoices = choices;

        _applyingTrainingCpuCores = true;
        try
        {
            TrainingCpuCoresCombo.ItemsSource = choices.Select(FormatCpuCoresChoice).ToArray();
            TrainingCpuCoresCombo.SelectedIndex = choices.IndexOf(saved);
            TrainingCpuCoresCombo.IsEnabled = manifest is not null;
        }
        finally
        {
            _applyingTrainingCpuCores = false;
        }
    }

    // {
    //   責務: [FormatCpuCoresChoice: CPUコア数の選択肢の表示文字を作る]
    //   引数: [cores: コア数。null は全コア(既定)]
    //   戻り値: [label: 画面に出す文字]
    // }
    private static string FormatCpuCoresChoice(int? cores) =>
        cores is { } value ? value.ToString(CultureInfo.InvariantCulture) : DefaultCpuCoresChoice;

    // {
    //   責務: [OnTrainingCpuCoresChanged: 利用者が選んだCPUコア数を、プロジェクトの保存先へ書き込む]
    //   引数: [sender: 学習に使うCPUコア数の選択, e: 選択変更の内容]
    //   処理: [1: 反映中または未読込なら何もしない 2: 保存先を読み直し、CPUコア数の指定だけを変えて保存する 3: 読み込み済みの内容を更新する]
    //   副作用: [project.json の training_cpu_cores を書き換える]
    //   エラー: [保存に失敗した場合は RunUiActionAsync が状態欄へ理由を出す]
    // }
    private async void OnTrainingCpuCoresChanged(object? sender, SelectionChangedEventArgs e)
    {
        if (_applyingTrainingCpuCores || _workspace is not { } workspace || _manifest is null)
            return;
        var index = TrainingCpuCoresCombo.SelectedIndex;
        if (index < 0 || index >= _trainingCpuCoreChoices.Count)
            return;
        var selected = _trainingCpuCoreChoices[index];
        var current = _manifest;

        await RunUiActionAsync(async () =>
        {
            var latest = await _projectRepository.LoadAsync(workspace) ?? current;
            latest.TrainingCpuCores = selected;
            await _projectRepository.SaveAsync(workspace, latest);
            _manifest = latest;
        }, "学習に使うCPUコア数を保存できませんでした:");
    }
}

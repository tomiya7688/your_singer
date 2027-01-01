using Avalonia.Interactivity;
using YourSinger.Process.Processing.Dataset;

namespace YourSinger.App;

public sealed partial class MainWindow
{
    // {
    //   責務: [InitializeAutoCorrectionDescription: 自動補完・補正のON/OFFの説明文を初期表示し、切替へ追随させる]
    //   処理: [1: 今のチェック状態に合う説明文を出す 2: チェックの切替で説明文を作り直す]
    //   副作用: [AutoCorrectionDescriptionText の文字を変える。保存は行わない]
    // }
    private void InitializeAutoCorrectionDescription()
    {
        ApplyAutoCorrectionDescription();
        AutoCorrectionCheckBox.IsCheckedChanged += OnAutoCorrectionChanged;
    }

    // {
    //   責務: [OnAutoCorrectionChanged: 自動補完・補正のチェックが切り替わったときに説明文を更新する]
    //   引数: [sender: チェックボックス, e: イベントの内容]
    //   副作用: [AutoCorrectionDescriptionText の文字を変える]
    // }
    private void OnAutoCorrectionChanged(object? sender, RoutedEventArgs e) =>
        ApplyAutoCorrectionDescription();

    // {
    //   責務: [ApplyAutoCorrectionDescription: 今のチェック状態に合う説明文を画面に出す]
    //   処理: [1: 未チェックだけをOFFとみなす 2: 対応する説明文を入れる]
    //   副作用: [AutoCorrectionDescriptionText の文字を変える]
    // }
    private void ApplyAutoCorrectionDescription() =>
        AutoCorrectionDescriptionText.Text =
            AutoCorrectionDescriptionPresenter.Describe(AutoCorrectionCheckBox.IsChecked != false);
}

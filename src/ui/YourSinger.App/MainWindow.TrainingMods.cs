using Avalonia.Interactivity;

namespace YourSinger.App;

// {
//   責務: [MainWindow.TrainingMods: 学習Modの管理画面を開く入口を、メイン画面に提供する]
//   補足: [画面の中身は ModManagementWindow が持つ。ここは開閉の二重起動防止だけを扱う]
// }
public sealed partial class MainWindow
{
    private bool _modWindowOpen;

    // {
    //   責務: [OnOpenTrainingModsClick: 学習Mod管理画面を開く]
    //   処理: [1: 既に開いていれば何もしない 2: 画面をモーダルで開く 3: 失敗は状態欄に出す]
    //   エラー: [画面の生成・表示に失敗したら状態欄に案内を出す(例外は外へ出さない)]
    // }
    private async void OnOpenTrainingModsClick(object? sender, RoutedEventArgs e)
    {
        if (_modWindowOpen) return;
        _modWindowOpen = true;
        try { await new ModManagementWindow().ShowDialog(this); }
        catch (Exception) { StatusText.Text = "学習Modの管理画面を開けませんでした。Modフォルダを確認してください。"; }
        finally
        {
            _modWindowOpen = false;
            // Modの有効・無効で質感が変わるため、選択肢を共有登録簿から読み直す。
            InitializePlanSelection();
        }
    }
}

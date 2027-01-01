using Avalonia.Interactivity;
using Avalonia.Platform.Storage;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Process.Processing.Project;

namespace YourSinger.App;

public sealed partial class MainWindow
{
    // {
    //   責務: [OnOpenProjectClick: 既存プロジェクトの project.json を選び、そのプロジェクトを開く]
    //   引数: [sender: 押されたボタン, e: クリックの引数]
    //   処理: [1: 開く処理を RunUiActionAsync で包む 2: 失敗時は状態欄に理由を出し、再試行できるようにする]
    // }
    private async void OnOpenProjectClick(object? sender, RoutedEventArgs e) =>
        await RunUiActionAsync(OpenExistingProjectAsync, "既存プロジェクトを開けませんでした。");

    // {
    //   責務: [OpenExistingProjectAsync: 選ばれた project.json の作業フォルダを読み込み、画面をその内容へ切り替える]
    //   処理: [
    //     1: プロジェクト保存先を初期位置にして project.json を選ばせる
    //     2: 選ばれたパスから作業フォルダを決める（project.json 以外は理由付きで失敗）
    //     3: 設定を読み、形式が対応しているか確かめる
    //     4: 読み込めた時だけ作業フォルダと設定を差し替え、解析と学習ジョブ作成を有効にして表示を更新する
    //   ]
    //   副作用: [_workspace・_manifest・ProjectPathText・各ボタンの有効状態と一覧表示を変える。保存は行わない]
    // }
    private async Task OpenExistingProjectAsync()
    {
        var manifestPath = await PickProjectManifestAsync();
        if (manifestPath is null)
            return;

        var workspace = new ProjectWorkspace(ProjectOpenTarget.Resolve(manifestPath));
        var manifest = await _projectRepository.LoadAsync(workspace)
            ?? throw new InvalidOperationException("プロジェクト設定が見つかりません。");
        if (manifest.SchemaVersion != ProjectManifest.CurrentSchemaVersion)
            throw new InvalidOperationException("このプロジェクト形式には対応していません。対応するアプリで開いてください。");

        _workspace = workspace;
        _manifest = manifest;
        ProjectPathText.Text = workspace.RootPath;
        AnalyzeButton.IsEnabled = true;
        CreateJobsButton.IsEnabled = true;
        await RefreshAsync();
        StatusText.Text = $"既存プロジェクトを開きました: {manifest.Name}";
    }

    // {
    //   責務: [PickProjectManifestAsync: プロジェクト保存先を初期位置にして project.json を選ばせる]
    //   処理: [1: 保存先フォルダがあれば初期位置にする 2: project.json だけを選べるダイアログを出す]
    //   戻り値: [path: 選ばれたパス。取り消した時は null]
    // }
    private async Task<string?> PickProjectManifestAsync()
    {
        var root = ProjectStore.ProjectsRoot();
        var start = Directory.Exists(root)
            ? await StorageProvider.TryGetFolderFromPathAsync(new Uri(root))
            : null;
        var files = await StorageProvider.OpenFilePickerAsync(new FilePickerOpenOptions
        {
            Title = "開くプロジェクトの project.json を選択",
            SuggestedStartLocation = start,
            AllowMultiple = false,
            FileTypeFilter =
            [
                new FilePickerFileType("プロジェクト設定") { Patterns = [ProjectOpenTarget.ManifestFileName] }
            ]
        });
        return files.FirstOrDefault()?.TryGetLocalPath();
    }
}

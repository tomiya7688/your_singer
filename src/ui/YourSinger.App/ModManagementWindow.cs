using Avalonia;
using Avalonia.Controls;
using Avalonia.Interactivity;
using Avalonia.Layout;
using Avalonia.Media;
using YourSinger.Process.Processing.Training;

namespace YourSinger.App;

// {
//   責務: [ModManagementWindow: 学習Modの配置・再読込・有効化/無効化と、日本語の状態を表示する画面]
//   フィールド: [
//     _loader: Modフォルダの読込と登録を行う。画面を開くたびに作る(学習画面の登録簿とは共有しない)。
//     _packs: 直近の読込結果。_list の選択と対応させる。
//   ]
//   補足: [
//     コード付きModは、出所と要求権限の確認チェックを入れるまで有効にしない。
//     学習計画画面(#112)の推奨計画には、ここで読んだ宣言をまだ接続していない。
//   ]
// }
public sealed class ModManagementWindow : Window
{
    private readonly TrainingModPackLoader _loader = new(
        TrainingModPackLoader.DefaultRoot(), new TexturePresetRegistry(),
        new TrainingStrategyRegistry(BuiltInTalkStrategies.CreateOperations(), BuiltInTalkStrategies.AvailableCapabilities),
        new TrainingProviderRegistry());
    private readonly ListBox _list = new() { MinHeight = 160 };
    private readonly TextBlock _details = new() { TextWrapping = TextWrapping.Wrap };
    private readonly CheckBox _confirm = new() { Content = "出所と要求権限を確認しました", IsVisible = false };
    private readonly Button _toggle = new() { Content = "有効にする", IsEnabled = false };
    private readonly TextBlock _status = new() { TextWrapping = TextWrapping.Wrap };
    private IReadOnlyList<TrainingModPackReport> _packs = [];

    // {
    //   責務: [ModManagementWindow(ctor): 画面を組み立て、開いたときにModフォルダを読み込む]
    //   処理: [1: 画面部品を並べる 2: 選択・有効化ボタン・再読込を結ぶ 3: Opened で読み込む]
    // }
    public ModManagementWindow()
    {
        Title = "学習Modの管理";
        Width = 720; Height = 620; MinWidth = 560; MinHeight = 480;
        WindowStartupLocation = WindowStartupLocation.CenterOwner;
        var reloadButton = new Button { Content = "再読み込み" };
        reloadButton.Click += (_, _) => Reload();
        _toggle.Click += OnToggleClick;
        _list.SelectionChanged += (_, _) => ShowSelected();
        Content = new ScrollViewer
        {
            Content = new StackPanel
            {
                Margin = new Thickness(24),
                Spacing = 12,
                Children =
                {
                    new TextBlock { Text = "学習Modの管理", FontSize = 24, FontWeight = FontWeight.SemiBold },
                    new TextBlock
                    {
                        Text = $"Modの配置先: {_loader.ModsRoot}\nフォルダを追加・変更したら「再読み込み」を押してください。アプリの再ビルドは不要です。",
                        TextWrapping = TextWrapping.Wrap
                    },
                    _list,
                    reloadButton,
                    _details,
                    _confirm,
                    new StackPanel { Orientation = Orientation.Horizontal, Spacing = 12, Children = { _toggle } },
                    _status
                }
            }
        };
        Opened += (_, _) => Reload();
    }

    // {
    //   責務: [Reload: Modフォルダを読み直し、一覧を更新する]
    //   副作用: [登録簿の内容が変わる。選択は可能な限り維持する]
    // }
    private void Reload()
    {
        var selected = _list.SelectedIndex;
        _packs = _loader.Reload();
        RefreshList(selected);
        _status.Text = _packs.Count == 0
            ? "Modが見つかりません。フォルダに preset.json・strategy.json・provider.json を置いてください。"
            : $"{_packs.Count} 件のModを読み込みました。";
    }

    // {
    //   責務: [RefreshList: 読込結果を一覧に表示する]
    //   引数: [selected: 再選択する位置(範囲外なら選択しない)]
    // }
    private void RefreshList(int selected)
    {
        _list.ItemsSource = _packs.Select(x => $"{x.PackId}　{(x.IsCode ? "コード付き" : "宣言のみ")}　{(x.Enabled ? "有効" : "無効")}").ToArray();
        if (selected >= 0 && selected < _packs.Count) _list.SelectedIndex = selected;
        ShowSelected();
    }

    // {
    //   責務: [ShowSelected: 選択したModの宣言ごとの状態・出所・要求権限を表示する]
    //   処理: [
    //     1: 選択が無ければ案内だけ出す
    //     2: 宣言ごとに日本語の状態と理由を出す
    //     3: コード付きで未有効なら、出所・要求権限と確認チェックを出す
    //   ]
    // }
    private void ShowSelected()
    {
        var pack = Selected();
        _confirm.IsVisible = pack is { IsCode: true, Enabled: false };
        _confirm.IsChecked = false;
        _toggle.IsEnabled = pack is not null;
        _toggle.Content = pack is { Enabled: true } ? "無効にする" : "有効にする";
        if (pack is null)
        {
            _details.Text = "Modを選択すると、宣言ごとの状態を表示します。";
            return;
        }
        var lines = new List<string> { $"フォルダ: {pack.Origin}" };
        if (pack.PackFailure is not null) lines.Add($"不正: {pack.PackFailure}");
        foreach (var item in pack.Items)
            lines.Add($"・{KindLabel(item.Kind)} {item.Id} {item.Version}: {TrainingModStatusLabels.Label(item.Status)}{(item.Reason.Length == 0 ? string.Empty : $"（{item.Reason}）")}");
        if (pack.IsCode)
        {
            lines.Add("コード付きModです。有効にすると外部の実行ファイルを起動する場合があります。");
            lines.Add("要求権限: " + (pack.PermissionsRequested.Count == 0 ? "なし" : string.Join("、", pack.PermissionsRequested.Select(TrainingModStatusLabels.PermissionLabel))));
        }
        _details.Text = string.Join("\n", lines);
    }

    // {
    //   責務: [OnToggleClick: 選択したModを有効または無効にする]
    //   処理: [
    //     1: コード付きModを有効にするときは、確認チェックと出所を渡す
    //     2: 読込結果を更新する。拒否された理由は状態欄に出す
    //   ]
    //   エラー: [拒否(出所の不一致・未登録など)は画面の状態欄に表示し、選択を変えない]
    // }
    private void OnToggleClick(object? sender, RoutedEventArgs e)
    {
        var pack = Selected();
        if (pack is null) return;
        var needsAcknowledgement = pack.IsCode && !pack.Enabled;
        if (needsAcknowledgement && _confirm.IsChecked != true)
        {
            _status.Text = "出所と要求権限を確認するチェックを入れてから有効にしてください。";
            return;
        }
        try
        {
            _packs = _loader.SetEnabled(pack.PackId, !pack.Enabled, needsAcknowledgement ? pack.Origin : null);
            _status.Text = !pack.Enabled ? $"{pack.PackId} を有効にしました。" : $"{pack.PackId} を無効にしました。旧ジョブの記録は残ります。";
            RefreshList(_list.SelectedIndex);
        }
        catch (InvalidOperationException exception)
        {
            _status.Text = exception.Message;
        }
    }

    // {
    //   責務: [Selected: 一覧で選ばれたModを返す]
    //   戻り値: [選択中の読込結果。選択が無ければ null]
    // }
    private TrainingModPackReport? Selected() =>
        _list.SelectedIndex >= 0 && _list.SelectedIndex < _packs.Count ? _packs[_list.SelectedIndex] : null;

    // {
    //   責務: [KindLabel: 宣言の種類を日本語の表示名にする]
    //   引数: [kind: preset・strategy・provider の識別子]
    //   戻り値: [質感プリセット・学習戦略・学習Provider のいずれか]
    // }
    private static string KindLabel(string kind) => kind switch
    {
        TrainingModPackLoader.KindPreset => "質感プリセット",
        TrainingModPackLoader.KindStrategy => "学習戦略",
        TrainingModPackLoader.KindProvider => "学習Provider",
        _ => "宣言"
    };
}

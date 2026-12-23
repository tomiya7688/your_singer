using YourSinger.Data.Models;

namespace YourSinger.Process.Processing.Training;

// {
//   責務: [TrainingModStatusLabels: Modの状態と要求権限を、設計書の日本語表示へ変換する]
//   補足: [状態の名称は strategy-plugin-api.md §3 に従う。設計にない状態名は作らない]
// }
public static class TrainingModStatusLabels
{
    // {
    //   責務: [Label: 状態値(英語の識別子)を日本語の表示名にする]
    //   引数: [status: TexturePresetStatus の値]
    //   戻り値: [利用可能・一部対応・不足・非対応・不正・無効のいずれか。未知の値は不正として扱う]
    // }
    public static string Label(string status) => status switch
    {
        TexturePresetStatus.Available => "利用可能",
        TexturePresetStatus.Partial => "一部対応",
        TexturePresetStatus.Unavailable => "不足",
        TexturePresetStatus.Unsupported => "非対応",
        TexturePresetStatus.Disabled => "無効",
        _ => "不正"
    };

    // {
    //   責務: [PermissionLabel: provider.json の要求権限を、利用者に示す日本語にする]
    //   引数: [permission: 権限の識別子]
    //   戻り値: [日本語の説明。未知の権限は「未知の権限」(有効化の判断材料として示す)]
    // }
    public static string PermissionLabel(string permission) => permission switch
    {
        "read_provided_artifacts" => "提供された資料の読込",
        "write_job_artifacts" => "ジョブ成果物の書込",
        _ => "未知の権限"
    };
}

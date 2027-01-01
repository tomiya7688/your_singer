namespace YourSinger.Process.Processing.Project;

// {
//   責務: [ProjectStore: Voice Project の保存先と、新しい作業フォルダの名前を決める]
//   処理: [1: 保存先は LocalApplicationData 配下の YourSinger/projects にする 2: 作業フォルダ名は日時と安全な名前にする]
//   補足: [保存先はリポジトリの外に置く（素材やモデルをコミットしないため）。ファイル名に使えない文字だけを '_' に置き換える]
// }
public static class ProjectStore
{
    // {
    //   責務: [ProjectsRoot: この端末のプロジェクト保存先を返す]
    //   戻り値: [root: LocalApplicationData/YourSinger/projects の絶対パス]
    // }
    public static string ProjectsRoot() =>
        ProjectsRoot(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData));

    // {
    //   責務: [ProjectsRoot: 指定した LocalApplicationData からプロジェクト保存先を組み立てる]
    //   引数: [localAppData: LocalApplicationData のフォルダ]
    //   戻り値: [root: YourSinger/projects のパス]
    // }
    public static string ProjectsRoot(string localAppData) =>
        Path.Combine(localAppData, "YourSinger", "projects");

    // {
    //   責務: [CreateWorkspacePath: 新しいプロジェクトの作業フォルダを作る。フォルダ自体はまだ作らない]
    //   引数: [root: プロジェクト保存先, projectName: 利用者が付けた名前, now: 作る時刻]
    //   戻り値: [path: 日時と安全な名前を並べたフォルダのパス]
    // }
    public static string CreateWorkspacePath(string root, string projectName, DateTime now) =>
        Path.Combine(root, $"{now:yyyyMMdd_HHmmss}_{SafeFileName(projectName)}");

    // {
    //   責務: [SafeFileName: プロジェクト名を、ファイル名に使える文字だけの名前にする]
    //   引数: [projectName: 利用者が付けた名前]
    //   戻り値: [name: 使えない文字を '_' にした名前]
    // }
    public static string SafeFileName(string projectName) =>
        string.Concat(projectName.Select(character =>
            Path.GetInvalidFileNameChars().Contains(character) ? '_' : character));
}

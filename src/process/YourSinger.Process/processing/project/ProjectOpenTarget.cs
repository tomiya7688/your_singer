namespace YourSinger.Process.Processing.Project;

// {
//   責務: [ProjectOpenTarget: 利用者が選んだパスから、開ける Voice Project の作業フォルダを決める]
//   処理: [1: パスが空でないか確かめる 2: ファイル名が project.json か確かめる 3: 親フォルダを作業フォルダとして返す]
//   補足: [
//     project.json 以外を選ばれた時は、親フォルダから推測せず日本語の理由で失敗にする。
//     大文字・小文字の違いは許す（Windows のファイル名に合わせる）。
//   ]
// }
public static class ProjectOpenTarget
{
    public const string ManifestFileName = "project.json";

    // {
    //   責務: [Resolve: 選ばれた project.json のパスから作業フォルダを返す]
    //   引数: [selectedPath: 利用者が選んだファイルのパス]
    //   戻り値: [root: プロジェクトの作業フォルダ]
    //   エラー: [空のパス・別名のファイル・親フォルダを取れない時は InvalidOperationException]
    // }
    public static string Resolve(string? selectedPath)
    {
        if (string.IsNullOrWhiteSpace(selectedPath))
            throw new InvalidOperationException("開くプロジェクトの project.json を選んでください。");
        if (!string.Equals(Path.GetFileName(selectedPath), ManifestFileName, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException($"プロジェクト直下の {ManifestFileName} を選んでください。");
        var root = Path.GetDirectoryName(selectedPath);
        if (string.IsNullOrWhiteSpace(root))
            throw new InvalidOperationException("プロジェクトのフォルダを特定できませんでした。");
        return root;
    }
}

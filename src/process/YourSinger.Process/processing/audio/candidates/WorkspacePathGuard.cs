using YourSinger.Data.Processing;

namespace YourSinger.Process.Processing.Audio.Candidates;

// {
//   "責務": "WorkspacePathGuard: 記録された相対パスが、リンクを解決しても作業領域内のファイルを指すか確認する",
//   "フィールド": []
// }
internal static class WorkspacePathGuard
{
    // {
    //   "責務": "TryResolve: 相対パスを作業領域内の実ファイルへ解決する",
    //   "処理": ["1: 絶対パスと領域外を拒否する", "2: 途中のリンク先も領域内か確認する"],
    //   "引数": ["workspace: 作業領域", "relativePath: 記録された相対パス"],
    //   "戻り値": ["path: 解決した絶対パス", "reason: 拒否理由コード"]
    // }
    internal static (string? Path, string? Reason) TryResolve(ProjectWorkspace workspace, string relativePath)
    {
        if (string.IsNullOrWhiteSpace(relativePath) || System.IO.Path.IsPathRooted(relativePath))
            return (null, "path_not_relative");
        var root = System.IO.Path.TrimEndingDirectorySeparator(workspace.RootPath);
        var full = System.IO.Path.GetFullPath(System.IO.Path.Combine(root, relativePath));
        if (!IsInside(root, full)) return (null, "path_outside_workspace");
        var current = root;
        foreach (var part in System.IO.Path.GetRelativePath(root, full).Split(System.IO.Path.DirectorySeparatorChar))
        {
            current = System.IO.Path.Combine(current, part);
            FileSystemInfo info = Directory.Exists(current) ? new DirectoryInfo(current) : new FileInfo(current);
            if (info.LinkTarget is null) continue;
            var target = info.ResolveLinkTarget(returnFinalTarget: true);
            if (target is null || !IsInside(root, target.FullName)) return (null, "link_outside_workspace");
        }

        return File.Exists(full) ? (full, null) : (null, "file_missing");
    }

    // {
    //   "責務": "IsInside: パスが根の配下か判定する",
    //   "処理": ["1: 区切りを付けた前方一致で比べる。Windowsは大文字小文字を区別しない"],
    //   "引数": ["root: 作業領域の根", "path: 対象の絶対パス"],
    //   "戻り値": ["inside: 配下なら真"]
    // }
    private static bool IsInside(string root, string path) => path.StartsWith(
        root + System.IO.Path.DirectorySeparatorChar,
        OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal);
}

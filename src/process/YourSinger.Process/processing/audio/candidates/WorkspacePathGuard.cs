using YourSinger.Data.Processing;

namespace YourSinger.Process.Processing.Audio.Candidates;

// {
//   "責務": "WorkspacePathGuard: 記録された相対パスが、リンクを解決しても作業領域内のファイルを指すか確認する",
//   "フィールド": []
// }
internal static class WorkspacePathGuard
{
    private const int MaximumLinks = 32;
    private static StringComparison Comparison =>
        OperatingSystem.IsWindows() ? StringComparison.OrdinalIgnoreCase : StringComparison.Ordinal;

    // {
    //   "責務": "TryResolve: 相対パスを作業領域内の実ファイルへ解決する",
    //   "処理": ["1: 絶対パス・使えない文字・領域外を拒否する", "2: リンクを1段ずつたどって実体を決める", "3: ファイルの存在を確認する"],
    //   "引数": ["workspace: 作業領域", "relativePath: 記録された相対パス"],
    //   "戻り値": ["path: リンクを含まない絶対パス", "reason: 拒否理由コード"]
    // }
    internal static (string? Path, string? Reason) TryResolve(ProjectWorkspace workspace, string relativePath)
    {
        if (string.IsNullOrWhiteSpace(relativePath) || System.IO.Path.IsPathRooted(relativePath))
            return (null, "path_not_relative");
        if (relativePath.Contains('\0')) return (null, "path_invalid");
        var root = System.IO.Path.TrimEndingDirectorySeparator(workspace.RootPath);
        try
        {
            var full = System.IO.Path.GetFullPath(System.IO.Path.Combine(root, relativePath));
            if (!IsInside(root, full)) return (null, "path_outside_workspace");
            var (resolved, reason) = FollowLinks(root, full[(root.Length + 1)..]);
            if (resolved is null) return (null, reason);
            return File.Exists(resolved) ? (resolved, null) : (null, "file_missing");
        }
        catch (Exception exception) when (exception is ArgumentException or IOException or UnauthorizedAccessException)
        {
            return (null, "unreadable");
        }
    }

    // {
    //   "責務": "FollowLinks: 根から要素を1つずつ進み、途中やリンク先にあるリンクもすべて領域内か確認する",
    //   "処理": ["1: リンクに当たったら行き先の要素を残りの先頭へ入れる", "2: 上の階層へ戻る要素は解決済みの位置から戻る", "3: たどる回数の上限で循環を止める"],
    //   "引数": ["root: 作業領域の根", "relativePath: 根からの相対パス"],
    //   "戻り値": ["path: リンクを含まない絶対パス", "reason: 領域外か循環の理由コード"]
    // }
    private static (string? Path, string? Reason) FollowLinks(string root, string relativePath)
    {
        var pending = new LinkedList<string>(Split(relativePath));
        var current = root;
        var links = 0;
        while (pending.First is { } node)
        {
            pending.RemoveFirst();
            if (node.Value == ".") continue;
            if (node.Value == "..")
            {
                if (!IsInside(root, current)) return (null, "link_outside_workspace");
                current = System.IO.Path.GetDirectoryName(current)!;
                continue;
            }

            var next = System.IO.Path.Combine(current, node.Value);
            FileSystemInfo info = Directory.Exists(next) ? new DirectoryInfo(next) : new FileInfo(next);
            if (info.LinkTarget is not { } target)
            {
                current = next;
                continue;
            }

            if (++links > MaximumLinks) return (null, "unreadable");
            if (System.IO.Path.IsPathRooted(target))
            {
                if (!IsInside(root, target) && !IsSame(root, target)) return (null, "link_outside_workspace");
                target = target[root.Length..];
                current = root;
            }

            foreach (var part in Split(target).Reverse()) pending.AddFirst(part);
        }

        return (current, null);
    }

    private static string[] Split(string path) => path.Split(
        [System.IO.Path.DirectorySeparatorChar, System.IO.Path.AltDirectorySeparatorChar],
        StringSplitOptions.RemoveEmptyEntries);

    // {
    //   "責務": "IsInside: パスが根の配下か判定する",
    //   "処理": ["1: 区切りを付けた前方一致で比べる。Windowsは大文字小文字を区別しない"],
    //   "引数": ["root: 作業領域の根", "path: 対象の絶対パス"],
    //   "戻り値": ["inside: 配下なら真"]
    // }
    private static bool IsInside(string root, string path) => path.StartsWith(
        root + System.IO.Path.DirectorySeparatorChar, Comparison);

    private static bool IsSame(string root, string path) =>
        string.Equals(root, System.IO.Path.TrimEndingDirectorySeparator(path), Comparison);
}

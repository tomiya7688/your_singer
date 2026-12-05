using System.Diagnostics;

namespace YourSinger.Process.Tests;

// { "責務": "CandidateLinkFixture: 管理者権限が無くても作れるディレクトリのリンクを用意する" }
internal static class CandidateLinkFixture
{
    // {
    //   "責務": "LinkDirectory: Windowsではjunction、その他ではシンボリックリンクを作る",
    //   "処理": ["1: OSに応じてリンクを作る", "2: 作れなければ失敗にする"],
    //   "引数": ["link: 作るリンク", "target: リンク先"],
    //   "戻り値": [],
    //   "エラー": ["リンクを作れない場合はInvalidOperationExceptionを送出する"]
    // }
    internal static void LinkDirectory(string link, string target)
    {
        if (!OperatingSystem.IsWindows())
        {
            Directory.CreateSymbolicLink(link, target);
            return;
        }

        var start = new ProcessStartInfo("cmd.exe") { CreateNoWindow = true, RedirectStandardOutput = true };
        foreach (var argument in new[] { "/c", "mklink", "/J", link, target }) start.ArgumentList.Add(argument);
        using var process = System.Diagnostics.Process.Start(start)!;
        process.StandardOutput.ReadToEnd();
        process.WaitForExit();
        if (process.ExitCode != 0) throw new InvalidOperationException("junctionを作れませんでした。");
    }
}

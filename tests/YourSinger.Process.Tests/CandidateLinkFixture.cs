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

        // cmd.exeは引用符の無い&を区切りとして扱うので、両方のパスを常に引用する。
        var start = new ProcessStartInfo("cmd.exe", $"/c mklink /J \"{link}\" \"{target}\"")
        {
            CreateNoWindow = true,
            RedirectStandardOutput = true
        };
        using var process = System.Diagnostics.Process.Start(start)!;
        process.StandardOutput.ReadToEnd();
        process.WaitForExit();
        if (process.ExitCode != 0) throw new InvalidOperationException("junctionを作れませんでした。");
    }

    // {
    //   "責務": "Remove: リンク先をたどらずにリンクだけを消す",
    //   "処理": ["1: Windowsはjunctionをディレクトリとして、その他はファイルとして削除する"],
    //   "引数": ["link: 消すリンク"],
    //   "戻り値": []
    // }
    internal static void Remove(string link)
    {
        if (OperatingSystem.IsWindows()) Directory.Delete(link);
        else File.Delete(link);
    }
}

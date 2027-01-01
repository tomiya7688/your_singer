using System.Text;

namespace YourSinger.Process.Processing.Training;

// {
//   責務: [TrainingLogTail: 学習ログの末尾だけを読み、画面に出す文字列にする]
//   処理: [1: ファイルを共有読み取りで開く 2: 末尾 maxBytes だけを読み、maxLines 行に切り詰める]
//   補足: [
//     Trainer が書き込み中でも読めるよう FileShare.ReadWrite で開く。
//     読めない（無い・権限が無い）時は例外にせず null を返す。呼び出し側は「まだログがありません」と表示する。
//   ]
// }
public static class TrainingLogTail
{
    public const int DefaultMaxLines = 200;
    public const int DefaultMaxBytes = 128 * 1024;

    // {
    //   責務: [ReadLastLines: 指定のファイルの末尾を、最大 maxLines 行だけ返す]
    //   引数: [path: ログのパス。null なら読まない, maxLines: 返す最大行数, maxBytes: 読む最大バイト数(末尾から)]
    //   戻り値: [text: 末尾の文字列。ファイルが無い・空・読めない時は null]
    //   エラー: [送出しない]
    // }
    public static string? ReadLastLines(string? path, int maxLines = DefaultMaxLines, int maxBytes = DefaultMaxBytes)
    {
        if (string.IsNullOrWhiteSpace(path) || maxLines <= 0 || maxBytes <= 0)
            return null;
        try
        {
            using var stream = new FileStream(
                path, FileMode.Open, FileAccess.Read, FileShare.ReadWrite | FileShare.Delete);
            var length = stream.Length;
            if (length == 0)
                return string.Empty;
            var start = Math.Max(0, length - maxBytes);
            stream.Seek(start, SeekOrigin.Begin);
            var buffer = new byte[length - start];
            var read = 0;
            while (read < buffer.Length)
            {
                var chunk = stream.Read(buffer, read, buffer.Length - read);
                if (chunk == 0)
                    break;
                read += chunk;
            }
            var text = Encoding.UTF8.GetString(buffer, 0, read);
            // 途中から読んだ時は、最初の不完全な行を捨てる。
            if (start > 0)
            {
                var firstBreak = text.IndexOf('\n');
                text = firstBreak < 0 ? string.Empty : text[(firstBreak + 1)..];
            }
            var lines = text.Replace("\r\n", "\n", StringComparison.Ordinal).Split('\n');
            // 末尾の改行でできる空行は落とす。
            var count = lines.Length;
            while (count > 0 && lines[count - 1].Length == 0)
                count--;
            var from = Math.Max(0, count - maxLines);
            return string.Join("\n", lines[from..count]);
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException or
            ArgumentException or NotSupportedException or System.Security.SecurityException)
        {
            return null;
        }
    }
}

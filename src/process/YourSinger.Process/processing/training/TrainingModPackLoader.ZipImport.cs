using System.IO.Compression;

namespace YourSinger.Process.Processing.Training;

// {
//   責務: [ModImportLimits: zip取込の展開サイズとエントリ数の上限(zip bomb対策)]
//   フィールド: [
//     MaxEntries: エントリ数の上限。MaxTotalBytes: 展開後の合計サイズの上限(バイト)。
//     MaxEntryBytes: 1エントリの展開後サイズの上限(バイト)
//   ]
//   処理: [Default で既定値(TrainingModPackLoader.DefaultMax* 定数)を返す。値は1以上である必要がある]
//   補足: [既定値は利用者の判断で変更できる。変更は定数だけで行う]
// }
public sealed record ModImportLimits(int MaxEntries, long MaxTotalBytes, long MaxEntryBytes)
{
    // {
    //   責務: [Default: 既定の取込上限を返す]
    //   戻り値: [エントリ数10000件、合計4GiB、1エントリ2GiBの上限]
    // }
    public static ModImportLimits Default { get; } =
        new(TrainingModPackLoader.DefaultMaxEntries, TrainingModPackLoader.DefaultMaxTotalBytes, TrainingModPackLoader.DefaultMaxEntryBytes);

    // {
    //   責務: [Validate: 上限値が1以上であることを確かめる]
    //   処理: [1つでも1未満があれば ArgumentOutOfRangeException を投げる]
    // }
    public void Validate()
    {
        if (MaxEntries < 1) throw new ArgumentOutOfRangeException(nameof(MaxEntries), "エントリ数の上限は1以上にしてください。");
        if (MaxTotalBytes < 1) throw new ArgumentOutOfRangeException(nameof(MaxTotalBytes), "合計サイズの上限は1以上にしてください。");
        if (MaxEntryBytes < 1) throw new ArgumentOutOfRangeException(nameof(MaxEntryBytes), "1エントリの上限は1以上にしてください。");
    }
}

// {
//   責務: [TrainingModPackLoader の zip 取込部分。zip を Mod フォルダ配下の一時フォルダへ安全に展開し、検証後に本配置する]
//   処理: [
//     1: 中央ディレクトリを読み、シンボリックリンクのエントリを拒否する
//     2: 全エントリ名を検査し、絶対パス・ドライブ文字・「..」・区切り文字の混在を拒否する
//     3: エントリ数と宣言された展開サイズの合計が上限を超えるzipは展開せず拒否する
//     4: 一時フォルダ(<Modフォルダ>/.import-tmp/<guid>/extract)へ展開し、書き込み量を数えて上限を超えたら中断する。再解析点が無いことを確認する
//     5: Mod IDを決め、既存のフォルダ・読込済みのIDと衝突しないことを確認して移動する
//     6: 再読込で既存の検証経路に乗せ、結果を返す。途中で失敗したら一時フォルダを消し、本配置には何も残さない
//   ]
//   補足: [取込は手動配置と同じ検証規則を通る。コード付きModの有効化は行わない(利用者が後で明示的に有効化する)]
// }
public sealed partial class TrainingModPackLoader
{
    // 取込の既定上限。利用者の判断で変更できる(設計書 2.1 節)。
    public const int DefaultMaxEntries = 10000;
    public const long DefaultMaxTotalBytes = 4L * 1024 * 1024 * 1024;
    public const long DefaultMaxEntryBytes = 2L * 1024 * 1024 * 1024;

    private const string ImportTempDirName = ".import-tmp";
    private const int EndOfCentralDirectorySearchBytes = 22 + 65535;
    private const int MaxCentralDirectoryBytes = 16 * 1024 * 1024;
    private const uint EndOfCentralDirectorySignature = 0x06054b50;
    private const uint CentralDirectorySignature = 0x02014b50;
    private const uint UnixSymlinkMode = 0xA000;
    private const int CentralDirectoryFixedSize = 46;

    // {
    //   責務: [ImportZip: 既定の上限でzip形式の学習Modを安全に取り込む]
    //   引数: [zipPath: 取り込むzipファイルの絶対パス。Mod IDは内側の単一フォルダ名、無ければzipのファイル名(拡張子を除く)]
    //   戻り値: [取込の結果。受理時はModの読込結果、拒否時は日本語の理由]
    //   副作用: [ImportZip(zipPath, limits) と同じ。成功時は Modフォルダに配置し、失敗時は何も残さない]
    // }
    public TrainingModImportResult ImportZip(string zipPath) => ImportZip(zipPath, ModImportLimits.Default);

    // {
    //   責務: [ImportZip: zip形式の学習Modを安全に取り込み、上限を超えないことを確かめてからModフォルダへ配置して状態を返す]
    //   引数: [
    //     zipPath: 取り込むzipファイルの絶対パス。Mod IDは内側の単一フォルダ名、無ければzipのファイル名(拡張子を除く)。
    //     limits: エントリ数・展開後の合計サイズ・1エントリのサイズの上限(テストで小さい値を渡せる)
    //   ]
    //   処理: [
    //     1: zipが存在するか確認し、上限値を検査する
    //     2: シンボリックリンクを拒否し、全エントリ名を検査する
    //     3: 中央ディレクトリの宣言サイズで、エントリ数と合計・個別サイズの上限を確かめる
    //     4: 一時フォルダへ展開し、書き込み量を数えて超えたら中断する。再解析点を拒否する
    //     5: Mod IDの形式・既存との衝突を確認し、Modフォルダへ移動する
    //     6: Reloadで既存の検証経路に乗せ、そのModの読込結果を返す
    //     7: 成否に関わらず一時フォルダを消す
    //   ]
    //   戻り値: [取込の結果。受理時はModの読込結果、拒否時は日本語の理由]
    //   副作用: [成功時は Modフォルダに配置し、登録簿を再読込する。失敗時はModフォルダへ何も残さない]
    //   エラー: [不正なzip・危険なエントリ・上限超過・ID衝突は例外にせず Accepted=false と理由で返す。上限値が不正なら ArgumentOutOfRangeException]
    // }
    internal TrainingModImportResult ImportZip(string zipPath, ModImportLimits limits)
    {
        limits.Validate();
        if (!File.Exists(zipPath))
            return Rejected("zipファイルが見つかりません。");
        Directory.CreateDirectory(_root);
        var stageBase = Path.Combine(_root, ImportTempDirName, Guid.NewGuid().ToString("N"));
        try
        {
            return ImportZipCore(zipPath, stageBase, limits);
        }
        catch (ModImportRejectedException exception)
        {
            return Rejected(exception.Message);
        }
        catch (Exception exception) when (exception is InvalidDataException or IOException or UnauthorizedAccessException)
        {
            return Rejected($"zipの取り込みに失敗しました: {exception.Message}");
        }
        finally
        {
            CleanupStage(stageBase);
        }
    }

    // {
    //   責務: [ImportZipCore: 検査・展開・配置の本体。拒否は ModImportRejectedException で返す]
    //   引数: [zipPath: zipの絶対パス, stageBase: この取込専用の一時フォルダ, limits: 取込の上限]
    //   戻り値: [受理時の取込結果]
    //   副作用: [一時フォルダへ展開し、成功時のみ Modフォルダへ移動して Reload する]
    // }
    private TrainingModImportResult ImportZipCore(string zipPath, string stageBase, ModImportLimits limits)
    {
        RejectSymlinkEntries(zipPath);
        using var stream = File.OpenRead(zipPath);
        using var zip = new ZipArchive(stream, ZipArchiveMode.Read);
        if (zip.Entries.Count == 0)
            throw Reject("zipが空です。");
        RejectOversized(zip, limits);
        foreach (var entry in zip.Entries)
        {
            var unsafeReason = UnsafeEntryReason(entry.FullName);
            if (unsafeReason is not null)
                throw Reject($"{unsafeReason}: {entry.FullName}");
        }

        var extractRoot = Path.Combine(stageBase, "extract");
        Directory.CreateDirectory(extractRoot);
        ExtractInside(zip, extractRoot, limits);
        RejectReparsePoints(extractRoot);

        var (packId, packDir) = DecidePackLayout(zip, zipPath, extractRoot);
        if (!PackIdPattern().IsMatch(packId))
            throw Reject($"Mod IDの形式(publisher.name)ではありません: {packId}");
        // Linux など大文字小文字を区別するファイルシステムでも、Windows と同じく大文字小文字違いの同名を重複とみなす。
        if (_loaded.Keys.Any(k => string.Equals(k, packId, StringComparison.OrdinalIgnoreCase)) ||
            Directory.GetDirectories(_root).Any(d => string.Equals(Path.GetFileName(d), packId, StringComparison.OrdinalIgnoreCase)))
            throw Reject($"同じIDのModが既に配置されているため取り込めません: {packId}");

        Directory.Move(packDir, Path.Combine(_root, packId));
        var report = Reload().Single(x => x.PackId == packId);
        return new TrainingModImportResult(true, packId, string.Empty, report);
    }

    // {
    //   責務: [ExtractInside: zipの全エントリを展開先の内側へだけ書く]
    //   引数: [zip: 読込中のzip, extractRoot: 展開先の絶対パス, limits: 取込の上限]
    //   処理: [
    //     1: 各エントリの展開先の絶対パスが展開先の内側か確認する
    //     2: フォルダ・ファイルを書く。ファイルは書いた量を数え、1エントリ・合計の上限を超えたら中断する
    //   ]
    //   副作用: [extractRoot 配下にファイルとフォルダを作る]
    //   エラー: [展開先の外へ出るエントリ・上限超過は ModImportRejectedException]
    // }
    private static void ExtractInside(ZipArchive zip, string extractRoot, ModImportLimits limits)
    {
        var rootWithSeparator = Path.GetFullPath(extractRoot).TrimEnd(Path.DirectorySeparatorChar) + Path.DirectorySeparatorChar;
        long totalBytes = 0;
        foreach (var entry in zip.Entries)
        {
            var target = Path.GetFullPath(Path.Combine(extractRoot, entry.FullName.Replace('/', Path.DirectorySeparatorChar)));
            if (!target.StartsWith(rootWithSeparator, StringComparison.Ordinal))
                throw Reject($"展開先の外へ出るパスは取り込めません: {entry.FullName}");
            if (entry.FullName.EndsWith('/'))
            {
                Directory.CreateDirectory(target);
                continue;
            }
            Directory.CreateDirectory(Path.GetDirectoryName(target)!);
            using var source = entry.Open();
            using var destination = File.Create(target);
            CopyWithinLimit(source, destination, entry.FullName, limits, ref totalBytes);
        }
    }

    // {
    //   責務: [CopyWithinLimit: 1エントリを書き出しながら、1エントリと合計の書き込み量を数える]
    //   引数: [
    //     source: 読むエントリの中身、destination: 書く先のファイル、entryName: 拒否理由に示すエントリ名、
    //     limits: 上限、totalBytes: 取込全体のこれまでの書込量(ref。書いた分だけ増える)
    //   ]
    //   処理: [1: 読んだ量を足す 2: 1エントリの上限か合計の上限を超えたら中断する 3: 超えなければ書く]
    //   副作用: [destination へ書く。超過時は途中まで書いたファイルを含め、呼出し側の一時フォルダ削除で消す]
    //   エラー: [上限超過は ModImportRejectedException(宣言が偽りでも展開中に検出する)]
    // }
    internal static void CopyWithinLimit(
        Stream source, Stream destination, string entryName, ModImportLimits limits, ref long totalBytes)
    {
        var buffer = new byte[81920];
        long entryBytes = 0;
        int read;
        while ((read = source.Read(buffer, 0, buffer.Length)) > 0)
        {
            entryBytes += read;
            totalBytes += read;
            if (entryBytes > limits.MaxEntryBytes)
                throw Reject($"1つのファイルが展開サイズの上限({limits.MaxEntryBytes:N0}バイト)を超えるため取り込めません: {entryName}");
            if (totalBytes > limits.MaxTotalBytes)
                throw Reject($"展開後の合計サイズが上限({limits.MaxTotalBytes:N0}バイト)を超えるため取り込めません。");
            destination.Write(buffer, 0, read);
        }
    }

    // {
    //   責務: [RejectOversized: 中央ディレクトリの宣言サイズで、エントリ数と展開サイズの上限を超えるzipを展開前に拒否する]
    //   引数: [zip: 読込中のzip, limits: 取込の上限]
    //   処理: [1: エントリ数を確認する 2: 各エントリの宣言サイズを1エントリ上限と合計上限で確認する]
    //   エラー: [上限を超えるzipは ModImportRejectedException(展開はしない)]
    // }
    private static void RejectOversized(ZipArchive zip, ModImportLimits limits)
    {
        if (zip.Entries.Count > limits.MaxEntries)
            throw Reject($"エントリ数が上限({limits.MaxEntries:N0}件)を超えるため取り込めません: {zip.Entries.Count:N0}件");
        long declaredTotal = 0;
        foreach (var entry in zip.Entries)
        {
            if (entry.Length > limits.MaxEntryBytes)
                throw Reject($"1つのファイルが展開サイズの上限({limits.MaxEntryBytes:N0}バイト)を超えるため取り込めません: {entry.FullName}");
            declaredTotal += entry.Length;
            if (declaredTotal > limits.MaxTotalBytes)
                throw Reject($"展開後の合計サイズが上限({limits.MaxTotalBytes:N0}バイト)を超えるため取り込めません。");
        }
    }

    // {
    //   責務: [DecidePackLayout: 展開結果からMod IDと配置元フォルダを決める]
    //   引数: [zip: 読込中のzip, zipPath: zipの絶対パス, extractRoot: 展開先]
    //   処理: [
    //     1: 全エントリが単一の内側フォルダ配下なら、そのフォルダ名をIDとして配置元にする
    //     2: それ以外は zip のファイル名(拡張子を除く)をIDとし、展開先全体を配置元にする
    //   ]
    //   戻り値: [(Mod ID, 配置元フォルダの絶対パス)]
    // }
    private static (string PackId, string PackDir) DecidePackLayout(ZipArchive zip, string zipPath, string extractRoot)
    {
        var tops = zip.Entries.Select(x => x.FullName.Split('/')[0]).Distinct(StringComparer.Ordinal).ToList();
        if (tops.Count == 1 && zip.Entries.All(x => x.FullName.StartsWith(tops[0] + "/", StringComparison.Ordinal)))
            return (tops[0], Path.Combine(extractRoot, tops[0]));
        return (Path.GetFileNameWithoutExtension(zipPath), extractRoot);
    }

    // {
    //   責務: [UnsafeEntryReason: zipのエントリ名が安全か確認し、危険なら理由を返す]
    //   引数: [name: エントリ名(zip内の '/' 区切り)]
    //   戻り値: [危険な理由(日本語)。安全なら null]
    //   処理: [1: 空・区切り文字の混在・ドライブ文字を拒否 2: 絶対パスを拒否 3: 「..」と空・「.」の要素を拒否]
    // }
    private static string? UnsafeEntryReason(string name)
    {
        if (string.IsNullOrEmpty(name))
            return "空の名前のエントリは取り込めません";
        if (name.Contains('\\') || name.Contains(':'))
            return "区切り文字またはドライブ文字を含むパスは取り込めません";
        if (name.StartsWith('/'))
            return "絶対パスは取り込めません";
        var parts = name.TrimEnd('/').Split('/');
        if (parts.Any(p => p == ".."))
            return "親フォルダへの移動(..)を含むパスは取り込めません";
        if (parts.Any(p => p.Length == 0 || p == "."))
            return "不正なパスは取り込めません";
        return null;
    }

    // {
    //   責務: [RejectSymlinkEntries: 中央ディレクトリを読み、Unixのシンボリックリンク属性のエントリを拒否する]
    //   引数: [zipPath: zipの絶対パス]
    //   処理: [
    //     1: 末尾から終端レコード(EOCD)を探す 2: 中央ディレクトリの各エントリの外部属性の種類を見る
    //     3: 種類がシンボリックリンクなら拒否する。Zip64など読めない形式は拒否する
    //   ]
    //   エラー: [リンクを含む・形式を確認できないzipは ModImportRejectedException]
    // }
    private static void RejectSymlinkEntries(string zipPath)
    {
        using var stream = File.OpenRead(zipPath);
        var tailLength = (int)Math.Min(stream.Length, EndOfCentralDirectorySearchBytes);
        var tail = new byte[tailLength];
        stream.Seek(-tailLength, SeekOrigin.End);
        stream.ReadExactly(tail);
        var eocd = FindEndOfCentralDirectory(tail);
        if (eocd < 0)
            throw Reject("zipの終端レコードを確認できないため取り込めません。");

        var count = BitConverter.ToUInt16(tail, eocd + 10);
        var cdSize = BitConverter.ToUInt32(tail, eocd + 12);
        var cdOffset = BitConverter.ToUInt32(tail, eocd + 16);
        if (count == ushort.MaxValue || cdSize == uint.MaxValue || cdOffset == uint.MaxValue)
            throw Reject("Zip64形式のzipは取り込めません。");
        if (cdSize > MaxCentralDirectoryBytes || (long)cdOffset + cdSize > stream.Length)
            throw Reject("zipの中央ディレクトリが不正なため取り込めません。");

        var directory = new byte[cdSize];
        stream.Seek(cdOffset, SeekOrigin.Begin);
        stream.ReadExactly(directory);
        var position = 0;
        for (var i = 0; i < count; i++)
        {
            if (position + CentralDirectoryFixedSize > directory.Length ||
                BitConverter.ToUInt32(directory, position) != CentralDirectorySignature)
                throw Reject("zipの中央ディレクトリが不正なため取り込めません。");
            var attributes = BitConverter.ToUInt32(directory, position + 38);
            if (((attributes >> 16) & 0xF000) == UnixSymlinkMode)
                throw Reject("シンボリックリンクを含むzipは取り込めません。");
            var nameLength = BitConverter.ToUInt16(directory, position + 28);
            var extraLength = BitConverter.ToUInt16(directory, position + 30);
            var commentLength = BitConverter.ToUInt16(directory, position + 32);
            position += CentralDirectoryFixedSize + nameLength + extraLength + commentLength;
        }
    }

    // {
    //   責務: [FindEndOfCentralDirectory: 末尾の領域からEOCDの位置を探す]
    //   引数: [tail: zipの末尾の領域]
    //   戻り値: [EOCDの先頭位置。見つからなければ -1]
    // }
    private static int FindEndOfCentralDirectory(byte[] tail)
    {
        for (var i = tail.Length - 22; i >= 0; i--)
        {
            if (BitConverter.ToUInt32(tail, i) == EndOfCentralDirectorySignature)
                return i;
        }
        return -1;
    }

    // {
    //   責務: [RejectReparsePoints: 展開後に再解析点(リンク)が残っていないか確認する]
    //   引数: [extractRoot: 展開先]
    //   エラー: [再解析点があれば ModImportRejectedException]
    // }
    private static void RejectReparsePoints(string extractRoot)
    {
        foreach (var path in Directory.EnumerateFileSystemEntries(extractRoot, "*", SearchOption.AllDirectories))
        {
            if ((File.GetAttributes(path) & FileAttributes.ReparsePoint) != 0)
                throw Reject("リンクを含むため取り込めません。");
        }
    }

    // {
    //   責務: [CleanupStage: 取込専用の一時フォルダを消し、空になった共通の一時フォルダも消す]
    //   引数: [stageBase: この取込の一時フォルダ]
    //   副作用: [一時フォルダを削除する。配置済みのModフォルダには触れない]
    // }
    private void CleanupStage(string stageBase)
    {
        if (Directory.Exists(stageBase))
            Directory.Delete(stageBase, true);
        var tempRoot = Path.Combine(_root, ImportTempDirName);
        if (Directory.Exists(tempRoot) && !Directory.EnumerateFileSystemEntries(tempRoot).Any())
            Directory.Delete(tempRoot);
    }

    // {
    //   責務: [Rejected: 取込の拒否結果を作る]
    //   引数: [reason: 拒否理由(利用者に示す日本語)]
    //   戻り値: [Accepted が false の取込結果]
    // }
    private static TrainingModImportResult Rejected(string reason) => new(false, null, reason, null);

    // {
    //   責務: [Reject: 取込を拒否する例外を作る]
    //   引数: [reason: 拒否理由(日本語)]
    //   戻り値: [ModImportRejectedException]
    // }
    private static ModImportRejectedException Reject(string reason) => new(reason);

    // {
    //   責務: [ModImportRejectedException: 取込の途中で危険・不正を見つけたことを示す内部例外]
    //   フィールド: [Message: 拒否理由(日本語)]
    //   補足: [ImportZip で拒否結果へ変換する。外へ漏らさない]
    // }
    private sealed class ModImportRejectedException(string reason) : Exception(reason);
}

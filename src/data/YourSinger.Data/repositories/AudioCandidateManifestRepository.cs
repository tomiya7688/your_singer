using System.Diagnostics;
using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;

namespace YourSinger.Data.Repositories;

// {
//   "責務": "AudioCandidateManifestRepository: 元素材ごとの候補manifestを metadata/audio-candidates に保存・読込する",
//   "フィールド": []
// }
public sealed partial class AudioCandidateManifestRepository
{
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        WriteIndented = true,
        RespectNullableAnnotations = true,
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        Converters = { new JsonStringEnumConverter(JsonNamingPolicy.SnakeCaseLower) }
    };

    // {
    //   "責務": "SaveAsync: 他の保存と排他して記録全体を保存する",
    //   "処理": ["1: 排他を取る", "2: 一時ファイル経由で置き換える"],
    //   "引数": ["workspace: 作業領域", "manifest: 保存する内容", "cancellationToken: 中止指示"],
    //   "戻り値": [],
    //   "エラー": ["source_idがファイル名に使えない場合にArgumentExceptionを送出する"]
    // }
    public async Task SaveAsync(
        ProjectWorkspace workspace, AudioCandidateManifest manifest, CancellationToken cancellationToken = default)
    {
        var path = GetPath(workspace, manifest.SourceId);
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        using var guard = await AcquireGuardAsync(path, cancellationToken);
        await WriteAsync(path, manifest, cancellationToken);
    }

    // {
    //   "責務": "UpdateAsync: 読込から保存までを排他し、同時の追加が互いを消さないようにする",
    //   "処理": ["1: 排他を取る", "2: 現在の記録を渡して新しい内容を受け取る", "3: 保存する"],
    //   "引数": ["workspace: 作業領域", "sourceId: 元素材ID", "update: 現在の記録(未作成はnull)から保存内容を作る関数", "cancellationToken: 中止指示"],
    //   "戻り値": ["manifest: 保存した内容"],
    //   "エラー": ["別の素材の記録を返した場合にInvalidOperationExceptionを送出する"]
    // }
    public async Task<AudioCandidateManifest> UpdateAsync(
        ProjectWorkspace workspace, string sourceId, Func<AudioCandidateManifest?, AudioCandidateManifest> update,
        CancellationToken cancellationToken = default)
    {
        var path = GetPath(workspace, sourceId);
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        using var guard = await AcquireGuardAsync(path, cancellationToken);
        var manifest = update(await ReadAsync(path, sourceId, cancellationToken));
        if (manifest.SourceId != sourceId) throw new InvalidOperationException("別の元素材の記録は保存できません。");
        await WriteAsync(path, manifest, cancellationToken);
        return manifest;
    }

    // {
    //   "責務": "LoadAsync: 保存と排他して記録を読み込む。まだ無い旧プロジェクトは null を返す",
    //   "処理": ["1: 未作成なら排他ファイルも作らない", "2: 排他して読む"],
    //   "引数": ["workspace: 作業領域", "sourceId: 元素材ID", "cancellationToken: 中止指示"],
    //   "戻り値": ["manifest: 保存内容か null"],
    //   "エラー": ["壊れた内容、知らない版、別の素材の内容はInvalidDataExceptionを送出する"]
    // }
    public async Task<AudioCandidateManifest?> LoadAsync(
        ProjectWorkspace workspace, string sourceId, CancellationToken cancellationToken = default)
    {
        var path = GetPath(workspace, sourceId);
        if (!File.Exists(path)) return null;
        using var guard = await AcquireGuardAsync(path, cancellationToken);
        return await ReadAsync(path, sourceId, cancellationToken);
    }

    // {
    //   "責務": "ReadAsync: 排他中の呼出元に代わって記録を読み、版と元素材を確認する",
    //   "処理": ["1: ファイルが無ければ null", "2: 解析の失敗は内容の不正として扱う"],
    //   "引数": ["path: 記録の場所", "sourceId: 元素材ID", "cancellationToken: 中止指示"],
    //   "戻り値": ["manifest: 内容か null"],
    //   "エラー": ["内容が不正な場合InvalidDataExceptionを送出する"]
    // }
    private static async Task<AudioCandidateManifest?> ReadAsync(
        string path, string sourceId, CancellationToken cancellationToken)
    {
        if (!File.Exists(path)) return null;
        AudioCandidateManifest? manifest;
        try
        {
            await using var stream = File.OpenRead(path);
            manifest = await JsonSerializer.DeserializeAsync<AudioCandidateManifest>(stream, JsonOptions, cancellationToken);
        }
        catch (JsonException exception)
        {
            throw new InvalidDataException("候補音声の記録を解析できません。", exception);
        }

        // 一覧の要素のnullは型の注釈では拒否されないので、ここで確認する。
        if (manifest?.Candidates.Any(x => x is null) != false)
            throw new InvalidDataException("候補音声の記録に欠けた項目があります。");
        if (manifest.SchemaVersion != AudioCandidateManifest.CurrentSchemaVersion || manifest.SourceId != sourceId)
            throw new InvalidDataException("候補音声の記録の版か元素材が一致しません。");
        return manifest;
    }

    // {
    //   "責務": "WriteAsync: 一時ファイルへ書き切ってから置き換え、途中の内容を残さない",
    //   "処理": ["1: 固有名の一時ファイルへ保存する", "2: ディスクへ反映して置き換える", "3: 失敗時は一時ファイルを消す"],
    //   "引数": ["path: 保存先", "manifest: 内容", "cancellationToken: 中止指示"],
    //   "戻り値": []
    // }
    private static async Task WriteAsync(string path, AudioCandidateManifest manifest, CancellationToken cancellationToken)
    {
        var temporaryPath = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        try
        {
            await using (var stream = new FileStream(temporaryPath, FileMode.CreateNew, FileAccess.Write, FileShare.None))
            {
                await JsonSerializer.SerializeAsync(stream, manifest, JsonOptions, cancellationToken);
                await stream.FlushAsync(cancellationToken);
                stream.Flush(flushToDisk: true);
            }

            cancellationToken.ThrowIfCancellationRequested();
            File.Move(temporaryPath, path, overwrite: true);
        }
        finally
        {
            if (File.Exists(temporaryPath)) File.Delete(temporaryPath);
        }
    }

    // {
    //   "責務": "AcquireGuardAsync: ロック競合だけを期限付きで待ち、読込と保存を排他する",
    //   "処理": ["1: .lockファイルを共有なしで開く", "2: 5秒まで再試行する"],
    //   "引数": ["path: 記録の場所", "cancellationToken: 中止指示"],
    //   "戻り値": ["guard: 閉じると解放される排他"],
    //   "エラー": ["期限を超えた場合IOExceptionを送出する"]
    // }
    private static async Task<FileStream> AcquireGuardAsync(string path, CancellationToken cancellationToken)
    {
        var elapsed = Stopwatch.StartNew();
        while (true)
        {
            cancellationToken.ThrowIfCancellationRequested();
            try { return new FileStream(path + ".lock", FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None); }
            catch (IOException exception) when (IsLockConflict(exception))
            {
                if (elapsed.Elapsed >= TimeSpan.FromSeconds(5))
                    throw new IOException("候補音声の記録の処理が続いています。終了してからやり直してください。", exception);
                await Task.Delay(50, cancellationToken);
            }
        }
    }

    // {
    //   "責務": "IsLockConflict: WindowsとLinuxの共有違反だけを待機対象にする",
    //   "処理": ["1: OSごとのエラー番号を比べる"],
    //   "引数": ["exception: 開くときの失敗"],
    //   "戻り値": ["conflict: 共有違反なら真"]
    // }
    private static bool IsLockConflict(IOException exception) =>
        OperatingSystem.IsWindows() ? (exception.HResult & 0xffff) is 32 or 33 :
        OperatingSystem.IsLinux() && (exception.HResult == 11 || exception.HResult == unchecked((int)0x80070020));

    // {
    //   "責務": "GetPath: 元素材IDを検査して記録の場所を決める",
    //   "処理": ["1: 使える文字だけのIDを受け付ける"],
    //   "引数": ["workspace: 作業領域", "sourceId: 元素材ID"],
    //   "戻り値": ["path: 記録の場所"],
    //   "エラー": ["使えないIDはArgumentExceptionを送出する"]
    // }
    private static string GetPath(ProjectWorkspace workspace, string sourceId) =>
        SourceIdPattern().IsMatch(sourceId)
            ? Path.Combine(workspace.MetadataPath, "audio-candidates", sourceId + ".json")
            : throw new ArgumentException("source_idは英数字、アンダースコア、ハイフンで構成してください。", nameof(sourceId));

    [GeneratedRegex(@"\A[A-Za-z0-9][A-Za-z0-9_-]{0,127}\z")]
    private static partial Regex SourceIdPattern();
}

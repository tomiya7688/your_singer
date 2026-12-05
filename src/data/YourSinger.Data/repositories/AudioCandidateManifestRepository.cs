using System.Text.Json;
using System.Text.Json.Serialization;
using System.Text.RegularExpressions;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;

namespace YourSinger.Data.Repositories;

// {
//   責務: [AudioCandidateManifestRepository: 元素材ごとの候補manifestを metadata/audio-candidates に保存・読込する]
//   フィールド: []
// }
public sealed partial class AudioCandidateManifestRepository
{
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        WriteIndented = true,
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        Converters = { new JsonStringEnumConverter(JsonNamingPolicy.SnakeCaseLower) }
    };

    // {
    //   責務: [SaveAsync: 一時ファイルへ書き切ってから置き換え、途中の内容を残さない]
    //   処理: [1: 固有名の一時ファイルへ保存する 2: ディスクへ反映して置き換える 3: 失敗時は一時ファイルを消す]
    //   引数: [workspace: 作業領域, manifest: 保存する内容, cancellationToken: 中止指示]
    //   戻り値: []
    //   エラー: [source_idがファイル名に使えない場合にArgumentExceptionを送出する]
    // }
    public async Task SaveAsync(
        ProjectWorkspace workspace, AudioCandidateManifest manifest, CancellationToken cancellationToken = default)
    {
        var path = GetPath(workspace, manifest.SourceId);
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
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
    //   責務: [LoadAsync: 候補manifestを読み込む。まだ無い旧プロジェクトは null を返す]
    //   処理: [1: 版と元素材IDを確認する]
    //   引数: [workspace: 作業領域, sourceId: 元素材ID, cancellationToken: 中止指示]
    //   戻り値: [manifest: 保存内容か null]
    //   エラー: [知らない版や別の素材の内容はInvalidDataExceptionを送出する]
    // }
    public async Task<AudioCandidateManifest?> LoadAsync(
        ProjectWorkspace workspace, string sourceId, CancellationToken cancellationToken = default)
    {
        var path = GetPath(workspace, sourceId);
        if (!File.Exists(path)) return null;
        await using var stream = File.OpenRead(path);
        var manifest = await JsonSerializer.DeserializeAsync<AudioCandidateManifest>(stream, JsonOptions, cancellationToken);
        if (manifest is null || manifest.SchemaVersion != AudioCandidateManifest.CurrentSchemaVersion || manifest.SourceId != sourceId)
            throw new InvalidDataException("候補音声の記録の版か元素材が一致しません。");
        return manifest;
    }

    private static string GetPath(ProjectWorkspace workspace, string sourceId) =>
        SourceIdPattern().IsMatch(sourceId)
            ? Path.Combine(workspace.MetadataPath, "audio-candidates", sourceId + ".json")
            : throw new ArgumentException("source_idは英数字、アンダースコア、ハイフンで構成してください。", nameof(sourceId));

    [GeneratedRegex(@"\A[A-Za-z0-9][A-Za-z0-9_-]{0,127}\z")]
    private static partial Regex SourceIdPattern();
}

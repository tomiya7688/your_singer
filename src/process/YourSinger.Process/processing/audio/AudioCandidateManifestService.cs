using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using YourSinger.Data.Models;

namespace YourSinger.Process.Processing.Audio;

// {
//   責務: [AudioCandidateManifestService: 音声候補manifestの読込・原子的保存・検証・時刻変換・決定的な候補IDを扱う]
//   処理: [1: 保存前に検証し、一時ファイル経由で置換する 2: 検証は候補ごとに理由を返す 3: 候補IDは入力から決まる値だけで作る]
//   補足: [成果物の存在・hash・パスの範囲を確認する。音声の内容そのものの妥当性(歌唱か等)は扱わない]
// }
public static class AudioCandidateManifestService
{
    private static readonly JsonSerializerOptions Options = new()
    {
        WriteIndented = true,
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
    };

    // {
    //   責務: [DeriveCandidateId: 親・方法・モデル・設定から候補IDを決める。保存順や表示順に依存しない]
    //   引数: [sourceId: 元素材ID, parentSha256: 親音声のhash(無ければnull), method: 生成方法, modelVersion: モデルの版(無ければnull), settingsHash: 設定のhash]
    //   戻り値: [candidateId: "c-"とhash先頭16桁]
    // }
    public static string DeriveCandidateId(string sourceId, string? parentSha256, string method, string? modelVersion, string settingsHash)
    {
        var canonical = string.Join("|", sourceId, parentSha256 ?? "none", method, modelVersion ?? "none", settingsHash);
        var digest = SHA256.HashData(Encoding.UTF8.GetBytes(canonical));
        return "c-" + Convert.ToHexStringLower(digest)[..16];
    }

    // {
    //   責務: [TryLoad: manifestを読む。ファイルが無い旧プロジェクトはnullを返す]
    //   引数: [path: manifestのパス]
    //   戻り値: [manifest: 読めた内容。無ければnull]
    //   エラー: [JSONとして不正な場合は例外(黙って空扱いにしない)]
    // }
    public static async Task<AudioCandidateManifest?> TryLoadAsync(string path, CancellationToken cancellationToken = default)
    {
        if (!File.Exists(path)) return null;
        await using var stream = File.OpenRead(path);
        return await JsonSerializer.DeserializeAsync<AudioCandidateManifest>(stream, Options, cancellationToken)
            ?? throw new InvalidDataException("音声候補manifestが空です。");
    }

    // {
    //   責務: [SaveAsync: 検証を通した内容を一時ファイルへ書き、置換して保存する]
    //   引数: [path: 保存先, manifest: 内容, workspaceRoot: 相対パスの基準]
    //   エラー: [検証に失敗した場合は保存せず例外。既存ファイルは壊さない]
    // }
    public static async Task SaveAsync(string path, AudioCandidateManifest manifest, string workspaceRoot, CancellationToken cancellationToken = default)
    {
        var reasons = Validate(manifest, workspaceRoot);
        if (reasons.Count > 0)
            throw new InvalidDataException("音声候補manifestを保存できません: " + string.Join(" / ", reasons.SelectMany(x => x.Value).Take(5)));
        Directory.CreateDirectory(Path.GetDirectoryName(Path.GetFullPath(path))!);
        var temp = path + ".tmp";
        await using (var stream = File.Create(temp))
            await JsonSerializer.SerializeAsync(stream, manifest, Options, cancellationToken);
        File.Move(temp, path, overwrite: true);
    }

    // {
    //   責務: [Validate: 候補ごとに無効の理由を返す。空なら全候補が有効]
    //   引数: [manifest: 検証する内容, workspaceRoot: 音声パスの基準]
    //   戻り値: [reasons: 候補IDから理由の一覧(日本語)]
    //   処理: [一意性・親の存在・パスの範囲・ファイル存在・hash一致・時間変換の正当性・基準音声を確認する]
    // }
    public static IReadOnlyDictionary<string, IReadOnlyList<string>> Validate(AudioCandidateManifest manifest, string workspaceRoot)
    {
        var result = new Dictionary<string, IReadOnlyList<string>>();
        var reasons = new Dictionary<string, List<string>>();
        var ids = manifest.Candidates.Select(x => x.CandidateId).ToList();
        var known = new HashSet<string>(ids, StringComparer.Ordinal);

        if (manifest.CanonicalAudio.SampleRate <= 0)
            Report(reasons, "(canonical)", "基準音声のサンプルレートが不正です。");
        foreach (var duplicated in ids.GroupBy(x => x, StringComparer.Ordinal).Where(g => g.Count() > 1))
            Report(reasons, duplicated.Key, "候補IDが重複しています。");

        foreach (var candidate in manifest.Candidates)
        {
            var id = candidate.CandidateId;
            if (candidate.ParentCandidateId is { } parent && (parent == id || !known.Contains(parent)))
                Report(reasons, id, "親候補が存在しないか、自分自身を指しています。");
            if (candidate.SampleRate <= 0)
                Report(reasons, id, "サンプルレートが不正です。");
            var t = candidate.TimeTransform;
            if (t.ScaleNum <= 0 || t.ScaleDen <= 0)
                Report(reasons, id, "時間変換の倍率が正の値ではありません(時刻が逆転します)。");
            if (!IsContained(workspaceRoot, candidate.AudioPath))
            {
                Report(reasons, id, "音声パスがワークスペースの外を指しています。");
                continue;
            }
            var full = Path.GetFullPath(candidate.AudioPath, Path.GetFullPath(workspaceRoot));
            if (!File.Exists(full))
            {
                Report(reasons, id, "音声ファイルがありません。");
                continue;
            }
            if (!string.Equals(Sha256Of(full), candidate.AudioSha256, StringComparison.OrdinalIgnoreCase))
                Report(reasons, id, "音声ファイルのhashが一致しません(改変または取り違えの可能性)。");
        }

        // 用途ごとの判定を、候補の状態と照合する。無効な候補を採用先にすることを防ぐ。
        var byId = manifest.Candidates
            .GroupBy(x => x.CandidateId, StringComparer.Ordinal)
            .ToDictionary(g => g.Key, g => g.First(), StringComparer.Ordinal);
        foreach (var candidate in manifest.Candidates)
        {
            if (candidate.Status is not ("valid" or "invalid"))
                Report(reasons, candidate.CandidateId, "候補の状態が不正です(valid/invalidのみ許可します)。");
        }
        foreach (var (taskName, decision) in manifest.TaskDecisions)
        {
            var key = "(task:" + taskName + ")";
            if (!known.Contains(decision.CandidateId))
                Report(reasons, key, "タスクの選択先の候補が存在しません。");
            if (decision.Decision is not ("supported" or "needs_comparison" or "unknown"))
                Report(reasons, key, "判定の値が不正です(supported/needs_comparison/unknownのみ許可します)。");
            // 採用・比較待ちの判定は、有効な候補だけを指せる。unknownは無効候補を指すことを許す。
            if (decision.Decision != "unknown" && byId.TryGetValue(decision.CandidateId, out var chosen) && chosen.Status == "invalid")
                Report(reasons, key, "無効な候補は採用できません。");
            if (decision.SecondBestCandidateId is { } second && (second == decision.CandidateId || !known.Contains(second)))
                Report(reasons, key, "第2候補が採用候補と同じか存在しません。");
            foreach (var alternative in decision.AlternativeCandidateIds)
            {
                if (alternative == decision.CandidateId || !known.Contains(alternative))
                    Report(reasons, key, "代替候補が存在しないか、採用候補と同じです。");
            }
        }

        foreach (var (key, value) in reasons) result[key] = value;
        return result;
    }

    // {
    //   責務: [MapToCanonicalSample: 候補のサンプル位置を基準音声の位置へ変換する]
    //   引数: [candidate: 変換元の候補, candidateSample: 候補側のサンプル位置]
    //   戻り値: [canonicalSample: 基準音声側のサンプル位置(四捨五入)]
    //   エラー: [倍率が正でない場合は例外]
    // }
    public static long MapToCanonicalSample(AudioCandidate candidate, long candidateSample)
    {
        var t = candidate.TimeTransform;
        if (t.ScaleNum <= 0 || t.ScaleDen <= 0)
            throw new InvalidOperationException("時間変換の倍率が正ではありません。");
        var scaled = (decimal)candidateSample * t.ScaleNum / t.ScaleDen;
        return (long)Math.Round(scaled, MidpointRounding.AwayFromZero) + t.OffsetSamples;
    }

    // {
    //   責務: [Report: 候補ごとの理由を追加する]
    //   引数: [reasons: 集計先, key: 候補ID等, message: 理由]
    // }
    private static void Report(Dictionary<string, List<string>> reasons, string key, string message)
    {
        if (!reasons.TryGetValue(key, out var list)) reasons[key] = list = [];
        list.Add(message);
    }

    // {
    //   責務: [IsContained: 相対パスが基準ディレクトリの内側にあるかを判定する]
    //   引数: [root: 基準, relative: 相対パス]
    //   戻り値: [contained: 範囲内ならtrue]
    // }
    private static bool IsContained(string root, string relative)
    {
        if (string.IsNullOrWhiteSpace(relative) || Path.IsPathRooted(relative) || relative.Contains(':') ||
            relative.Split('/', '\\').Contains(".."))
            return false;
        var rootFull = Path.GetFullPath(root);
        var prefix = rootFull.EndsWith(Path.DirectorySeparatorChar) ? rootFull : rootFull + Path.DirectorySeparatorChar;
        return Path.GetFullPath(relative, rootFull).StartsWith(prefix, StringComparison.OrdinalIgnoreCase);
    }

    // {
    //   責務: [Sha256Of: ファイルのSHA-256を16進小文字で返す]
    //   引数: [path: 対象ファイル]
    // }
    private static string Sha256Of(string path)
    {
        using var stream = File.OpenRead(path);
        return Convert.ToHexStringLower(SHA256.HashData(stream));
    }
}

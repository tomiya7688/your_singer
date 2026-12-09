using System.Security.Cryptography;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;

namespace YourSinger.Process.Processing.Audio.Candidates;

// {
//   "責務": "AudioCandidateValidator: 候補の実体・来歴・時間対応を照合し、無効な候補に理由を付ける",
//   "フィールド": []
// }
public sealed class AudioCandidateValidator
{
    // {
    //   "責務": "ValidateAsync: 全候補を検証し、結果を状態と理由に反映した一覧を返す",
    //   "処理": ["1: 基準音声を照合する", "2: 候補ごとの理由を集める", "3: 無効な親を持つ候補も無効にする", "4: 記録と音声は書き換えない"],
    //   "引数": ["workspace: 作業領域", "manifest: 検証対象", "cancellationToken: 中止指示"],
    //   "戻り値": ["candidates: 状態と理由を設定した候補"]
    // }
    public async Task<IReadOnlyList<AudioCandidate>> ValidateAsync(
        ProjectWorkspace workspace, AudioCandidateManifest manifest, CancellationToken cancellationToken = default)
    {
        var byId = manifest.Candidates.GroupBy(x => x.CandidateId).ToDictionary(x => x.Key, x => x.ToArray());
        var reasons = new Dictionary<AudioCandidate, List<string>>(ReferenceEqualityComparer.Instance);
        var canonicalValid = await IsCanonicalValidAsync(workspace, manifest, cancellationToken);
        foreach (var candidate in manifest.Candidates)
        {
            var found = await CheckFileAsync(workspace, candidate, cancellationToken);
            if (byId[candidate.CandidateId].Length > 1) found.Add("duplicate_id");
            if (candidate.CandidateId != AudioCandidateIdentity.CreateId(manifest.SourceId, manifest.SourceSha256, candidate))
                found.Add("id_mismatch");
            if (!canonicalValid) found.Add("canonical_invalid");
            CheckRevision(candidate, found);
            CheckLineage(manifest, candidate, byId, found);
            if (HasParentCycle(candidate, byId)) found.Add("parent_cycle");
            if (AreVocalsLost(workspace, candidate, byId)) found.Add("digital_silence");
            reasons[candidate] = found;
        }

        // 親が無効なら子の来歴も信頼できないので、変化が無くなるまで伝える。
        for (var changed = true; changed;)
        {
            changed = false;
            foreach (var (candidate, found) in reasons)
            {
                if (found.Count > 0 || candidate.ParentCandidateId is not { } parentId) continue;
                if (reasons.All(x => x.Key.CandidateId != parentId || x.Value.Count == 0)) continue;
                found.Add("parent_invalid");
                changed = true;
            }
        }

        return manifest.Candidates.Select(x => x with
        {
            Status = reasons[x].Count == 0 ? CandidateStatus.Valid : CandidateStatus.Invalid,
            InvalidReasons = reasons[x]
        }).ToArray();
    }

    private static async Task<List<string>> CheckFileAsync(
        ProjectWorkspace workspace, AudioCandidate candidate, CancellationToken cancellationToken)
    {
        var (path, pathReason) = WorkspacePathGuard.TryResolve(workspace, candidate.AudioPath);
        if (path is null) return [pathReason!];
        var (header, headerReason) = WavHeader.TryRead(path);
        if (header is null) return [headerReason!];
        var found = new List<string>();
        if (header.SampleRate != candidate.SampleRate || header.Channels != candidate.Channels || header.Frames != candidate.Frames)
            found.Add("header_mismatch");
        var hash = await HashFileAsync(path, cancellationToken);
        if (hash is null) found.Add("unreadable");
        else if (hash != candidate.AudioSha256) found.Add("hash_mismatch");
        return found;
    }

    // {
    //   "責務": "AreVocalsLost: 音のある親から分離した候補が完全な無音になっていないか調べる",
    //   "処理": ["1: 分離候補だけを対象にする", "2: 候補が完全な無音で親に音がある場合を消失とする"],
    //   "引数": ["workspace: 作業領域", "candidate: 対象", "byId: IDごとの候補"],
    //   "戻り値": ["lost: 消失していれば真"]
    // }
    private static bool AreVocalsLost(
        ProjectWorkspace workspace, AudioCandidate candidate, IReadOnlyDictionary<string, AudioCandidate[]> byId)
    {
        if (candidate.Method != "vocal_separation" || candidate.ParentCandidateId is not { } parentId ||
            !byId.TryGetValue(parentId, out var parents)) return false;
        var (path, _) = WorkspacePathGuard.TryResolve(workspace, candidate.AudioPath);
        var (parentPath, _) = WorkspacePathGuard.TryResolve(workspace, parents[0].AudioPath);
        return path is not null && parentPath is not null &&
            WavHeader.IsDigitalSilence(path) == true && WavHeader.IsDigitalSilence(parentPath) == false;
    }

    // {
    //   "責務": "IsCanonicalValidAsync: 時刻の基準になる音声が記録どおりか確認する",
    //   "処理": ["1: 作業領域内か確認する", "2: ヘッダとhashを照合する"],
    //   "引数": ["workspace: 作業領域", "manifest: 基準音声を持つ記録", "cancellationToken: 中止指示"],
    //   "戻り値": ["valid: 一致すれば真"]
    // }
    private static async Task<bool> IsCanonicalValidAsync(
        ProjectWorkspace workspace, AudioCandidateManifest manifest, CancellationToken cancellationToken)
    {
        var canonical = manifest.CanonicalAudio;
        var (path, _) = WorkspacePathGuard.TryResolve(workspace, canonical.Path);
        if (path is null || WavHeader.TryRead(path).Header is not { } header) return false;
        return header.SampleRate == canonical.SampleRate && header.Frames == canonical.Frames &&
            await HashFileAsync(path, cancellationToken) == manifest.SourceSha256;
    }

    // {
    //   "責務": "HashFileAsync: ファイル内容のSHA-256を小文字16進で返す",
    //   "処理": ["1: ストリームで読んでhashを取る"],
    //   "引数": ["path: 対象ファイル", "cancellationToken: 中止指示"],
    //   "戻り値": ["hash: 16進文字列。読めない場合は null"]
    // }
    private static async Task<string?> HashFileAsync(string path, CancellationToken cancellationToken)
    {
        try
        {
            await using var stream = File.OpenRead(path);
            return Convert.ToHexStringLower(await SHA256.HashDataAsync(stream, cancellationToken));
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException)
        {
            return null;
        }
    }

    // {
    //   "責務": "CheckRevision: モデル版の記録状態と値が矛盾しないか確認する",
    //   "処理": ["1: 状態ごとに必要な値と空であるべき値を比べる"],
    //   "引数": ["candidate: 対象", "found: 理由の追加先"],
    //   "戻り値": []
    // }
    private static void CheckRevision(AudioCandidate candidate, List<string> found)
    {
        var consistent = candidate.RevisionStatus switch
        {
            ModelRevisionStatus.Recorded => candidate.ModelId is { Length: > 0 } && candidate.ModelRevision is { Length: > 0 },
            ModelRevisionStatus.LegacyUnknown => candidate.ModelRevision is null,
            ModelRevisionStatus.NotApplicable => candidate.ModelId is null && candidate.ModelRevision is null,
            _ => false
        };
        if (!consistent) found.Add("revision_status_mismatch");
    }

    // {
    //   "責務": "HasParentCycle: 親をたどって同じ候補へ戻るか調べる",
    //   "処理": ["1: 訪れたIDを記録しながら親をたどる"],
    //   "引数": ["candidate: 起点", "byId: IDごとの候補"],
    //   "戻り値": ["cycle: 循環していれば真"]
    // }
    private static bool HasParentCycle(AudioCandidate candidate, IReadOnlyDictionary<string, AudioCandidate[]> byId)
    {
        var visited = new HashSet<string> { candidate.CandidateId };
        for (var parentId = candidate.ParentCandidateId;
             parentId is not null && byId.TryGetValue(parentId, out var parents);
             parentId = parents[0].ParentCandidateId)
        {
            if (!visited.Add(parentId)) return true;
        }

        return false;
    }

    // {
    //   "責務": "CheckLineage: 時間対応と親子の範囲が矛盾しないか確認する",
    //   "処理": ["1: 比が周波数と一致するか見る", "2: 親がある場合は親hashと範囲を比べる", "3: 親が無い場合は基準音声全体と比べる"],
    //   "引数": ["manifest: 基準音声を持つ記録", "candidate: 対象", "byId: IDごとの候補", "found: 理由の追加先"],
    //   "戻り値": []
    // }
    private static void CheckLineage(
        AudioCandidateManifest manifest, AudioCandidate candidate,
        IReadOnlyDictionary<string, AudioCandidate[]> byId, List<string> found)
    {
        var canonical = manifest.CanonicalAudio;
        var transform = candidate.TimeTransform;
        if (transform.OffsetSamples < 0 || candidate.SampleRate <= 0 || canonical.SampleRate <= 0 ||
            transform != AudioCandidateIdentity.CreateTransform(canonical.SampleRate, candidate.SampleRate, transform.OffsetSamples))
        {
            found.Add("time_transform_mismatch");
            return;
        }

        if (candidate.ParentCandidateId is null)
        {
            if (candidate.ParentAudioSha256 is { } declared && declared != manifest.SourceSha256)
                found.Add("parent_hash_mismatch");
            CheckSpan(candidate, 0, canonical.Frames, found);
            return;
        }

        if (!byId.TryGetValue(candidate.ParentCandidateId, out var parents))
        {
            found.Add("parent_missing");
            return;
        }

        var parent = parents[0];
        if (candidate.ParentAudioSha256 != parent.AudioSha256) found.Add("parent_hash_mismatch");
        if (parent.TimeTransform.ScaleDen <= 0) return;
        CheckSpan(candidate, parent.TimeTransform.OffsetSamples,
            AudioCandidateIdentity.ToCanonicalSample(parent.TimeTransform, parent.Frames), found);
    }

    // {
    //   "責務": "CheckSpan: 候補の時間範囲が親の範囲と合うか確認する",
    //   "処理": ["1: 候補の両端を基準標本位置へ戻す", "2: 全区間なら両端の一致、一部なら内包を要求する"],
    //   "引数": ["candidate: 対象", "parentStart: 親の開始位置", "parentEnd: 親の終了位置", "found: 理由の追加先"],
    //   "戻り値": []
    // }
    private static void CheckSpan(AudioCandidate candidate, double parentStart, double parentEnd, List<string> found)
    {
        double start = candidate.TimeTransform.OffsetSamples;
        var end = AudioCandidateIdentity.ToCanonicalSample(candidate.TimeTransform, candidate.Frames);
        // 周波数変換の端数は、基準と候補のそれぞれ1標本まで認める。
        var tolerance = 1 + (double)candidate.TimeTransform.ScaleNum / candidate.TimeTransform.ScaleDen;
        var inside = start >= parentStart - tolerance && end <= parentEnd + tolerance;
        var full = Math.Abs(start - parentStart) <= tolerance && Math.Abs(end - parentEnd) <= tolerance;
        if (candidate.Coverage == CandidateCoverage.Full ? !full : !inside) found.Add("time_range_mismatch");
    }
}

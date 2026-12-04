using System.Security.Cryptography;
using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Data.Repositories;
using YourSinger.Process.Processing.Ml.Bridge;

namespace YourSinger.Process.Processing.Dataset.Completion;

public sealed partial class PhonemeSupplementService
{
    public const string GeneratorVersion = "speaker-phoneme-candidate-3";
    public const string LegacyGeneratorVersion = "speaker-phoneme-candidate-1";
    public const string RawPhoneGeneratorVersion = "speaker-phoneme-candidate-2";
    // 観測入力に変更がない限り旧候補を失効させないため、指紋版は固定する。
    private const string ObservationFingerprintVersion = LegacyGeneratorVersion;
    private static readonly SemaphoreSlim SelectionLock = new(1, 1);
    private static readonly JsonSerializerOptions Json = new()
    {
        WriteIndented = true,
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower
    };
    private readonly Func<string, object, CancellationToken, Task<JsonElement>> _send;

    public PhonemeSupplementService(Func<string, object, CancellationToken, Task<JsonElement>>? send = null) =>
        _send = send ?? ((command, payload, token) => new MlWorkerClient().SendAsync(command, payload, token));

    public async Task<PhonemeSupplementRuntimeStatus> CheckRuntimeAsync(
        bool fullVerify = false,
        CancellationToken cancellationToken = default)
    {
        var response = await _send("phoneme_supplement_preflight", new
        {
            resources_root = Path.Combine(
                AppContext.BaseDirectory,
                "workers",
                "models",
                "phoneme-supplement"),
            full_verify = fullVerify
        }, cancellationToken);

        return response.Deserialize<PhonemeSupplementRuntimeStatus>(Json)
            ?? throw new InvalidDataException("音素補完runtimeの確認結果がありません。");
    }

    public static IEnumerable<UniversalVoiceSegment> References(UniversalVoiceDatasetRecord dataset, string speakerId) =>
        dataset.Segments.Where(x => x.SpeakerId == speakerId && x.ContentType == SegmentContentType.Speech &&
            x.AsrConfidence >= 0.65 && x.AlignmentConfidence >= 0.65);

    // {
    //   責務: [ObservedPhoneCounts: 話者の信頼できる実録音の音素回数を数える。低品質な発音や生成候補は算入しない]
    //   処理: [1: 参照可能な会話区間を選ぶ 2: 信頼度0.65以上の音素を数える]
    //   引数: [dataset: 自動補正前の観測データ, speakerId: 話者, mergeDevoiced: 無声化母音 I/U を i/u にまとめる。旧版候補の再検証だけ false]
    //   戻り値: [音素ごとの回数]
    // }
    public static Dictionary<string, int> ObservedPhoneCounts(
        UniversalVoiceDatasetRecord dataset, string speakerId, bool mergeDevoiced = true) =>
        References(dataset, speakerId)
            .Where(x => !x.SourceId.StartsWith("generated:", StringComparison.Ordinal))
            .SelectMany(x => x.Phonemes)
            .Where(x => x.Confidence >= 0.65 && !string.IsNullOrWhiteSpace(x.Phoneme))
            .GroupBy(x => mergeDevoiced ? DevoicedVowel.Normalize(x.Phoneme) : x.Phoneme, StringComparer.Ordinal)
            .OrderBy(x => x.Key, StringComparer.Ordinal)
            .ToDictionary(x => x.Key, x => x.Count(), StringComparer.Ordinal);

    public static string ObservationFingerprint(UniversalVoiceDatasetRecord dataset, string speakerId) =>
        Convert.ToHexStringLower(SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(new
        {
            version = ObservationFingerprintVersion,
            dataset.SchemaVersion,
            dataset.StageVersion,
            speakerId,
            segments = References(dataset, speakerId).OrderBy(x => x.SegmentId, StringComparer.Ordinal).ToArray()
        })));

    public async Task<PhonemeSupplementCandidate> GenerateAsync(ProjectWorkspace workspace, string speakerId,
        string referenceSegmentId, string modelDirectory, string modelSpeaker, string text,
        CancellationToken cancellationToken = default)
    {
        cancellationToken.ThrowIfCancellationRequested();
        if (string.IsNullOrWhiteSpace(text) || text.Length > 120 || text.IndexOfAny(['\r', '\n', '|']) >= 0)
            throw new ArgumentException("生成する文章は改行を含まない120文字以内にしてください。", nameof(text));
        var snapshot = await LoadSnapshotAsync(workspace, cancellationToken);
        var source = References(snapshot, speakerId).SingleOrDefault(x => x.SegmentId == referenceSegmentId)
            ?? throw new InvalidOperationException("参照用の会話区間がありません。手動除外・話者・信頼度を確認してください。");
        var fingerprint = ObservationFingerprint(snapshot, speakerId);
        var observedCounts = ObservedPhoneCounts(snapshot, speakerId);
        var referencePath = Path.GetFullPath(source.AudioPath, workspace.RootPath);
        var referenceHash = await HashAsync(referencePath, cancellationToken);
        var id = Guid.NewGuid().ToString("N");
        var relativeAudio = $"features/phoneme-supplements/{id}/candidate.wav";
        var directory = Path.Combine(workspace.RootPath, "features", "phoneme-supplements", id);
        Directory.CreateDirectory(directory);
        try
        {
            var response = await _send("generate_phoneme_candidate", new
            {
                text,
                model_speaker = modelSpeaker,
                model_directory = Path.GetFullPath(modelDirectory),
                reference_audio_path = referencePath,
                output_path = Path.Combine(directory, "candidate.wav"),
                observed_phonemes = observedCounts.Keys.Order(StringComparer.Ordinal).ToArray(),
                observed_phoneme_counts = observedCounts,
                resources_root = Path.Combine(AppContext.BaseDirectory, "workers", "models", "phoneme-supplement")
            }, cancellationToken);
            var verification = response.Deserialize<PhonemeSupplementVerification>(Json)
                ?? throw new InvalidDataException("補完候補の検証結果がありません。");
            if (referenceHash != verification.ReferenceSha256 ||
                referenceHash != await HashAsync(referencePath, cancellationToken) ||
                verification.AudioSha256 != await HashAsync(Path.Combine(directory, "candidate.wav"), cancellationToken) ||
                fingerprint != ObservationFingerprint(await LoadSnapshotAsync(workspace, cancellationToken), speakerId))
                throw new InvalidDataException("補完処理中に入力が変わりました。候補は採用しません。");
            var candidate = new PhonemeSupplementCandidate
            {
                CandidateId = id,
                SpeakerId = speakerId,
                ReferenceSegmentId = referenceSegmentId,
                ModelDirectory = Path.GetFullPath(modelDirectory),
                ModelSpeaker = modelSpeaker,
                Text = text,
                ObservationFingerprint = fingerprint,
                AudioPath = relativeAudio,
                Verification = verification
            };
            await WriteAsync(Path.Combine(directory, "candidate.json"), candidate, cancellationToken);
            return candidate;
        }
        catch
        {
            Directory.Delete(directory, recursive: true);
            throw;
        }
    }

    public async Task<PhonemeSupplementCandidate> LoadAsync(ProjectWorkspace workspace, string candidateId,
        CancellationToken cancellationToken = default)
    {
        if (!Guid.TryParseExact(candidateId, "N", out _)) throw new InvalidDataException("補完候補のIDが不正です。");
        var path = Path.Combine(workspace.RootPath, "features", "phoneme-supplements", candidateId, "candidate.json");
        await using var stream = File.OpenRead(path);
        var value = await JsonSerializer.DeserializeAsync<PhonemeSupplementCandidate>(stream, Json, cancellationToken)
            ?? throw new InvalidDataException("補完候補の保存データが空です。");
        if (value.CandidateId != candidateId || value.AudioPath != $"features/phoneme-supplements/{candidateId}/candidate.wav")
            throw new InvalidDataException("補完候補の保存先が一致しません。");
        return value;
    }

    public async Task<IReadOnlyList<PhonemeSupplementCandidate>> ListAsync(ProjectWorkspace workspace,
        CancellationToken cancellationToken = default)
    {
        var directory = Path.Combine(workspace.RootPath, "features", "phoneme-supplements");
        var result = new List<PhonemeSupplementCandidate>();
        if (!Directory.Exists(directory)) return result;
        foreach (var path in Directory.EnumerateDirectories(directory).Order(StringComparer.Ordinal))
        {
            cancellationToken.ThrowIfCancellationRequested();
            if (File.Exists(Path.Combine(path, "candidate.json")))
                result.Add(await LoadAsync(workspace, Path.GetFileName(path), cancellationToken));
        }
        return result;
    }

    public async Task SetAcceptedAsync(ProjectWorkspace workspace, string candidateId, bool accepted,
        CancellationToken cancellationToken = default)
    {
        await SelectionLock.WaitAsync(cancellationToken);
        try
        {
            var candidate = await LoadAsync(workspace, candidateId, cancellationToken);
            var selection = await LoadSelectionAsync(workspace, cancellationToken);
            if (accepted)
            {
                await ValidateAsync(workspace, await LoadSnapshotAsync(workspace, cancellationToken), candidate, cancellationToken);
                selection.CandidateBySpeaker[candidate.SpeakerId] = candidateId;
            }
            else if (selection.CandidateBySpeaker.GetValueOrDefault(candidate.SpeakerId) == candidateId)
                selection.CandidateBySpeaker.Remove(candidate.SpeakerId);
            await WriteAsync(SelectionPath(workspace), selection, cancellationToken);
        }
        finally { SelectionLock.Release(); }
    }

    // {
    //   "責務": "AppendAcceptedAsync: 採用済みの補完候補を再検証し、学習用の投影へ追加する",
    //   "処理": ["採用候補をすべて補正前の観測データで再検証する", "生成区間と補正記録を投影へ追加する"],
    //   "引数": ["workspace: プロジェクト", "dataset: 追加先の投影(補正済みのことがある)", "observed: dataset と同じ版の補正前データ(手動の編集と除外は適用)", "cancellationToken: 中断"],
    //   "戻り値": ["records: 追加した区間の補正記録"],
    //   "エラー": ["候補が検証条件を満たさない、または観測データが変わった場合は例外"]
    // }
    public async Task<IReadOnlyList<CorrectionRecord>> AppendAcceptedAsync(ProjectWorkspace workspace,
        UniversalVoiceDatasetRecord dataset, UniversalVoiceDatasetRecord observed,
        CancellationToken cancellationToken = default)
    {
        var selection = await LoadSelectionAsync(workspace, cancellationToken);
        var result = new List<CorrectionRecord>();
        // すべて検証した後に投影へ追加する。生成音声を次の候補の観測根拠にしない。
        var candidates = new List<PhonemeSupplementCandidate>();
        foreach (var (speaker, id) in selection.CandidateBySpeaker.OrderBy(x => x.Key, StringComparer.Ordinal))
        {
            var candidate = await LoadAsync(workspace, id, cancellationToken);
            if (candidate.SpeakerId != speaker) throw new InvalidDataException("補完候補の話者が一致しません。");
            await ValidateAsync(workspace, observed, candidate, cancellationToken);
            candidates.Add(candidate);
        }
        foreach (var candidate in candidates)
        {
            var segmentId = "generated_" + candidate.CandidateId;
            if (dataset.Segments.Any(x => x.SegmentId == segmentId)) throw new InvalidDataException("生成区間IDが重複しています。");
            var generated = new UniversalVoiceSegment
            {
                SegmentId = segmentId,
                SourceId = "generated:" + candidate.CandidateId,
                SpeakerId = candidate.SpeakerId,
                ContentType = SegmentContentType.Speech,
                AudioPath = candidate.AudioPath,
                CacheKey = candidate.Verification.AudioSha256,
                Transcript = candidate.Text
                // 音素の時刻・観測ASR信頼度・F0を捏造しない。トーク前処理が本文から音素を作る。
            };
            dataset.Segments.Add(generated);
            // 他の観測音素からの推定結果は生成区間の学習用投影にだけ保持する。
            // 検証された補助対象音素だけを使い、生成済み区間から推定し直さない。
            var assistedPhonemes = candidate.Verification.MissingPhonemes
                .Concat(candidate.Verification.WeakObservedPhonemes)
                .Distinct(StringComparer.Ordinal)
                .ToArray();
            result.Add(SpeakerFeatureEstimator.Apply(
                dataset, generated, assistedPhonemes, candidate.Verification.SpeakerSimilarity));
            result.Add(new CorrectionRecord
            {
                SegmentId = segmentId,
                SpeakerId = candidate.SpeakerId,
                State = CorrectionState.Estimated,
                Method = GeneratorVersion,
                ApplicationStatus = CorrectionApplicationStatus.Applied,
                InputFingerprint = candidate.ObservationFingerprint,
                ResultFeaturePath = candidate.AudioPath,
                CorrectedValue = candidate.Verification.AudioSha256,
                Reason = "機械検証を通過し、利用者が採用した生成会話です。対象は未録音または少数観測の音素ですが、元録音の音素回数には加算しません。"
            });
        }
        return result;
    }

    private static Task<UniversalVoiceDatasetRecord> LoadSnapshotAsync(ProjectWorkspace workspace, CancellationToken token) =>
        new TrainingDatasetSnapshotService(new UniversalVoiceDatasetRepository()).LoadAsync(workspace, token);
    private static string SelectionPath(ProjectWorkspace workspace) => Path.Combine(workspace.MetadataPath, "phoneme-supplements.json");
    private static async Task<PhonemeSupplementSelection> LoadSelectionAsync(ProjectWorkspace workspace, CancellationToken token)
    {
        if (!File.Exists(SelectionPath(workspace))) return new();
        await using var stream = File.OpenRead(SelectionPath(workspace));
        return await JsonSerializer.DeserializeAsync<PhonemeSupplementSelection>(stream, Json, token)
            ?? throw new InvalidDataException("補完候補の選択データが不正です。");
    }
    private static async Task<string> HashAsync(string path, CancellationToken token)
    {
        await using var stream = File.OpenRead(path);
        return Convert.ToHexStringLower(await SHA256.HashDataAsync(stream, token));
    }
    private static async Task WriteAsync<T>(string path, T value, CancellationToken token)
    {
        var temporary = path + "." + Guid.NewGuid().ToString("N") + ".tmp";
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        try
        {
            await using (var stream = File.Create(temporary))
                await JsonSerializer.SerializeAsync(stream, value, Json, token);
            token.ThrowIfCancellationRequested();
            File.Move(temporary, path, overwrite: true);
        }
        finally { if (File.Exists(temporary)) File.Delete(temporary); }
    }
}

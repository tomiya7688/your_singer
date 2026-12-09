using YourSinger.Data.Models;
using YourSinger.Data.Processing;

namespace YourSinger.Process.Processing.Dataset.Completion;

// 採用時と学習用投影の読み取り時に行う、保存済み候補の再検証。
public sealed partial class PhonemeSupplementService
{
    private static async Task ValidateAsync(ProjectWorkspace workspace, UniversalVoiceDatasetRecord snapshot,
        PhonemeSupplementCandidate candidate, CancellationToken token)
    {
        var v = candidate.Verification;
        var legacy = v.GeneratorVersion == LegacyGeneratorVersion;
        // 版1・2は無声化母音を別の音素として記録した。保存済み候補は当時の規則のまま再検証する。
        var rawPhones = legacy || v.GeneratorVersion == RawPhoneGeneratorVersion;
        string Basis(string phone) => rawPhones ? phone : DevoicedVowel.Normalize(phone);
        if ((!rawPhones && v.GeneratorVersion != GeneratorVersion) || !v.MachinePassed || v.Reasons is null ||
            v.Reasons.Count != 0 || v.ExpectedPhonemes is null || v.RecognizedPhonemes is null ||
            v.MissingPhonemes is null || v.WeakObservedPhonemes is null ||
            v.ExpectedPhonemes.Count == 0 ||
            !v.ExpectedPhonemes.Select(Basis).SequenceEqual(v.RecognizedPhonemes.Select(Basis), StringComparer.Ordinal) ||
            (v.MissingPhonemes.Count == 0 && v.WeakObservedPhonemes.Count == 0) ||
            (legacy && v.WeakObservedPhonemes.Count != 0) ||
            !double.IsFinite(v.AsrAvgLogprob) || v.AsrAvgLogprob < -0.50 || v.AsrAvgLogprob > 0 ||
            !InRange(v.SpeakerSimilarity, 0.80, 1) || !InRange(v.NoSpeechProbability, 0, 0.20) ||
            !InRange(v.DurationSec, 2, 14) || !InRange(v.Rms, 0.008, 1) ||
            !InRange(v.ClippingRatio, 0, 0.001) || !InRange(v.SilenceRatio, 0, 0.60) ||
            !IsHash(v.ModelFingerprint) || !IsHash(v.ReferenceSha256) || !IsHash(v.AudioSha256))
            throw new InvalidDataException("この補完候補は検証条件を満たしません。学習には採用できません。");
        // 候補JSONの分類を信用せず、採用する時点で原観測から不足/少数を再計算する。
        // 旧版は未観測音素だけを扱ったため、その候補の採用可能性も維持する。
        var counts = ObservedPhoneCounts(snapshot, candidate.SpeakerId, mergeDevoiced: !rawPhones);
        var expectedPhones = v.ExpectedPhonemes.Select(Basis).Distinct(StringComparer.Ordinal).ToArray();
        var realMissing = expectedPhones.Where(x => !counts.TryGetValue(x, out var count) || count == 0)
            .Order(StringComparer.Ordinal).ToArray();
        var realWeak = expectedPhones.Where(x => counts.TryGetValue(x, out var count) &&
                count > 0 && count < PhonemeCoverageDiagnosticService.LowCountThreshold)
            .Order(StringComparer.Ordinal).ToArray();
        if (!v.MissingPhonemes.Order(StringComparer.Ordinal).SequenceEqual(realMissing, StringComparer.Ordinal) ||
            (!legacy && !v.WeakObservedPhonemes.Order(StringComparer.Ordinal).SequenceEqual(realWeak, StringComparer.Ordinal)))
            throw new InvalidDataException("補完候補の未録音・少数観測音素が、録音データの集計と一致しません。");
        if (candidate.ObservationFingerprint != ObservationFingerprint(snapshot, candidate.SpeakerId))
            throw new InvalidOperationException("観測データや手動編集が変わっています。補完候補を作り直すか、採用を解除してください。");
        var reference = References(snapshot, candidate.SpeakerId).SingleOrDefault(x => x.SegmentId == candidate.ReferenceSegmentId)
            ?? throw new InvalidDataException("補完の参照区間がありません。");
        if (await HashAsync(Path.GetFullPath(reference.AudioPath, workspace.RootPath), token) != v.ReferenceSha256 ||
            await HashAsync(Path.Combine(workspace.RootPath, candidate.AudioPath), token) != v.AudioSha256)
            throw new InvalidDataException("参照音声または補完音声が変更・破損しています。");
    }

    private static bool InRange(double x, double min, double max) => double.IsFinite(x) && x >= min && x <= max;
    private static bool IsHash(string? x) => x is { Length: 64 } && x.All(c => c is >= '0' and <= '9' or >= 'a' and <= 'f');
}

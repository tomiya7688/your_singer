using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Data.Repositories;
using YourSinger.Process.Processing.Dataset.Completion;

namespace YourSinger.Process.Processing.Dataset;

public sealed class AutoCorrectionService
{
    public const string StageVersion = "v1-08.7";
    private readonly UniversalVoiceDatasetRepository _datasetRepository;
    private readonly AutoCorrectionRepository _correctionRepository;
    private readonly TranscriptCorrectionService _transcriptCorrection;

    public AutoCorrectionService(
        UniversalVoiceDatasetRepository datasetRepository,
        AutoCorrectionRepository correctionRepository,
        TranscriptCorrectionService? transcriptCorrection = null)
    {
        _datasetRepository = datasetRepository;
        _correctionRepository = correctionRepository;
        _transcriptCorrection = transcriptCorrection ?? new TranscriptCorrectionService();
    }

    // {
    //   "責務": "BuildAsync: 学習データに自動補正と採用済みの補完候補を適用した投影を作る",
    //   "処理": ["手動編集を適用したデータを読み、補正前の複製を残す", "補正を適用し、複製を基準に補完候補を再検証して追加する", "指紋を作り補正記録を保存する"],
    //   "引数": ["workspace: プロジェクト", "enabled: 自動補正の有効指定(null は保存済み設定)", "cancellationToken: 中断"],
    //   "戻り値": ["view: 補正後の区間、補正記録、指紋"],
    //   "副作用": ["補正設定と補正記録を保存する"]
    // }
    public async Task<CorrectedDatasetView> BuildAsync(ProjectWorkspace workspace, bool? enabled = null,
        CancellationToken cancellationToken = default)
    {
        var dataset = await new TrainingDatasetSnapshotService(_datasetRepository).LoadAsync(workspace, cancellationToken);
        var (settings, _) = await _correctionRepository.LoadAsync(workspace, cancellationToken);
        if (enabled.HasValue) settings.Enabled = enabled.Value;
        settings.StageVersion = StageVersion;
        // 以降の補正は dataset を書き換える。補完候補を投影と同じ版の補正前データで再検証するため、ここで複製する。
        var observed = JsonSerializer.Deserialize<UniversalVoiceDatasetRecord>(JsonSerializer.SerializeToUtf8Bytes(dataset))
            ?? throw new InvalidDataException("学習データを複製できませんでした。");
        if (settings.Enabled) PitchGapInterpolator.ValidateSettings(settings.PitchCompletion);
        var corrections = settings.Enabled ? BuildCorrections(dataset) : BuildObservedOnly(dataset);
        var rejected = corrections.Where(x => x.State == CorrectionState.Rejected && x.ApplicationStatus == CorrectionApplicationStatus.Applied)
            .Select(x => x.SegmentId).ToHashSet(StringComparer.Ordinal);
        if (settings.Enabled)
            corrections.AddRange(await _transcriptCorrection.ApplyAsync(workspace, dataset, cancellationToken));
        if (settings.Enabled && settings.PitchCompletion.Enabled)
        {
            var completer = new PitchFeatureCompletionService();
            foreach (var segment in dataset.Segments.Where(x => !rejected.Contains(x.SegmentId)))
                corrections.AddRange(await completer.ApplyAsync(workspace, segment, settings.PitchCompletion, cancellationToken));
        }
        // 生成はここでは行わない。利用者が採用した検証済み会話だけを学習用の投影へ追加する。
        if (settings.Enabled)
            corrections.AddRange(await new PhonemeSupplementService().AppendAcceptedAsync(workspace, dataset, observed, cancellationToken));
        var fingerprint = TrainingDatasetSnapshotService.CreateFingerprint(dataset, settings.Enabled, corrections, settings.PitchCompletion);
        await _correctionRepository.SaveAsync(workspace, settings, corrections, cancellationToken);
        return new CorrectedDatasetView
        {
            CorrectionEnabled = settings.Enabled,
            Segments = dataset.Segments.Where(x => !rejected.Contains(x.SegmentId)).OrderBy(x => x.SegmentId, StringComparer.Ordinal).ToList(),
            AppliedCorrections = corrections,
            Fingerprint = fingerprint
        };
    }

    private static List<CorrectionRecord> BuildObservedOnly(UniversalVoiceDatasetRecord dataset) => dataset.Segments.Select(x => new CorrectionRecord
    {
        SegmentId = x.SegmentId,
        SpeakerId = x.SpeakerId,
        State = CorrectionState.Observed,
        Method = "observed-only",
        ApplicationStatus = CorrectionApplicationStatus.NotRequired,
        Confidence = 1,
        Reason = "自動補完・補正OFF。手動の編集と除外は維持します。"
    }).ToList();

    private static List<CorrectionRecord> BuildCorrections(UniversalVoiceDatasetRecord dataset)
    {
        var result = new List<CorrectionRecord>();
        foreach (var segment in dataset.Segments)
        {
            // 未校正・未計測の信頼度(0を含む)は低信頼と判定せず、実測値だけで判定する。
            var measured = new List<double>(2);
            if (segment.IsAsrConfidenceMeasured()) measured.Add(segment.AsrConfidence);
            if (segment.IsAlignmentConfidenceMeasured()) measured.Add(segment.AlignmentConfidence);
            // 測定値0は有用な情報が無い失敗として除外する。0より大きく0.35未満は低品質でも有用な情報が残り得るため、除外せず重みを下げて保持する(#9)。
            var rejected = measured.Any(x => x <= 0.0);
            var weak = measured.Any(x => x < 0.65);
            result.Add(new CorrectionRecord
            {
                SegmentId = segment.SegmentId,
                SpeakerId = segment.SpeakerId,
                State = rejected ? CorrectionState.Rejected : weak ? CorrectionState.WeakObserved : CorrectionState.Observed,
                Method = rejected ? "confidence-outlier-rejection" : weak ? "low-confidence-retained" : "observed",
                ApplicationStatus = rejected ? CorrectionApplicationStatus.Applied : CorrectionApplicationStatus.NotRequired,
                Confidence = measured.Count > 0 ? measured.Min() : 0,
                Reason = rejected ? "文字起こしまたは音素時刻の信頼度が0のため、有用な情報が無いと判断し学習対象から除外しました。"
                    : weak ? "測定済みの信頼度が低いため、除外せず重みを下げて保持します。"
                    : measured.Count == 0 ? "信頼度は未校正・未計測のため判定せず、観測データを保持します。"
                    : "観測データを保持します。"
            });
        }
        var rejectedIds = result.Where(x => x.State == CorrectionState.Rejected).Select(x => x.SegmentId).ToHashSet(StringComparer.Ordinal);
        // 観測音素の不足は、生成候補を採用しても観測済みに書き換えない。
        foreach (var group in dataset.Segments.Where(x => !rejectedIds.Contains(x.SegmentId) && x.SpeakerId is not null)
                     .GroupBy(x => x.SpeakerId!, StringComparer.Ordinal).OrderBy(x => x.Key, StringComparer.Ordinal))
        {
            var observed = group.SelectMany(x => x.Phonemes).Select(x => x.Phoneme).ToHashSet(StringComparer.Ordinal);
            foreach (var phone in JapaneseCoverageCatalog.CorePhonemes.Where(x => !observed.Contains(x)).Order(StringComparer.Ordinal))
                result.Add(new CorrectionRecord
                {
                    SegmentId = "__dataset__",
                    SpeakerId = group.Key,
                    Phoneme = phone,
                    State = CorrectionState.Estimated,
                    Method = "missing-phoneme-generation",
                    ApplicationStatus = CorrectionApplicationStatus.Deferred,
                    Reason = "この話者に未観測の音素です。生成データの採用記録は観測とは別に保持します。"
                });
        }
        foreach (var segment in dataset.Segments.Where(x => !rejectedIds.Contains(x.SegmentId)))
            foreach (var phone in segment.Phonemes.Where(x => x.Confidence < 0.35).Select(x => x.Phoneme).Distinct(StringComparer.Ordinal))
                result.Add(new CorrectionRecord
                {
                    SegmentId = segment.SegmentId,
                    SpeakerId = segment.SpeakerId,
                    Phoneme = phone,
                    State = CorrectionState.WeakObserved,
                    Method = "phoneme-label-review",
                    ApplicationStatus = CorrectionApplicationStatus.Deferred,
                    OriginalValue = phone,
                    Reason = "音素ラベルは低信頼です。自動で修正したことにはせず、元のラベルを保持します。"
                });
        return result;
    }
}

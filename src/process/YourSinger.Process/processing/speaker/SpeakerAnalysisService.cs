using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Data.Repositories;
using YourSinger.Process.Processing.Ml.Bridge;

namespace YourSinger.Process.Processing.Speaker;

public sealed class SpeakerAnalysisService
{
    public const string StageVersion = "v1-03.1";

    private readonly MlWorkerClient _worker;
    private readonly AudioPreprocessingRepository _preprocessingRepository;
    private readonly SpeakerAnalysisRepository _speakerRepository;

    public SpeakerAnalysisService(
        MlWorkerClient worker,
        AudioPreprocessingRepository preprocessingRepository,
        SpeakerAnalysisRepository speakerRepository)
    {
        _worker = worker;
        _preprocessingRepository = preprocessingRepository;
        _speakerRepository = speakerRepository;
    }

    public async Task<SpeakerAnalysisRecord> AnalyzeProjectAsync(
        ProjectWorkspace workspace,
        IEnumerable<SourceRecord> sources,
        CancellationToken cancellationToken = default)
    {
        var segmentInputs = new List<object>();

        foreach (var source in sources)
        {
            var preprocessing = await _preprocessingRepository.LoadAsync(
                workspace,
                source.SourceId,
                cancellationToken);

            if (preprocessing is null || preprocessing.ErrorMessage is not null)
            {
                continue;
            }

            foreach (var segment in preprocessing.Segments)
            {
                segmentInputs.Add(new
                {
                    segment_id = segment.SegmentId,
                    audio_path = Path.Combine(workspace.RootPath, segment.AudioPath),
                    duration_sec = segment.EndSec - segment.StartSec
                });
            }
        }

        // 手動の区間除外と同一話者指定を、前回の保存結果からworkerへ渡して再クラスタでも反映させる。
        var previousRecord = await _speakerRepository.LoadAsync(workspace, cancellationToken);
        var manualOverrides = BuildManualOverrides(previousRecord);

        var result = await _worker.SendAsync(
            "analyze_speakers",
            new
            {
                stage_version = StageVersion,
                segments = segmentInputs,
                manual_overrides = manualOverrides
            },
            cancellationToken);

        var record = JsonSerializer.Deserialize<SpeakerAnalysisRecord>(
            result.GetRawText(),
            new JsonSerializerOptions
            {
                PropertyNameCaseInsensitive = true,
                PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower
            }) ?? throw new InvalidDataException("話者解析結果を読み取れませんでした。");

        // 再解析で手動の話者統合・区間除外が消えないように、前回の保存結果から戻す。
        record = SpeakerManualOverridePolicy.Apply(previousRecord, record);

        await _speakerRepository.SaveAsync(workspace, record, cancellationToken);
        return record;
    }

    // {
    //   責務: [BuildManualOverrides: 前回の保存結果からworkerへ渡す手動指定を組み立てる]
    //   処理: [除外区間IDと、統合記録の区間ID群(2件以上)を同一話者群として返す]
    //   引数: [previous: 前回の話者解析結果。無ければnull]
    //   戻り値: [excluded_segment_idsとsame_speaker_groupsを持つ匿名オブジェクト。手動指定が無ければnull]
    //   副作用: [なし]
    // }
    internal static object? BuildManualOverrides(SpeakerAnalysisRecord? previous)
    {
        if (previous is null)
            return null;
        var groups = previous.MergeHistory
            .Where(m => m.MergedSegmentIds.Count >= 2)
            .Select(m => m.MergedSegmentIds)
            .ToList();
        if (previous.ExcludedSegmentIds.Count == 0 && groups.Count == 0)
            return null;
        return new
        {
            excluded_segment_ids = previous.ExcludedSegmentIds.Order(StringComparer.Ordinal).ToList(),
            same_speaker_groups = groups
        };
    }
}

using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Speaker;

namespace YourSinger.Process.Tests;

// 再解析で手動の話者統合・区間除外が消えず、旧schemaの話者記録も既定値で読めることを確認する(合成データのみ)。
public sealed class SpeakerManualOverridePolicyTests
{
    private static CancellationToken Token => TestProject.Token;

    private static SpeakerSegmentAssignment Row(string segmentId, string speakerId, double duration) => new()
    {
        SegmentId = segmentId,
        SpeakerId = speakerId,
        DurationSec = duration,
        Confidence = 0.8
    };

    private static SpeakerAnalysisRecord Record(params SpeakerSegmentAssignment[] rows)
    {
        var record = new SpeakerAnalysisRecord { StageVersion = "test" };
        record.Assignments.AddRange(rows);
        foreach (var speakerId in rows.Select(x => x.SpeakerId).Distinct(StringComparer.Ordinal))
            record.Speakers.Add(new SpeakerRecord { SpeakerId = speakerId, DisplayName = speakerId });
        return record;
    }

    // {
    //   責務: [MergePersistsAcrossReclustering: 手動統合した区間が再解析で割れても同じ話者にまとまる]
    //   処理: [1: 前回の統合結果を作る, 2: 再解析で区間が別の話者に割れた結果を作る, 3: 適用後に統合区間が同じ話者で、無関係の区間は別のままであることを確認する]
    //   エラー: [適用の結果が期待と違えばテストを失敗させる]
    // }
    [Fact]
    public void MergePersistsAcrossReclustering()
    {
        var previous = Record(Row("s1", "spk_01", 2), Row("s2", "spk_01", 3), Row("s3", "spk_01", 4), Row("s4", "spk_02", 5));
        previous.MergeHistory.Add(new SpeakerMergeRecord
        {
            TargetSpeakerId = "spk_01",
            SourceSpeakerIds = ["spk_02"],
            MergedSegmentIds = ["s1", "s2", "s3"]
        });
        var fresh = Record(Row("s1", "spk_01", 2), Row("s2", "spk_02", 3), Row("s3", "spk_02", 4), Row("s4", "spk_03", 5));

        var result = SpeakerManualOverridePolicy.Apply(previous, fresh);

        var group = result.Assignments.Where(x => x.SegmentId is "s1" or "s2" or "s3").Select(x => x.SpeakerId).Distinct().ToArray();
        Assert.Single(group);
        Assert.NotEqual(group[0], result.Assignments.Single(x => x.SegmentId == "s4").SpeakerId);
        Assert.Single(result.MergeHistory);
        Assert.Equal(["s1", "s2", "s3"], result.MergeHistory[0].MergedSegmentIds.Order(StringComparer.Ordinal));
        // 統合後の合計時間は区間長の和になる(s1+s2+s3 = 9秒)。
        Assert.Equal(9, result.Speakers.Single(x => x.SpeakerId == group[0]).TotalDurationSec);
    }

    // {
    //   責務: [ExclusionPersistsAndLowersUsableDuration: 前回の除外区間を再解析後も外し、使用可能時間から引く]
    //   処理: [1: 除外済みの前回結果を作る, 2: 同じ区間を含む再解析結果を作る, 3: 除外が残り使用可能時間が減ることを確認する]
    //   エラー: [除外が消えていれば失敗させる]
    // }
    [Fact]
    public void ExclusionPersistsAndLowersUsableDuration()
    {
        var previous = Record(Row("a", "spk_01", 2), Row("b", "spk_01", 3));
        previous.ExcludedSegmentIds.Add("b");
        var fresh = Record(Row("a", "spk_01", 2), Row("b", "spk_01", 3));

        var result = SpeakerManualOverridePolicy.Apply(previous, fresh);

        Assert.Contains("b", result.ExcludedSegmentIds);
        var speaker = Assert.Single(result.Speakers);
        Assert.Equal(5, speaker.TotalDurationSec);
        Assert.Equal(2, speaker.UsableDurationSec);
    }

    [Fact]
    public void WithoutPreviousRecordFreshResultIsReturnedUnchanged()
    {
        var fresh = Record(Row("a", "spk_01", 2));
        fresh.ReviewCandidates.Add(new SpeakerReviewCandidate { SegmentId = "x", Reasons = ["overlap_suspected"] });

        var result = SpeakerManualOverridePolicy.Apply(null, fresh);

        Assert.Same(fresh, result);
        Assert.Equal("x", Assert.Single(result.ReviewCandidates).SegmentId);
    }

    // {
    //   責務: [LegacyMergeWithoutSegmentIdsUsesPreviousAssignments: 区間IDを持たない旧統合記録は前回の割当から統合区間を求める]
    //   処理: [1: 旧形式の統合記録を作る, 2: 再解析で区間が割れた結果を作る, 3: 前回の割当に基づき同じ話者へまとまることを確認する]
    //   エラー: [統合されなければ失敗させる]
    // }
    [Fact]
    public void LegacyMergeWithoutSegmentIdsUsesPreviousAssignments()
    {
        var previous = Record(Row("p", "spk_01", 1), Row("q", "spk_01", 1));
        previous.MergeHistory.Add(new SpeakerMergeRecord { TargetSpeakerId = "spk_01", SourceSpeakerIds = ["spk_02"] });
        var fresh = Record(Row("p", "spk_01", 1), Row("q", "spk_02", 1));

        var result = SpeakerManualOverridePolicy.Apply(previous, fresh);

        Assert.Equal(result.Assignments[0].SpeakerId, result.Assignments[1].SpeakerId);
        Assert.Single(result.Speakers);
    }

    // {
    //   責務: [OldSchemaRecordReadsWithDefaults: 新フィールドの無い旧話者解析JSONを既定値で読めることを確認する]
    //   処理: [1: 旧形式のJSONを用意する, 2: 保存時と同じ設定で読む, 3: スコアの意味の既定値と空の候補を確認する]
    //   エラー: [読めなければ失敗させる]
    // }
    [Fact]
    public void OldSchemaRecordReadsWithDefaults()
    {
        const string json = """
            {
              "stage_version": "v1-03.1",
              "speakers": [{"speaker_id": "spk_01", "display_name": "話者 1", "total_duration_sec": 4, "usable_duration_sec": 4}],
              "assignments": [{"segment_id": "a", "speaker_id": "spk_01", "confidence": 0.9}],
              "merge_history": [],
              "excluded_segment_ids": []
            }
            """;

        var record = JsonSerializer.Deserialize<SpeakerAnalysisRecord>(json, new JsonSerializerOptions
        {
            PropertyNameCaseInsensitive = true,
            PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower
        })!;

        var assignment = Assert.Single(record.Assignments);
        Assert.Equal("cosine_similarity_clamped", assignment.ScoreKind);
        Assert.Equal("uncalibrated", assignment.CalibrationStatus);
        Assert.Null(assignment.ClusterMargin);
        Assert.Empty(record.ReviewCandidates);
    }

    [Fact]
    public async Task MergeSpeakersAsyncRecordsMergedSegmentIds()
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("long", duration: 10),
            p.Segment("short", "spk_b", duration: 2, source: "src_b"));

        await new SpeakerOverrideService(p.Speakers).MergeSpeakersAsync(p.Workspace, "spk_a", ["spk_b"], Token);

        var saved = (await p.Speakers.LoadAsync(p.Workspace, Token))!;
        var merge = Assert.Single(saved.MergeHistory);
        Assert.Equal(["long", "short"], merge.MergedSegmentIds.Order(StringComparer.Ordinal));
    }

    // {
    //   責務: [BuildManualOverrides_PassesExcludedAndMergedGroups: 前回の手動指定がworkerへ渡す形になり、無ければnullになる]
    //   処理: [除外1件と統合1件を持つ記録と、空の記録・nullを渡して結果を確認する]
    //   副作用: [なし]
    // }
    [Fact]
    public void BuildManualOverrides_PassesExcludedAndMergedGroups()
    {
        Assert.Null(SpeakerAnalysisService.BuildManualOverrides(null));
        Assert.Null(SpeakerAnalysisService.BuildManualOverrides(Record(Row("a", "spk_01", 1))));

        var previous = Record(Row("a", "spk_01", 1));
        previous.ExcludedSegmentIds.Add("x");
        previous.MergeHistory.Add(new SpeakerMergeRecord
        {
            TargetSpeakerId = "spk_01",
            SourceSpeakerIds = ["spk_02"],
            MergedSegmentIds = ["a", "b"]
        });
        var json = JsonSerializer.Serialize(SpeakerAnalysisService.BuildManualOverrides(previous));
        Assert.Contains("\"excluded_segment_ids\":[\"x\"]", json);
        Assert.Contains("\"same_speaker_groups\":[[\"a\",\"b\"]]", json);
    }

    // {
    //   責務: [WorkerMergeHistoryKeys_AreReadByRecord: workerが出す統合履歴のキーとencoder別scoreをSpeakerAnalysisRecordが読める]
    //   処理: [snake_caseのJSONを読み、統合先・区間ID・user_selected・model_scoresを確認する]
    //   副作用: [なし]
    // }
    [Fact]
    public void WorkerMergeHistoryKeys_AreReadByRecord()
    {
        const string json = """
            {"stage_version":"t","merge_history":[{"target_speaker_id":"spk_01","source_speaker_ids":["spk_02"],"merged_segment_ids":["a","b"],"kind":"user_same_speaker"}],
             "assignments":[{"segment_id":"a","speaker_id":"spk_01","user_selected":true,"model_scores":{"m1":0.9,"m2":0.5},"encoder_disagreement":true}]}
            """;
        var record = JsonSerializer.Deserialize<SpeakerAnalysisRecord>(json, new JsonSerializerOptions
        {
            PropertyNameCaseInsensitive = true,
            PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower
        })!;
        Assert.Equal("spk_01", record.MergeHistory[0].TargetSpeakerId);
        Assert.Equal(["a", "b"], record.MergeHistory[0].MergedSegmentIds);
        Assert.True(record.Assignments[0].UserSelected);
        Assert.Equal(0.5, record.Assignments[0].ModelScores["m2"]);
        Assert.True(record.Assignments[0].EncoderDisagreement);
    }
}

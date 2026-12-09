using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Dataset.Completion;

namespace YourSinger.Process.Tests;

// 学習データの区間を補完エンジンの入力へ写し、応答を検証して結果にする流れを確認する(合成値のみ)。
public sealed class CompletionDatasetServiceTests
{
    private static CancellationToken Token => TestContext.Current.CancellationToken;

    // {
    //   "責務": {"Dataset": "テスト用の学習データを作る"},
    //   "引数": {"segments": "区間の配列"},
    //   "戻り値": {"dataset": "UniversalVoiceDatasetRecord"}
    // }
    private static UniversalVoiceDatasetRecord Dataset(params UniversalVoiceSegment[] segments) => new()
    {
        SchemaVersion = "test",
        StageVersion = "test",
        Segments = segments.ToList()
    };

    // {
    //   "責務": {"Segment": "テスト用の区間1件を作る"},
    //   "引数": {"id": "区間ID", "speaker": "話者ID", "type": "内容種別", "phonemeStart": "音素の開始秒", "phonemeEnd": "音素の終了秒"},
    //   "戻り値": {"segment": "UniversalVoiceSegment"}
    // }
    private static UniversalVoiceSegment Segment(string id, string? speaker = "spk_a",
        SegmentContentType type = SegmentContentType.Speech, double phonemeStart = 0.1, double phonemeEnd = 0.6) => new()
        {
            SegmentId = id,
            SourceId = "src_a",
            SpeakerId = speaker,
            ContentType = type,
            AudioPath = $"segments/{id}.wav",
            CacheKey = $"sha256-{id}",
            AsrConfidence = 0.9,
            AsrConfidenceStatus = ConfidenceStatus.Measured,
            AlignmentConfidence = 0.9,
            AlignmentConfidenceStatus = ConfidenceStatus.Measured,
            MeanF0Hz = 220,
            Phonemes = [new() { Phoneme = "a", StartSec = phonemeStart, EndSec = phonemeEnd, Confidence = 0.8 }],
            SpeakerEmbedding = [1, 0, 0]
        };

    // {
    //   "責務": {"Serialize": "要求データを JSON 文字列にする（送信内容の確認用）"},
    //   "引数": {"payload": "要求データ"},
    //   "戻り値": {"json": "JSON文字列"}
    // }
    private static string Serialize(object payload) => JsonSerializer.Serialize(payload);

    // {
    //   "責務": {"Response": "worker の応答 result に相当する JsonElement を作る"},
    //   "引数": {"json": "応答JSON"},
    //   "戻り値": {"element": "JsonElement"}
    // }
    private static JsonElement Response(string json) => JsonDocument.Parse(json).RootElement.Clone();

    private const string ValidResponse = """
        {"enabled":true,"input_fingerprint":"in","dataset_fingerprint":"ds",
         "segments":[
           {"segment_id":"b","state":"weak_observed","method":"low-confidence-retained","weight_factor":0.5,"usable":true},
           {"segment_id":"a","state":"rejected","method":"confidence-outlier-rejection","weight_factor":0,"usable":false}],
         "training_items":[{"segment_id":"b"}]}
        """;

    [Fact]
    public void MeasuredConfidenceCarriesPipelineIdentifierAndDomain()
    {
        var (payload, _) = CompletionDatasetService.BuildRequest(Dataset(Segment("seg_1")), enabled: true);
        var json = Serialize(payload);
        Assert.Contains("\"calibration_status\":\"measured\"", json);
        Assert.Contains($"\"calibration_dataset_id\":\"{CompletionDatasetService.PipelineMeasurementId}\"", json);
        Assert.Contains("\"calibration_domain\":\"talk\"", json);
    }

    [Fact]
    public void UnavailableAndLegacyConfidencesAreSentAsUnmeasured()
    {
        var segment = Segment("seg_1");
        segment.AsrConfidenceStatus = ConfidenceStatus.Unavailable;
        segment.AlignmentConfidenceStatus = ConfidenceStatus.LegacyUnknown;
        var (payload, _) = CompletionDatasetService.BuildRequest(Dataset(segment), enabled: true);
        var json = Serialize(payload);
        Assert.Contains("\"asr_confidence\":null", json);
        Assert.Contains("\"alignment_confidence\":null", json);
    }

    [Fact]
    public void UncalibratedAndInvalidConfidencesDoNotClaimMeasurement()
    {
        var segment = Segment("seg_1");
        segment.AsrConfidenceStatus = ConfidenceStatus.Uncalibrated;
        segment.AlignmentConfidenceStatus = ConfidenceStatus.Invalid;
        var (payload, _) = CompletionDatasetService.BuildRequest(Dataset(segment), enabled: true);
        var json = Serialize(payload);
        Assert.Contains("\"calibration_status\":\"uncalibrated\"", json);
        Assert.Contains("\"calibration_status\":\"invalid\"", json);
        Assert.DoesNotContain("\"calibration_status\":\"measured\"", json);
    }

    [Fact]
    public void SegmentsWithoutSpeakerOrWithAmbiguousContentAreSkippedWithReasons()
    {
        var dataset = Dataset(
            Segment("seg_ok"),
            Segment("seg_no_speaker", speaker: null),
            Segment("seg_ambiguous", type: SegmentContentType.Ambiguous));
        var (payload, skipped) = CompletionDatasetService.BuildRequest(dataset, enabled: false);
        var json = Serialize(payload);
        Assert.Contains("\"segment_id\":\"seg_ok\"", json);
        Assert.DoesNotContain("seg_no_speaker", json);
        Assert.DoesNotContain("seg_ambiguous", json);
        Assert.Equal(
            new[] { ("seg_ambiguous", "content_ambiguous"), ("seg_no_speaker", "speaker_unassigned") },
            skipped.OrderBy(x => x.SegmentId, StringComparer.Ordinal).Select(x => (x.SegmentId, x.Reason)).ToArray());
    }

    [Fact]
    public void SingingSegmentsUseSingingDomain()
    {
        var (payload, _) = CompletionDatasetService.BuildRequest(
            Dataset(Segment("seg_song", type: SegmentContentType.Singing)), enabled: true);
        Assert.Contains("\"domain\":\"singing\"", Serialize(payload));
    }

    [Fact]
    public void DurationComesFromPhonemeSpanAndZeroSpanIsMissing()
    {
        var zero = Segment("seg_zero", phonemeStart: 0.5, phonemeEnd: 0.5);
        var (payload, _) = CompletionDatasetService.BuildRequest(Dataset(Segment("seg_ok"), zero), enabled: true);
        var json = Serialize(payload);
        Assert.Contains("\"duration_s\":0.5", json);
        Assert.Contains("\"duration_s\":null", json);
    }

    [Fact]
    public void PhonemeConfidenceIsSentAsUncalibrated()
    {
        var (payload, _) = CompletionDatasetService.BuildRequest(Dataset(Segment("seg_1")), enabled: true);
        Assert.Contains("\"score_kind\":\"phoneme_confidence\",\"calibration_status\":\"uncalibrated\"", Serialize(payload));
    }

    [Fact]
    public async Task RunSendsTheCommandAndEnabledFlag()
    {
        string? command = null;
        string? sent = null;
        var service = new CompletionDatasetService((name, payload, _) =>
        {
            command = name;
            sent = Serialize(payload);
            return Task.FromResult(Response(ValidResponse));
        });
        var result = await service.RunAsync(Dataset(Segment("seg_a"), Segment("seg_b")), enabled: true, Token);
        Assert.Equal("build_completion_dataset", command);
        Assert.Contains("\"enabled\":true", sent);
        Assert.True(result.Enabled);
    }

    [Fact]
    public void ReaderReturnsSortedTrainingIdsAndDecisions()
    {
        var result = CompletionDatasetResultReader.Read(Response(ValidResponse), [new("seg_x", "speaker_unassigned")]);
        Assert.Equal(["a", "b"], result.Segments.Select(x => x.SegmentId).ToArray());
        Assert.Equal(["b"], result.TrainingSegmentIds);
        Assert.Equal(0.5, result.Segments.Single(x => x.SegmentId == "b").WeightFactor);
        Assert.False(result.Segments.Single(x => x.SegmentId == "a").Usable);
        Assert.Equal("seg_x", result.Skipped.Single().SegmentId);
    }

    [Theory]
    [InlineData("""{"enabled":true,"input_fingerprint":"i","dataset_fingerprint":"d","segments":[{"segment_id":"a","state":"unknown","method":"m","weight_factor":1,"usable":true}],"training_items":[]}""")]
    [InlineData("""{"enabled":true,"input_fingerprint":"i","dataset_fingerprint":"d","segments":[{"segment_id":"a","state":"observed","method":"m","weight_factor":1.5,"usable":true}],"training_items":[]}""")]
    [InlineData("""{"enabled":true,"input_fingerprint":"i","dataset_fingerprint":"d","segments":[{"segment_id":"a","state":"rejected","method":"m","weight_factor":0,"usable":false}],"training_items":[{"segment_id":"a"}]}""")]
    [InlineData("""{"enabled":true,"dataset_fingerprint":"d","segments":[],"training_items":[]}""")]
    [InlineData("""{"enabled":"yes","input_fingerprint":"i","dataset_fingerprint":"d","segments":[],"training_items":[]}""")]
    [InlineData("""[]""")]
    public void ReaderRejectsInvalidResponses(string json)
    {
        Assert.Throws<InvalidDataException>(() => CompletionDatasetResultReader.Read(Response(json), []));
    }

    [Fact]
    public async Task ProcessFailureIsNotHiddenAsEmptyResult()
    {
        var service = new CompletionDatasetService((_, _, _) => Task.FromException<JsonElement>(
            new InvalidOperationException("補完ワーカーが異常終了しました。")));
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            service.RunAsync(Dataset(Segment("seg_a")), enabled: false, Token));
    }
}

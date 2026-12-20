using YourSinger.Data.Models;
using YourSinger.Process.Processing.Dataset;
using YourSinger.Process.Processing.Dataset.Completion;

namespace YourSinger.Process.Tests;

// 区間評価(TrainingAssessmentBuilder)の測定済み指標が、校正データIDを D-32 の規則どおりに持つことを確認する。
// 校正manifestが無い間は既存の固定値 pipeline-measured-unrecorded を使い、未校正は ID を持たない。
public sealed class TrainingAssessmentCalibrationIdTests
{
    private const string ManifestHash = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

    private static readonly TrainingAssessmentBuilder Builder = new();

    // {
    //   責務: [Seg: 測定済みか未校正かを選べる区間を作る]
    //   引数: [id: 区間ID, asrStatus: ASR信頼度の状態]
    //   戻り値: [segment: 音素1件を持つ区間]
    // }
    private static UniversalVoiceSegment Seg(string id, string asrStatus = ConfidenceStatus.Measured)
    {
        var s = new UniversalVoiceSegment
        {
            SegmentId = id,
            SourceId = "src",
            AudioPath = $"{id}.wav",
            CacheKey = id,
            SpeakerId = "spk_a",
            ContentType = SegmentContentType.Speech,
            VoicedRatio = 0.8,
            AsrConfidence = 0.9,
            AsrConfidenceStatus = asrStatus,
            AlignmentMethod = UniversalVoiceSegment.RequiredSingingTrainingAlignmentMethod,
            AlignmentConfidence = 0.8,
            AlignmentConfidenceStatus = ConfidenceStatus.Measured,
            PitchReliability = 0.9,
            AlignmentMeasurement = new() { Path = $"measurements/{id}.json", Sha256 = new string('a', 64), AudioSha256 = new string('b', 64) }
        };
        s.Phonemes.Add(new PhonemeTimingRecord { Phoneme = "a", StartSec = 0, EndSec = 0.1, Confidence = 0.9 });
        return s;
    }

    // {
    //   責務: [Input: 話者1人・talk用途の評価入力を作る]
    //   引数: [manifestHash: 校正manifestの内容hash(無ければnull)]
    //   戻り値: [input: 評価の入力]
    // }
    private static TrainingAssessmentBuildInput Input(string? manifestHash = null) => new()
    {
        JobId = "job1",
        SpeakerId = "spk_a",
        Target = "talk",
        SourceDatasetFingerprint = "snapshot-1",
        CalibrationManifestHash = manifestHash
    };

    [Fact]
    public void MeasuredWithoutManifest_UsesExistingPipelineId()
    {
        var record = Builder.Build([Seg("a")], Input());
        var asr = record.Items[0].Quality.Components["asr_confidence"];
        Assert.Equal(ConfidenceStatus.Measured, asr.Status);
        Assert.Equal(CompletionDatasetService.PipelineMeasurementId, asr.CalibrationDatasetId);
        Assert.Equal("pipeline-measured-unrecorded", asr.CalibrationDatasetId);
    }

    [Fact]
    public void Uncalibrated_HasNoCalibrationId()
    {
        var record = Builder.Build([Seg("a", asrStatus: ConfidenceStatus.Uncalibrated)], Input());
        var asr = record.Items[0].Quality.Components["asr_confidence"];
        Assert.Equal(ConfidenceStatus.Uncalibrated, asr.Status);
        Assert.Null(asr.CalibrationDatasetId);
    }

    [Fact]
    public void ManifestHash_BecomesCalibrationId()
    {
        var record = Builder.Build([Seg("a")], Input(ManifestHash));
        var asr = record.Items[0].Quality.Components["asr_confidence"];
        Assert.Equal(ConfidenceStatus.Measured, asr.Status);
        Assert.Equal(ManifestHash, asr.CalibrationDatasetId);
    }

    [Fact]
    public void ManifestHash_ChangesTheRecordedId()
    {
        var first = Builder.Build([Seg("a")], Input(ManifestHash));
        var second = Builder.Build([Seg("a")], Input(new string('f', 64)));
        Assert.NotEqual(
            first.Items[0].Quality.Components["asr_confidence"].CalibrationDatasetId,
            second.Items[0].Quality.Components["asr_confidence"].CalibrationDatasetId);
    }

    [Theory]
    [InlineData("")]
    [InlineData("abc")]
    [InlineData("0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF0123456789ABCDEF")]
    [InlineData("0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdeg")]
    public void InvalidManifestHash_IsRejected(string hash)
    {
        Assert.Throws<ArgumentException>(() => Builder.Build([Seg("a")], Input(hash)));
    }
}

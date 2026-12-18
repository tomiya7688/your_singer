using System.Text.Json;
using System.Text.Json.Serialization;
using YourSinger.Data.Models;

namespace YourSinger.Process.Tests;

// 信頼度の型(ConfidenceValue)と評価の由来欄(TrainingMeasurement)が、未計測・未校正・測定済0・score_kind混在・領域違い・旧記録を区別することを確認する。
public sealed class ConfidenceValueTests
{
    private static readonly JsonSerializerOptions Options = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        UnmappedMemberHandling = JsonUnmappedMemberHandling.Disallow
    };

    private static ConfidenceValue Measured(double? raw, string kind = "avg_logprob", string? domain = "singing") =>
        ConfidenceValue.Create(raw, kind, ConfidenceStatus.Measured, calibrationDatasetId: "cal-1", calibrationDomain: domain);

    [Fact]
    public void CompareScores_RejectsDifferentScoreKinds()
    {
        var a = ConfidenceValue.Create(0.9, "avg_logprob", ConfidenceStatus.Uncalibrated);
        var b = ConfidenceValue.Create(0.1, "cosine_similarity_clamped", ConfidenceStatus.Uncalibrated);
        Assert.Throws<ArgumentException>(() => ConfidenceValue.CompareScores(a, b));
    }

    [Fact]
    public void CompareScores_OrdersValuesOfTheSameKind()
    {
        var high = ConfidenceValue.Create(0.9, "avg_logprob", ConfidenceStatus.Uncalibrated);
        var low = ConfidenceValue.Create(0.1, "avg_logprob", ConfidenceStatus.Uncalibrated);
        Assert.Equal(1, ConfidenceValue.CompareScores(high, low));
        Assert.Equal(-1, ConfidenceValue.CompareScores(low, high));
    }

    [Fact]
    public void CompareScores_RejectsUnmeasuredValue()
    {
        var measured = ConfidenceValue.Create(0.5, "avg_logprob", ConfidenceStatus.Uncalibrated);
        var unavailable = ConfidenceValue.Create(null, "avg_logprob", ConfidenceStatus.Unavailable);
        Assert.Throws<ArgumentException>(() => ConfidenceValue.CompareScores(measured, unavailable));
    }

    [Fact]
    public void MapLegacyStatus_ReadsUnknownAsInvalidAndMissingAsLegacyUnknown()
    {
        Assert.Equal(ConfidenceStatus.LegacyUnknown, ConfidenceValue.MapLegacyStatus(null));
        Assert.Equal(ConfidenceStatus.Invalid, ConfidenceValue.MapLegacyStatus("bogus"));
        Assert.Equal(ConfidenceStatus.Measured, ConfidenceValue.MapLegacyStatus("calibrated"));
    }

    [Fact]
    public void FromLegacy_WithoutScoreKindUsesUnknownAndDoesNotDrop()
    {
        var value = ConfidenceValue.FromLegacy(0.4, null, null);
        Assert.Equal("unknown", value.ScoreKind);
        Assert.Equal(ConfidenceStatus.LegacyUnknown, value.CalibrationStatus);
        Assert.Equal(0.4, value.RawScore);
    }

    [Fact]
    public void MeasuredZero_IsKeptAsZeroForTheWeightInput()
    {
        Assert.Equal(0.0, Measured(0.0).QualityInputForWeight());
    }

    [Fact]
    public void UncalibratedZero_IsNotAQualityInput()
    {
        var value = ConfidenceValue.Create(0.0, "avg_logprob", ConfidenceStatus.Uncalibrated);
        Assert.Null(value.QualityInputForWeight());
    }

    [Fact]
    public void Create_RejectsMeasuredWithoutCalibrationDataset()
    {
        Assert.Throws<ArgumentException>(() =>
            ConfidenceValue.Create(0.5, "avg_logprob", ConfidenceStatus.Measured));
    }

    [Fact]
    public void Create_RejectsValueOnUnavailableOrNonFiniteOrUnknownStatus()
    {
        Assert.Throws<ArgumentException>(() => ConfidenceValue.Create(0.5, "k", ConfidenceStatus.Unavailable));
        Assert.Throws<ArgumentException>(() => ConfidenceValue.Create(double.NaN, "k", ConfidenceStatus.Uncalibrated));
        Assert.Throws<ArgumentException>(() => ConfidenceValue.Create(0.5, "k", "calibrated"));
    }

    [Fact]
    public void UiLabel_DoesNotCallUncalibratedScoreAProbability()
    {
        Assert.Equal("未校正スコア", ConfidenceValue.Create(0.7, "k", ConfidenceStatus.Uncalibrated).UiLabel());
        Assert.Equal("未計測", ConfidenceValue.Create(null, "k", ConfidenceStatus.Unavailable).UiLabel());
        Assert.Equal("校正済スコア", Measured(0.7).UiLabel());
    }

    [Fact]
    public void ApplyDomain_DropsCalibrationOnDomainShiftAndKeepsTheOriginal()
    {
        var original = Measured(0.7, domain: "speech");
        var shifted = original.ApplyDomain("singing");
        Assert.Equal(ConfidenceStatus.Uncalibrated, shifted.CalibrationStatus);
        Assert.Null(shifted.CalibrationDatasetId);
        Assert.Equal(0.7, shifted.RawScore);
        Assert.Equal(ConfidenceStatus.Measured, original.CalibrationStatus);
        Assert.Same(original, original.ApplyDomain("speech"));
    }

    [Fact]
    public void TrainingMeasurement_OldJsonWithoutProvenanceStillReads()
    {
        var measurement = JsonSerializer.Deserialize<TrainingMeasurement>("""{"value": 0.5, "status": "measured"}""", Options);
        Assert.NotNull(measurement);
        Assert.Equal(0.5, measurement.Value);
        Assert.Null(measurement.ScoreKind);
        Assert.Null(measurement.CalibrationDatasetId);
    }

    [Fact]
    public void TrainingMeasurement_WritesProvenanceOnlyWhenPresent()
    {
        var plain = JsonSerializer.Serialize(
            new TrainingMeasurement { Value = null, Status = ConfidenceStatus.Unavailable }, Options);
        Assert.DoesNotContain("score_kind", plain);

        var withKind = JsonSerializer.Serialize(
            new TrainingMeasurement { Value = 0.5, Status = ConfidenceStatus.Measured, ScoreKind = "avg_logprob" }, Options);
        Assert.Contains("\"score_kind\":\"avg_logprob\"", withKind);
        Assert.Equal("avg_logprob", JsonSerializer.Deserialize<TrainingMeasurement>(withKind, Options)!.ScoreKind);
    }
}

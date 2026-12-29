using YourSinger.Data.Models;
using YourSinger.Process.Processing.Dataset;
using YourSinger.Process.Processing.Singing;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// D-09: Backendが声質条件を受け付けないとき、未対応と根拠がジョブとUI表示に残ることを検証する。
public sealed class SharedFeatureUsageDisplayTests
{
    [Fact]
    public void SingingPipelineRecordsUnsupportedFeaturesWithSourceRef()
    {
        var job = new TrainingJobRecord
        {
            JobId = "job-d09-singing",
            SpeakerId = "spk_a",
            Target = TrainingTarget.Singing,
            DatasetFingerprint = "fp",
            RequestedTrainingMode = TrainingMode.Auto
        };

        SingingTrainingPipeline.RecordUnsupportedSharedFeatures(job);

        Assert.NotNull(job.SharedFeatureUsage);
        Assert.NotEmpty(job.SharedFeatureUsage);
        Assert.All(job.SharedFeatureUsage, entry =>
        {
            Assert.Equal(SharedFeatureSupport.Unsupported, entry.Support);
            Assert.False(entry.Used);
            Assert.Contains("根拠:", entry.Reason, StringComparison.Ordinal);
        });
    }

    [Fact]
    public void DescribeJobDisplaysUnsupportedSharedFeatureAndReason()
    {
        var job = new TrainingJobRecord
        {
            JobId = "job-d09-ui",
            SpeakerId = "spk_a",
            Target = TrainingTarget.Singing,
            DatasetFingerprint = "fp",
            RequestedTrainingMode = TrainingMode.Auto,
            SharedFeatureUsage =
            [
                new SharedFeatureUsageEntry
                {
                    Domain = "singing",
                    Feature = SharedFeatureName.SpeakerEmbedding,
                    Support = SharedFeatureSupport.Unsupported,
                    Used = false,
                    Reason = "直接条件付け未対応"
                }
            ]
        };

        var lines = TrainingPlanSelection.DescribeJob(job, TrainingPlanContext.Current.Presets);

        Assert.Contains(lines, line =>
            line.Contains("未対応", StringComparison.Ordinal) &&
            line.Contains("直接条件付け未対応", StringComparison.Ordinal));
    }
}

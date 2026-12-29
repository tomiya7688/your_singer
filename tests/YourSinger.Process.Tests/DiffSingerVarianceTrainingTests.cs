using YourSinger.Data.Models;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Singing;

namespace YourSinger.Process.Tests;

public sealed class DiffSingerVarianceTrainingTests
{
    private static CancellationToken Token => TestProject.Token;

    [Fact]
    public async Task VarianceBinarizeRejectsAllThreeFlagsSimultaneously()
    {
        using var project = new TestProject();
        var service = new DiffSingerVarianceBinarizeService(new MlWorkerClient("python", ["-c", "pass"]));
        var job = new TrainingJobRecord
        {
            JobId = "job-var-reject",
            SpeakerId = "spk_a",
            Target = TrainingTarget.Singing,
            DatasetFingerprint = "fp"
        };

        await Assert.ThrowsAsync<InvalidOperationException>(() => service.BinarizeAsync(
            project.Workspace,
            job,
            project.Workspace.RootPath,
            "variance",
            new DiffSingerVarianceOptions(PredictEnergy: true, PredictBreathiness: true, PredictVoicing: true),
            Token));
    }

    [Fact]
    public void ProvidedSubmodelsIncludesPitchAndVarianceWhenConfigured()
    {
        using var project = new TestProject();
        var provided = SingingTrainingPipeline.ProvidedSubmodels(
            project.Workspace.RootPath,
            hasDurationStages: true,
            hasPitchStage: true,
            hasVarianceStage: true);

        Assert.Contains("acoustic", provided);
        Assert.Contains("duration", provided);
        Assert.Contains("pitch", provided);
        Assert.Contains("variance", provided);
    }

    [Fact]
    public async Task VarianceInputRejectsInvalidStage()
    {
        using var project = new TestProject();
        var service = new DiffSingerVarianceInputService(new MlWorkerClient("python", ["-c", "pass"]));
        var job = new TrainingJobRecord
        {
            JobId = "job-var-stage",
            SpeakerId = "spk_a",
            Target = TrainingTarget.Singing,
            DatasetFingerprint = "fp"
        };

        await Assert.ThrowsAsync<ArgumentException>(() => service.PrepareAsync(
            project.Workspace,
            job,
            "unknown",
            [],
            Token));
    }
}

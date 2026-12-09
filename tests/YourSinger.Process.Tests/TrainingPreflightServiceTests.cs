using YourSinger.Data.Models;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// Preflight が解決結果をジョブに固定し、実行不可・棚卸しの変化を学習前に止めることを確認する。実際の学習は対象外。
public sealed class TrainingPreflightServiceTests
{
    private static SpeakerDataInventory Inventory(double speech, double singing, string revision = "rev") => new()
    {
        SchemaVersion = "1",
        SpeakerId = "spk_a",
        DatasetFingerprint = "fp",
        CalculationVersion = "v",
        InventoryRevision = revision,
        Speech = new SpeechInventory
        {
            RawSeconds = speech,
            EligibleSeconds = speech,
            DistinctRecordings = speech > 0 ? 3 : 0,
            IndependentUtterances = (int)(speech / 3),
            TranscriptUsableCount = (int)(speech / 3),
            PhonemeCoverageCount = 30
        },
        Singing = new SingingInventory
        {
            RawSeconds = singing,
            EligibleSeconds = singing,
            DistinctRecordings = singing > 0 ? 3 : 0,
            IndependentPhrases = (int)(singing / 5),
            PitchBinsObserved = singing > 0 ? 4 : 0
        },
        IdentityReference = new IdentityReferenceInventory { EligibleSeconds = speech + singing, DistinctSources = 3 },
        MeasurementStatus = new() { ["duration"] = ConfidenceStatus.Measured },
        DerivedTags = []
    };

    private static TrainingJobRecord Job(TrainingTarget target, TrainingMode mode = TrainingMode.Auto, string preset = "natural") => new()
    {
        JobId = "job-1",
        SpeakerId = "spk_a",
        Target = target,
        DatasetFingerprint = "fp",
        SegmentIds = ["s1"],
        Backend = target == TrainingTarget.Talk ? TrainingBackendCatalog.TalkBackend : TrainingBackendCatalog.SingingBackend,
        BackendRevision = target == TrainingTarget.Talk ? TrainingBackendCatalog.TalkRevision : TrainingBackendCatalog.SingingRevision,
        RequestedTexture = new TrainingTextureRequest { Preset = preset },
        RequestedTrainingMode = mode,
        ResolvedTrainingMode = mode == TrainingMode.Auto ? null : mode,
        Initialization = mode == TrainingMode.FromScratch ? new TrainingInitialization { Type = TrainingJobVocabulary.RandomInitialization } : null
    };

    private static ResolverCheckpoint[] TalkCheckpoints() =>
    [
        .. new[] { "G_0.safetensors", "D_0.safetensors", "DUR_0.safetensors" }.Select(name =>
            new ResolverCheckpoint(name, $"pretrained/{name}", "aa", "aa", true, TrainingBackendCatalog.TalkRevision))
    ];

    private static TrainingPreflightService Service(TestProject project) => new(
        new TalkTrainingStrategyPlanner(BuiltInTalkStrategies.CreateRegistry(), new TexturePresetRegistry()),
        new SingingTrainingStrategyPlanner(BuiltInSingingStrategies.CreateRegistry(), new TexturePresetRegistry()), project.Jobs);

    private static async Task<TrainingJobBatch> Store(TestProject project, TrainingJobRecord job)
    {
        var batch = new TrainingJobBatch { BatchId = "batch-1", InputVersion = TrainingJobPlanningService.CurrentInputVersion, Jobs = [job] };
        await project.Jobs.CreateBatchAsync(project.Workspace, batch, TestProject.Token);
        return batch;
    }

    private static readonly PreflightEnvironment Ready = new(new HardwareInfo(true, 12000), TalkCheckpoints());

    [Fact]
    public async Task Executable_PlanKeepsStrategyHashSelectionReasonAndAlternatives()
    {
        using var project = new TestProject();
        await Store(project, Job(TrainingTarget.Talk));
        await Service(project).PreflightAsync(project.Workspace, "batch-1", "job-1", Inventory(900, 0), Ready, TestProject.Token);
        var plan = (await project.Jobs.LoadBatchAsync(project.Workspace, "batch-1", TestProject.Token))!.Jobs.Single().ResolvedPlan!;
        Assert.False(string.IsNullOrEmpty(plan.StrategyHash));
        Assert.Contains(plan.StrategyId!, plan.SelectionReason);
        Assert.Null(plan.ProviderId);
        TrainingPreflightService.RequireProviderIntact(Job(TrainingTarget.Talk), new TrainingProviderRegistry());
    }

    [Fact]
    public void RemovedProvider_IsNotSilentlyResolvedToAnotherRecipe()
    {
        var job = Job(TrainingTarget.Talk);
        job.ResolvedPlan = new TrainingResolvedPlanRecord
        {
            ManifestHash = "m",
            InventoryRevision = "rev",
            Executable = true,
            ProviderId = "third.party",
            ProviderVersion = "1.0.0",
            ProviderHash = "h"
        };
        var error = Assert.Throws<InvalidOperationException>(() =>
            TrainingPreflightService.RequireProviderIntact(job, new TrainingProviderRegistry()));
        Assert.Contains("third.party", error.Message);
    }

    [Fact]
    public async Task Executable_PlanIsSavedOnTheJob_AndRoundTrips()
    {
        using var project = new TestProject();
        await Store(project, Job(TrainingTarget.Talk));
        var record = await Service(project).PreflightAsync(project.Workspace, "batch-1", "job-1", Inventory(900, 0), Ready, TestProject.Token);
        Assert.True(record.Executable);
        Assert.Equal("fine_tune", record.ResolvedTrainingMode);
        var loaded = (await project.Jobs.LoadBatchAsync(project.Workspace, "batch-1", TestProject.Token))!.Jobs.Single();
        Assert.Equal(record.ManifestHash, loaded.ResolvedPlan!.ManifestHash);
        Assert.Equal(3, loaded.ResolvedPlan.Stages.Single(x => x.OperationId == "builtin.sbv2.train").Initialization!.Components.Count);
        TrainingPreflightService.RequireExecutable(loaded, "rev");
    }

    [Fact]
    public async Task NotExecutable_IsSavedWithReasons_AndRequireExecutableStopsTheJob()
    {
        using var project = new TestProject();
        await Store(project, Job(TrainingTarget.Talk));
        var record = await Service(project).PreflightAsync(project.Workspace, "batch-1", "job-1", Inventory(900, 0),
            new PreflightEnvironment(new HardwareInfo(false, null), []), TestProject.Token);
        // GPUが無くてもCPU経路で計画は成立する。初期重みが無いので停止させ、理由が保存されることを確認する。
        Assert.False(record.Executable);
        Assert.NotEmpty(record.StopReasons);
        var job = (await project.Jobs.LoadBatchAsync(project.Workspace, "batch-1", TestProject.Token))!.Jobs.Single();
        var error = Assert.Throws<InvalidOperationException>(() => TrainingPreflightService.RequireExecutable(job, "rev"));
        Assert.Contains("学習を始められません", error.Message);
    }

    [Fact]
    public async Task NoCandidate_KeepsThePlannerReasons()
    {
        using var project = new TestProject();
        await Store(project, Job(TrainingTarget.Talk));
        var record = await Service(project).PreflightAsync(project.Workspace, "batch-1", "job-1", Inventory(5, 5), Ready, TestProject.Token);
        Assert.False(record.Executable);
        Assert.NotEmpty(record.StopReasons);
        Assert.All(record.StopReasons, x => Assert.StartsWith("builtin.", x));
    }

    [Fact]
    public async Task ChangedInventory_AfterPreflight_RequiresPreflightAgain()
    {
        using var project = new TestProject();
        await Store(project, Job(TrainingTarget.Talk));
        await Service(project).PreflightAsync(project.Workspace, "batch-1", "job-1", Inventory(900, 0), Ready, TestProject.Token);
        var job = (await project.Jobs.LoadBatchAsync(project.Workspace, "batch-1", TestProject.Token))!.Jobs.Single();
        Assert.Throws<InvalidOperationException>(() => TrainingPreflightService.RequireExecutable(job, "rev-changed"));
        Assert.Throws<InvalidOperationException>(() => TrainingPreflightService.RequireExecutable(Job(TrainingTarget.Talk), "rev"));
    }

    [Fact]
    public async Task LegacyJobsOtherSpeakersAndStartedJobs_AreRejected()
    {
        using var project = new TestProject();
        var legacy = new TrainingJobRecord { JobId = "job-1", SpeakerId = "spk_a", Target = TrainingTarget.Talk, DatasetFingerprint = "fp", SegmentIds = ["s1"] };
        await Store(project, legacy);
        await Assert.ThrowsAsync<InvalidOperationException>(() => Service(project)
            .PreflightAsync(project.Workspace, "batch-1", "job-1", Inventory(900, 0), Ready, TestProject.Token));

        using var other = new TestProject();
        await Store(other, Job(TrainingTarget.Talk));
        var inventory = Inventory(900, 0);
        var wrongSpeaker = new SpeakerDataInventory
        {
            SchemaVersion = inventory.SchemaVersion,
            SpeakerId = "spk_b",
            DatasetFingerprint = inventory.DatasetFingerprint,
            CalculationVersion = inventory.CalculationVersion,
            InventoryRevision = inventory.InventoryRevision,
            Speech = inventory.Speech,
            Singing = inventory.Singing,
            IdentityReference = inventory.IdentityReference,
            MeasurementStatus = inventory.MeasurementStatus,
            DerivedTags = inventory.DerivedTags
        };
        await Assert.ThrowsAsync<InvalidOperationException>(() => Service(other)
            .PreflightAsync(other.Workspace, "batch-1", "job-1", wrongSpeaker, Ready, TestProject.Token));

        using var started = new TestProject();
        var running = Job(TrainingTarget.Talk);
        running.State = TrainingJobState.Running;
        await Store(started, running);
        await Assert.ThrowsAsync<InvalidOperationException>(() => Service(started)
            .PreflightAsync(started.Workspace, "batch-1", "job-1", Inventory(900, 0), Ready, TestProject.Token));
    }

    [Fact]
    public async Task SingingJob_UsesTheSingingPlanner_AndTheTargetStaysSinging()
    {
        // 必須submodel(acoustic・duration・vocoder)は Preflight の環境に無いため、歌唱の学習は対応済みにならず始めない。
        using var project = new TestProject();
        await Store(project, Job(TrainingTarget.Singing, TrainingMode.FromScratch));
        var record = await Service(project).PreflightAsync(project.Workspace, "batch-1", "job-1", Inventory(0, 3000), Ready, TestProject.Token);
        Assert.False(record.Executable);
        Assert.Null(record.StrategyId);
        Assert.Contains(record.StopReasons, x => x.Contains("submodel") && x.Contains("duration"));
    }

    [Fact]
    public async Task SingingJob_WithEverySubmodelProvidedByTheEnvironment_NoLongerStopsForSubmodels()
    {
        // 環境が acoustic・duration・vocoder を実際に提供すれば、submodel を理由とする停止は消える。
        using var project = new TestProject();
        await Store(project, Job(TrainingTarget.Singing, TrainingMode.FromScratch));
        var provided = new HashSet<string>(["acoustic", "duration", "vocoder"], StringComparer.Ordinal);
        var environment = new PreflightEnvironment(Ready.Hardware, Ready.Checkpoints, provided);
        var record = await Service(project).PreflightAsync(project.Workspace, "batch-1", "job-1", Inventory(0, 3000), environment, TestProject.Token);
        Assert.DoesNotContain(record.StopReasons, x => x.Contains("submodel"));
    }

    [Fact]
    public async Task SingingJob_WithOnlyPartialSubmodels_StillReportsTheMissingOne()
    {
        // duration だけ欠けた環境では、欠けた submodel の名前を停止理由として残す(隠さない)。
        using var project = new TestProject();
        await Store(project, Job(TrainingTarget.Singing, TrainingMode.FromScratch));
        var provided = new HashSet<string>(["acoustic", "vocoder"], StringComparer.Ordinal);
        var environment = new PreflightEnvironment(Ready.Hardware, Ready.Checkpoints, provided);
        var record = await Service(project).PreflightAsync(project.Workspace, "batch-1", "job-1", Inventory(0, 3000), environment, TestProject.Token);
        Assert.False(record.Executable);
        Assert.Contains(record.StopReasons, x => x.Contains("submodel") && x.Contains("duration"));
    }

    [Fact]
    public void TrainerGate_StopsUnresolvedNotExecutableAndInconsistentPlans()
    {
        var job = Job(TrainingTarget.Talk, TrainingMode.FineTune);
        Assert.Throws<InvalidOperationException>(() => TrainingPreflightService.RequireResolvedPlan(job));

        job.ResolvedPlan = new TrainingResolvedPlanRecord
        { ManifestHash = "h", InventoryRevision = "r", Executable = false, StopReasons = ["理由"] };
        Assert.Contains("理由", Assert.Throws<InvalidOperationException>(() => TrainingPreflightService.RequireResolvedPlan(job)).Message);

        job.ResolvedPlan = new TrainingResolvedPlanRecord
        {
            ManifestHash = "h",
            InventoryRevision = "r",
            Executable = true,
            Stages = [new TrainingResolvedStageRecord { StageId = "s", OperationId = "o", Mode = "fine_tune", Backend = "other-backend" }]
        };
        Assert.Throws<InvalidOperationException>(() => TrainingPreflightService.RequireResolvedPlan(job));

        job.ResolvedPlan = new TrainingResolvedPlanRecord
        { ManifestHash = "h", InventoryRevision = "r", Executable = true, ResolvedTrainingMode = "from_scratch" };
        Assert.Throws<InvalidOperationException>(() => TrainingPreflightService.RequireResolvedPlan(job));

        job.ResolvedPlan = new TrainingResolvedPlanRecord
        { ManifestHash = "h", InventoryRevision = "r", Executable = true, ResolvedTrainingMode = "fine_tune" };
        TrainingPreflightService.RequireResolvedPlan(job);
    }

    [Fact]
    public async Task TrainerServices_RefuseToStartWithoutAnExecutablePlan()
    {
        using var project = new TestProject();
        var talk = new YourSinger.Process.Processing.Talk.StyleBertVits2TrainerService(
            new YourSinger.Process.Processing.Ml.Bridge.MlWorkerClient("python", ["-c", "raise SystemExit(1)"]));
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            talk.TrainAsync(project.Workspace, Job(TrainingTarget.Talk), "モデル", TestProject.Token));
    }
}

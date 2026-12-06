using YourSinger.Data.Models;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// 歌唱の計画候補が、対応済みのRecipeだけを学習モード解決へ渡すことを確認する。実際の学習は対象外。
public sealed class SingingResolverBridgeTests
{
    private static SpeakerDataInventory Inventory() => new()
    {
        SchemaVersion = "1",
        SpeakerId = "spk_a",
        DatasetFingerprint = "fp",
        CalculationVersion = "v",
        InventoryRevision = "rev",
        Speech = new SpeechInventory
        {
            RawSeconds = 900,
            EligibleSeconds = 900,
            DistinctRecordings = 3,
            IndependentUtterances = 300,
            TranscriptUsableCount = 300,
            PhonemeCoverageCount = 30
        },
        Singing = new SingingInventory { RawSeconds = 1200, EligibleSeconds = 1200, DistinctRecordings = 3, IndependentPhrases = 240, PitchBinsObserved = 4 },
        IdentityReference = new IdentityReferenceInventory { EligibleSeconds = 2100, DistinctSources = 3 },
        MeasurementStatus = new() { ["duration"] = ConfidenceStatus.Measured },
        DerivedTags = []
    };

    private static readonly IReadOnlySet<string> WithEncoder =
        new HashSet<string>([.. BuiltInSingingStrategies.AvailableCapabilities, "shared_speaker_encoder"]);

    private static SingingTrainingPlan Plan(IReadOnlySet<string>? submodels, TrainingStrategyRegistry registry, TexturePresetRegistry presets) =>
        new SingingTrainingStrategyPlanner(registry, presets).Plan(
            new SingingPlanRequest("spk_a", "builtin.natural", null, Inventory(), [], submodels));

    private static SingingBridgeResult Prepare(SingingTrainingPlan plan, TrainingStrategyRegistry registry, TexturePresetRegistry presets) =>
        SingingResolverBridge.Prepare(plan, presets, registry, TrainingMode.FromScratch, Inventory(),
            new TrainingTextureRequest { Preset = "builtin.natural" }, new HardwareInfo(true, 12000), [], null);

    [Fact]
    public void Unsupported_Candidates_AreKeptOutOfTheResolver_WithTheirReasons()
    {
        var registry = BuiltInSingingStrategies.CreateRegistry(WithEncoder);
        var presets = new TexturePresetRegistry();
        var plan = Plan(new HashSet<string>(["acoustic"]), registry, presets);

        var result = Prepare(plan, registry, presets);

        Assert.Empty(result.Request.Candidates);
        Assert.NotEmpty(result.UnsupportedRecipes);
        Assert.All(result.UnsupportedRecipes, recipe => Assert.Contains(recipe.BlockingReasons, x => x.Contains("submodel")));
    }

    [Fact]
    public void Resolver_DoesNotStart_WhenEveryCandidateIsUnsupported()
    {
        var registry = BuiltInSingingStrategies.CreateRegistry(WithEncoder);
        var presets = new TexturePresetRegistry();
        var result = Prepare(Plan(new HashSet<string>(["acoustic"]), registry, presets), registry, presets);

        var resolved = TrainingModeResolver.Resolve(result.Request);

        Assert.False(resolved.Executable);
    }

    [Fact]
    public void SupportedCandidates_ReachTheResolver_AsSingingTarget()
    {
        var registry = BuiltInSingingStrategies.CreateRegistry(WithEncoder);
        var presets = new TexturePresetRegistry();
        var plan = Plan(new HashSet<string>(["acoustic", "duration", "vocoder"]), registry, presets);

        var result = Prepare(plan, registry, presets);

        Assert.NotEmpty(result.Request.Candidates);
        Assert.All(result.Request.Candidates, candidate => Assert.Equal("singing", candidate.Target));
        Assert.DoesNotContain(result.UnsupportedRecipes, x => x.Supported);
    }
}

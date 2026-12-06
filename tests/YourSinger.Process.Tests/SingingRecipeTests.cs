using YourSinger.Data.Models;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// 質感プリセットから固定される歌唱の学習Recipeを確認する。実際の学習・品質評価は対象外(Recipeの構成と対応可否のみ)。
public sealed class SingingRecipeTests
{
    private static SpeakerDataInventory Inventory(double singing) => new()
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
        Singing = new SingingInventory
        {
            RawSeconds = singing,
            EligibleSeconds = singing,
            DistinctRecordings = 3,
            IndependentPhrases = (int)(singing / 5),
            PitchBinsObserved = 4
        },
        IdentityReference = new IdentityReferenceInventory { EligibleSeconds = 900 + singing, DistinctSources = 3 },
        MeasurementStatus = new() { ["duration"] = ConfidenceStatus.Measured },
        DerivedTags = []
    };

    private static readonly IReadOnlySet<string> WithEncoderAndExpression =
        new HashSet<string>([.. BuiltInSingingStrategies.AvailableCapabilities, "shared_speaker_encoder", "expression_conditioning"]);

    private static IReadOnlyList<SingingRecipe> Recipes(string preset, IReadOnlySet<string>? capabilities = null,
        IReadOnlySet<string>? submodels = null)
    {
        var registry = BuiltInSingingStrategies.CreateRegistry(capabilities);
        var presets = new TexturePresetRegistry();
        var plan = new SingingTrainingStrategyPlanner(registry, presets).Plan(
            new SingingPlanRequest("spk_a", preset, null, Inventory(1200), [], submodels));
        return SingingRecipeResolver.ResolvePlan(plan, presets, registry);
    }

    [Fact]
    public void Recipe_IsFixedFromPresetAndStrategy_AndCarriesVersions()
    {
        var recipe = Recipes("builtin.natural", WithEncoderAndExpression,
            new HashSet<string>(["acoustic", "duration", "vocoder"])).First();

        Assert.Equal($"{recipe.StrategyId}@builtin.natural", recipe.RecipeId);
        Assert.Equal($"{recipe.StrategyVersion}+1.0.0", recipe.RecipeVersion);
        Assert.NotEmpty(recipe.Stages);
        Assert.All(recipe.Stages, stage => Assert.Matches("^[0-9a-f]{64}$", stage.OptionsHash));
        Assert.Matches("^[0-9a-f]{64}$", recipe.Hash);
    }

    [Fact]
    public void SameInput_GivesSameRecipeHash()
    {
        var submodels = new HashSet<string>(["acoustic", "duration", "vocoder"]);
        var first = Recipes("builtin.natural", WithEncoderAndExpression, submodels);
        var second = Recipes("builtin.natural", WithEncoderAndExpression, submodels);
        Assert.Equal(first.Select(x => x.Hash), second.Select(x => x.Hash));
    }

    [Fact]
    public void ClassicSynthetic_AndNatural_GiveDifferentRecipeHashes()
    {
        var submodels = new HashSet<string>(["acoustic", "duration", "vocoder"]);
        var classic = Recipes("builtin.classic_synthetic", WithEncoderAndExpression, submodels);
        var natural = Recipes("builtin.natural", WithEncoderAndExpression, submodels);
        var classicRecipe = classic.First();
        var naturalRecipe = natural.First();
        Assert.NotEqual(classicRecipe.PresetHash, naturalRecipe.PresetHash);
        Assert.NotEqual(classicRecipe.Hash, naturalRecipe.Hash);
    }

    [Fact]
    public void MissingSubmodels_AreNamedAndBlockSupport()
    {
        var recipe = Recipes("builtin.natural", WithEncoderAndExpression).First();

        Assert.False(recipe.Supported);
        var reason = Assert.Single(recipe.BlockingReasons, x => x.Contains("submodel"));
        Assert.Contains("duration", reason);
        Assert.Contains("vocoder", reason);
    }

    [Fact]
    public void UnmetPresetTrait_IsReportedAsMissingCapability_AndBlocksSupport()
    {
        // 質感 expressive_complex が求める style_conditioning を、戦略の能力が提供しない場合は未対応として報告する。
        var recipe = Recipes("builtin.expressive_complex", null,
            new HashSet<string>(["acoustic", "duration", "vocoder"])).First();

        Assert.Contains("style_conditioning", recipe.UnmetTraits);
        Assert.False(recipe.Supported);
        Assert.Contains(recipe.BlockingReasons, x => x.Contains("style_conditioning"));
    }

    [Fact]
    public void ConfigSwitchAlone_DoesNotMakeExpressiveSupported()
    {
        // 能力フラグを立てても、必須submodelが揃わなければ Recipe は対応済みにならない。
        var withoutFlag = Recipes("builtin.expressive_complex");
        Assert.DoesNotContain(withoutFlag, x => x.StrategyId == BuiltInSingingStrategies.ExpressiveId);

        var withFlag = Recipes("builtin.expressive_complex", WithEncoderAndExpression);
        var expressive = Assert.Single(withFlag, x => x.StrategyId == BuiltInSingingStrategies.ExpressiveId);
        Assert.False(expressive.Supported);
        Assert.Contains(expressive.BlockingReasons, x => x.Contains("submodel"));
    }

    [Fact]
    public void Resolve_RejectsNullArguments()
    {
        Assert.Throws<ArgumentNullException>(() => SingingRecipeResolver.Resolve(null!, null!, []));
    }
    [Fact]
    public void Gate_RefusesUnsupportedRecipe_WithJapaneseReasons()
    {
        var recipe = Recipes("builtin.natural", WithEncoderAndExpression).First();

        var error = Assert.Throws<InvalidOperationException>(() => SingingRecipeGate.RequireSupported(recipe));
        Assert.Contains("未対応のため学習を開始しません", error.Message);
        Assert.Contains("submodel", error.Message);
    }

    [Fact]
    public void Gate_AllowsSupportedRecipe()
    {
        var recipe = Recipes("builtin.natural", WithEncoderAndExpression,
            new HashSet<string>(["acoustic", "duration", "vocoder"])).First();
        Assert.True(recipe.Supported);

        SingingRecipeGate.RequireSupported(recipe);
    }
}

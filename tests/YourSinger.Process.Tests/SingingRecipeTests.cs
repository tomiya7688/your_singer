using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Singing;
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

    private static TexturePresetRecord Preset(string id) => new()
    {
        SchemaVersion = "1",
        PresetId = id,
        Version = "1.0.0",
        DisplayNameJa = id,
        DescriptionJa = id,
        SupportedTargets = ["singing"],
        Traits = [],
        RequiredCapabilityTags = [],
        PreferredStrategyTags = []
    };

    [Fact]
    public void ConfigHash_DiffersBetweenClassicAndExpressive_AndIsStable()
    {
        var classic = DiffSingerConfigRecipeCompiler.Compile(Preset("builtin.classic_synthetic"));
        var expressive = DiffSingerConfigRecipeCompiler.Compile(Preset("builtin.expressive_complex"));
        Assert.NotEqual(classic.ConfigHash, expressive.ConfigHash);
        Assert.False(classic.Overrides["use_breathiness_embed"]);
        Assert.True(expressive.Overrides["use_breathiness_embed"]);
        Assert.Equal(classic.ConfigHash, DiffSingerConfigRecipeCompiler.Compile(Preset("builtin.classic_synthetic")).ConfigHash);
    }

    // {
    //   "責務": {"Powerful_EnablesVoicingAndTensionEmbedsOnly": "builtin.powerful の設定差分が設計どおり Voicing/Tension だけを有効にすることを確かめる"},
    //   "補足": ["設計: docs/design/v1-training/diffsinger-preset-realization.md の D-D (powerful は Voicing/Tension の条件付け)"]
    // }
    [Fact]
    public void Powerful_EnablesVoicingAndTensionEmbedsOnly()
    {
        var result = DiffSingerConfigRecipeCompiler.Compile(Preset("builtin.powerful"));
        Assert.True(result.Overrides["use_voicing_embed"]);
        Assert.True(result.Overrides["use_tension_embed"]);
        Assert.False(result.Overrides["use_breathiness_embed"]);
        Assert.False(result.Overrides["use_energy_embed"]);
    }

    // {
    //   "責務": {"PowerfulOverlayYaml_SetsOfficialKeysFromRecipe": "builtin.powerful のRecipeから出したoverlay YAMLに、その overrides の公式キーが設定されていることを確かめる"},
    //   "補足": ["CPUのみ。Trainerは起動しない", "教師検査なし(availableTeachers が null)で作る"]
    // }
    [Fact]
    public void PowerfulOverlayYaml_SetsOfficialKeysFromRecipe()
    {
        var recipe = DiffSingerConfigRecipeCompiler.Compile(Preset("builtin.powerful"));
        var yaml = DiffSingerConfigRecipeCompiler.ToOverlayYaml(recipe);
        Assert.Contains("use_voicing_embed: true\n", yaml);
        Assert.Contains("use_tension_embed: true\n", yaml);
        Assert.Contains("use_breathiness_embed: false\n", yaml);
        Assert.Contains("use_energy_embed: false\n", yaml);
    }

    [Fact]
    public void BlockedRecipe_DoesNotProduceOverlayYaml()
    {
        var teachers = new HashSet<string>(["energy", "tension", "voicing"]);
        var recipe = DiffSingerConfigRecipeCompiler.Compile(Preset("builtin.expressive_complex"), teachers);
        Assert.False(recipe.Ready);
        Assert.Throws<InvalidOperationException>(() => DiffSingerConfigRecipeCompiler.ToOverlayYaml(recipe));
    }

    [Fact]
    public void MissingBreathinessTeacher_BlocksExpressive()
    {
        var teachers = new HashSet<string>(["energy", "tension", "voicing"]);
        var result = DiffSingerConfigRecipeCompiler.Compile(Preset("builtin.expressive_complex"), teachers);
        Assert.False(result.Ready);
        Assert.Contains(result.BlockingReasons, x => x.Contains("breathiness"));
    }

    [Fact]
    public void UnknownModPreset_IsBlocked_AndNotReplacedByNatural()
    {
        var result = DiffSingerConfigRecipeCompiler.Compile(Preset("acme.unknown"));
        Assert.False(result.Ready);
        var registered = DiffSingerConfigRecipeCompiler.Compile(Preset("acme.unknown"), null,
            new Dictionary<string, IReadOnlyDictionary<string, bool>> { ["acme.unknown"] = new Dictionary<string, bool> { ["use_energy_embed"] = true } });
        Assert.True(registered.Ready);
        var badKey = DiffSingerConfigRecipeCompiler.Compile(Preset("acme.unknown"), null,
            new Dictionary<string, IReadOnlyDictionary<string, bool>> { ["acme.unknown"] = new Dictionary<string, bool> { ["use_foo_embed"] = true } });
        Assert.False(badKey.Ready);
    }

    [Fact]
    public void OptionsHash_FollowsConfigContent_NotRecipeId()
    {
        var classic = Recipes("builtin.classic_synthetic", WithEncoderAndExpression).First().Stages[0].OptionsHash;
        var clean = Recipes("builtin.clean_controlled", WithEncoderAndExpression).First().Stages[0].OptionsHash;
        var natural = Recipes("builtin.natural", WithEncoderAndExpression).First().Stages[0].OptionsHash;
        Assert.Equal(clean, natural);
        Assert.Equal(classic, natural);
        var expressive = Recipes("builtin.expressive_complex", WithEncoderAndExpression).First().Stages[0].OptionsHash;
        Assert.NotEqual(natural, expressive);
    }

    // {
    //   "責務": {"RepositoryFile": "リポジトリ直下の相対パスを、実行ファイルの場所から上へたどって解決する"},
    //   "引数": {"relative": "リポジトリ直下からの相対パス"},
    //   "戻り値": {"path": "見つかったファイルの絶対パス。無ければ FileNotFoundException"}
    // }
    private static string RepositoryFile(string relative)
    {
        var directory = new DirectoryInfo(AppContext.BaseDirectory);
        while (directory is not null && !File.Exists(Path.Combine(directory.FullName, relative)))
            directory = directory.Parent;
        return Path.Combine(directory?.FullName ?? throw new FileNotFoundException(relative), relative);
    }

    // {
    //   "責務": {"OfficialEmbedDefaults": "固定版 acoustic.yaml の表現埋込キーの既定値を、リポジトリ内の原文抜粋から読む"},
    //   "戻り値": {"defaults": "キーと既定値(true/false)の辞書"},
    //   "エラー": {"FormatException": "値が true/false 以外の行がある場合"}
    // }
    private static Dictionary<string, bool> OfficialEmbedDefaults()
    {
        var path = RepositoryFile("tests/YourSinger.Process.Tests/Fixtures/diffsinger-v2.5.1-acoustic-embed-keys.yaml");
        return File.ReadAllLines(path)
            .Where(x => x.StartsWith("use_", StringComparison.Ordinal))
            .Select(x => x.Split(": ", 2))
            .ToDictionary(
                x => x[0],
                x => x[1] switch
                {
                    "true" => true,
                    "false" => false,
                    _ => throw new FormatException($"真偽値ではありません: {x[0]}: {x[1]}")
                },
                StringComparer.Ordinal);
    }

    [Fact]
    public void KnownKeys_MatchOfficialAcousticConfig_WithFalseDefaults()
    {
        var official = OfficialEmbedDefaults();
        Assert.Equal(
            DiffSingerConfigRecipeCompiler.KnownKeys.OrderBy(x => x, StringComparer.Ordinal),
            official.Keys.OrderBy(x => x, StringComparer.Ordinal));
        Assert.All(official, x => Assert.False(x.Value));
    }

    [Fact]
    public void ClassicConfigHash_EqualsOfficialDefaultConfigHash()
    {
        // classic_synthetic は表現埋込を有効にしないので、公式の既定値(全false)と同じ設定になる。
        var official = OfficialEmbedDefaults();
        var classic = DiffSingerConfigRecipeCompiler.Compile(Preset("builtin.classic_synthetic"));
        Assert.Equal(DiffSingerConfigRecipeCompiler.HashOf(official), classic.ConfigHash);
        Assert.Equal(official.OrderBy(x => x.Key, StringComparer.Ordinal), classic.Overrides.OrderBy(x => x.Key, StringComparer.Ordinal));
    }

    // {
    //   "責務": {"ConfigOverlay": "Recipeの設定overlayが、Trainerへ渡す形とhashになること、作れない・教師のないtrueを止めることを確認する"},
    //   "補足": ["CPUのみ。Trainerやworkerは起動しない", "実際の学習結果・音声の質感は対象外"]
    // }
    [Fact]
    public void OverlayPayload_NullRecipe_IsNull()
    {
        Assert.Null(DiffSingerTrainerService.ConfigOverlayPayload(null));
    }

    [Fact]
    public void OverlayPayload_ClassicRecipe_HasYamlAndSha256OfUtf8Bytes()
    {
        var recipe = DiffSingerConfigRecipeCompiler.Compile(Preset("builtin.classic_synthetic"));
        var payload = DiffSingerTrainerService.ConfigOverlayPayload(recipe);
        Assert.NotNull(payload);
        Assert.Equal(DiffSingerConfigRecipeCompiler.ToOverlayYaml(recipe), payload!.Value.Yaml);
        Assert.Equal(
            Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(payload.Value.Yaml))),
            payload.Value.Sha256);
    }

    [Fact]
    public void OverlayPayload_ExpressiveRecipe_IsRefused_BecauseTeacherFeaturesDoNotExistYet()
    {
        // 教師の特徴列は学習入力にまだ無いため、true を含むoverlayは渡さず明示的に止める。
        var teachers = new HashSet<string>(["breathiness", "energy", "tension", "voicing"]);
        var recipe = DiffSingerConfigRecipeCompiler.Compile(Preset("builtin.expressive_complex"), teachers);
        Assert.True(recipe.Ready);
        Assert.Throws<InvalidOperationException>(() => DiffSingerTrainerService.ConfigOverlayPayload(recipe));
    }

    [Fact]
    public void OverlayPayload_BlockedRecipe_IsRefused()
    {
        var recipe = DiffSingerConfigRecipeCompiler.Compile(Preset("builtin.expressive_complex"), new HashSet<string>());
        Assert.Throws<InvalidOperationException>(() => DiffSingerTrainerService.ConfigOverlayPayload(recipe));
    }

    [Fact]
    public void ReportedOverlayHash_MustMatchSentHash_AndAbsentWhenNotSent()
    {
        var sent = DiffSingerTrainerService.ConfigOverlayPayload(
            DiffSingerConfigRecipeCompiler.Compile(Preset("builtin.classic_synthetic")))!.Value.Sha256;
        using var matched = JsonDocument.Parse("{\"config_overlay_sha256\":\"" + sent + "\"}");
        DiffSingerTrainerService.VerifyReportedOverlayHash(matched.RootElement, sent);
        using var missing = JsonDocument.Parse("{}");
        Assert.Throws<InvalidOperationException>(() => DiffSingerTrainerService.VerifyReportedOverlayHash(missing.RootElement, sent));
        using var other = JsonDocument.Parse("{\"config_overlay_sha256\":\"0000\"}");
        Assert.Throws<InvalidOperationException>(() => DiffSingerTrainerService.VerifyReportedOverlayHash(other.RootElement, sent));
        DiffSingerTrainerService.VerifyReportedOverlayHash(missing.RootElement, null);
        Assert.Throws<InvalidOperationException>(() => DiffSingerTrainerService.VerifyReportedOverlayHash(other.RootElement, null));
    }
}

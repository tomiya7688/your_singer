using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

public sealed class DiffSingerTextureRecipeCompilerTests
{
    private static DiffSingerTextureFeatureEvidence Evidence(
        bool breath = true, bool voice = true, bool tension = true,
        bool variance = true, bool exporter = true, bool vocoder = true) =>
        new(breath, voice, tension, NoteTeacherMeasured: false,
            HasVarianceTrainer: variance, HasVarianceExporter: exporter,
            HasCompatibleVocoder: vocoder, HasDurationModel: true,
            HasAcousticTrainer: true, HasOpenUtauExporter: true);

    [Fact]
    public void ClassicAndExpressive_ProduceDifferentRecipesAndStageSets()
    {
        var classic = DiffSingerTextureRecipeCompiler.Compile("builtin.classic_synthetic", Evidence());
        var expressive = DiffSingerTextureRecipeCompiler.Compile("builtin.expressive_complex", Evidence());
        Assert.NotEqual(classic.RecipeId, expressive.RecipeId);
        Assert.NotEqual(classic.OptionsSha256, expressive.OptionsSha256);
        Assert.DoesNotContain("variance", classic.RequiredStages);
        Assert.Contains("variance", expressive.RequiredStages);
        Assert.False(classic.AcousticEmbeddings["use_breathiness_embed"]);
        Assert.True(expressive.AcousticEmbeddings["use_breathiness_embed"]);
        Assert.False(expressive.AcousticEmbeddings["use_energy_embed"]);
        Assert.False(expressive.VariancePredictors["predict_pitch"]);
    }

    [Theory]
    [InlineData("builtin.soft_breathy", true, true, false)]
    [InlineData("builtin.powerful", false, true, true)]
    [InlineData("builtin.natural", false, false, false)]
    public void Preset_UsesOnlyItsRequiredExpressionAxes(
        string preset, bool breath, bool voice, bool tension)
    {
        var recipe = DiffSingerTextureRecipeCompiler.Compile(preset, Evidence());
        Assert.Equal(breath, recipe.AcousticEmbeddings["use_breathiness_embed"]);
        Assert.Equal(voice, recipe.AcousticEmbeddings["use_voicing_embed"]);
        Assert.Equal(tension, recipe.AcousticEmbeddings["use_tension_embed"]);
        Assert.Equal(breath, recipe.VariancePredictors["predict_breathiness"]);
        Assert.Equal(voice, recipe.VariancePredictors["predict_voicing"]);
        Assert.Equal(tension, recipe.VariancePredictors["predict_tension"]);
    }

    [Fact]
    public void MissingMeasuredFeatures_NeverEnableUntrainedEmbeddings()
    {
        var recipe = DiffSingerTextureRecipeCompiler.Compile("builtin.expressive_complex",
            Evidence(breath: false, voice: false, tension: false));
        Assert.Equal("missing_requirements", recipe.Status);
        Assert.False(recipe.ConfigReady);
        Assert.False(recipe.AcousticEmbeddings["use_breathiness_embed"]);
        Assert.False(recipe.AcousticEmbeddings["use_voicing_embed"]);
        Assert.False(recipe.AcousticEmbeddings["use_tension_embed"]);
        Assert.Contains(recipe.MissingRequirements, x => x.Contains("Breathiness"));
        Assert.Contains(recipe.MissingRequirements, x => x.Contains("Voicing"));
        Assert.Contains(recipe.MissingRequirements, x => x.Contains("Tension"));
    }

    [Fact]
    public void MissingVarianceBackendAndVocoder_AreNotSilentlyIgnored()
    {
        var recipe = DiffSingerTextureRecipeCompiler.Compile("builtin.powerful",
            Evidence(variance: false, exporter: false, vocoder: false));
        Assert.False(recipe.ConfigReady);
        Assert.Contains(recipe.MissingRequirements, x => x.Contains("学習入口"));
        Assert.Contains(recipe.MissingRequirements, x => x.Contains("OpenUtau出力"));
        Assert.Contains(recipe.MissingRequirements, x => x.Contains("Vocoder"));
    }

    [Fact]
    public void Hash_IsStableForSameInputs_AndUnknownPresetIsRejected()
    {
        var a = DiffSingerTextureRecipeCompiler.Compile("builtin.natural", Evidence());
        var b = DiffSingerTextureRecipeCompiler.Compile("builtin.natural", Evidence());
        Assert.Equal(a.OptionsSha256, b.OptionsSha256);
        Assert.Equal(64, a.OptionsSha256.Length);
        Assert.Throws<ArgumentException>(() =>
            DiffSingerTextureRecipeCompiler.Compile("acme.unknown", Evidence()));
    }

    [Fact]
    public void ConfigReady_IsNotATrainingSuccessClaim()
    {
        var recipe = DiffSingerTextureRecipeCompiler.Compile("builtin.expressive_complex", Evidence());
        Assert.True(recipe.ConfigReady);
        Assert.Equal("config_ready", recipe.Status);
        Assert.Contains("verify", recipe.RequiredStages);
    }
}

using YourSinger.Data.Models;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// { 責務: [TrainingPlanPreviewTests: 目的・質感・素材量・初期化モードの組み合わせによる計画表示と、登録簿の共有を確認する] }
public sealed class TrainingPlanPreviewTests
{
    private static SpeakerDataInventory Inventory(double speech, double singing) => new()
    {
        SchemaVersion = "1",
        SpeakerId = "spk_a",
        DatasetFingerprint = "fp",
        CalculationVersion = "v",
        InventoryRevision = "rev",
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
            PitchBinsObserved = 4
        },
        IdentityReference = new IdentityReferenceInventory { EligibleSeconds = speech + singing, DistinctSources = 3 },
        MeasurementStatus = new() { ["duration"] = ConfidenceStatus.Measured },
        DerivedTags = []
    };

    private static string Text(TrainingTarget t, string? preset, SpeakerDataInventory inv, TrainingMode mode = TrainingMode.Auto) =>
        string.Join("\n", TrainingPlanPreview.Describe(new TrainingPlanContext(Path.Combine(Path.GetTempPath(), "ys-none-" + Guid.NewGuid())), t, preset, null, inv, mode));

    [Fact]
    public void SingingOnlyMaterial_TalkWithSyntheticTexture_ShowsTheSingingTimbreCandidateAndAllThreeAmounts()
    {
        var text = Text(TrainingTarget.Talk, "builtin.classic_synthetic", Inventory(0, 600));
        Assert.Contains("発話教師:", text);
        Assert.Contains("歌唱教師:", text);
        Assert.Contains("声質参照:", text);
        Assert.Contains("歌唱由来の声質によるトーク", text);
        Assert.Contains("不成立 " + BuiltInTalkStrategies.SpeechTeacherId, text);
    }

    [Fact]
    public void SpeechOnlyMaterial_SingingTarget_ShowsRejectionsWithoutSubstitutingAnotherMethod()
    {
        var text = Text(TrainingTarget.Singing, null, Inventory(900, 0));
        Assert.Contains("歌唱の質感: 自然(指定なし・既定)", text);
        Assert.Contains("不成立 " + BuiltInSingingStrategies.SingingTeacherId, text);
    }

    [Fact]
    public void RecommendedPlanChangesWithThePreset_AndTheSelectedModeIsShownAsIs()
    {
        var inventory = Inventory(900, 600);
        var natural = Text(TrainingTarget.Talk, "builtin.natural", inventory, TrainingMode.FromScratch);
        var synthetic = Text(TrainingTarget.Talk, "builtin.classic_synthetic", inventory, TrainingMode.FineTune);
        Assert.NotEqual(natural, synthetic);
        Assert.Contains("初期化モード: 最初から新規学習", natural);
        Assert.Contains("初期化モード: 追加学習", synthetic);
    }

    [Fact]
    public void UnknownPreset_IsExplainedAsAMessageNotAnException()
    {
        Assert.Contains("推奨計画を作れません", Text(TrainingTarget.Talk, "no.such_preset", Inventory(900, 0)));
    }

    [Fact]
    public void TheCurrentContextIsOneSharedInstanceAndTheLoaderUsesTheGivenRoot()
    {
        Assert.Same(TrainingPlanContext.Current, TrainingPlanContext.Current);
        var root = Path.Combine(Path.GetTempPath(), "ys-none-" + Guid.NewGuid());
        Assert.Equal(Path.GetFullPath(root), new TrainingPlanContext(root).Loader.ModsRoot);
    }

    [Fact]
    public void ModeChoiceIsPassedThroughToTheJobRequestUnchanged()
    {
        foreach (var mode in new[] { TrainingMode.Auto, TrainingMode.FineTune, TrainingMode.FromScratch })
        {
            var options = TrainingPlanSelection.BuildOptions(new TextureChoice("builtin.natural", "1.0.0", "l", "d"), mode)!;
            Assert.Equal(mode, options.Mode);
            Assert.Empty(options.BaseCheckpoints);
        }
    }

    // { 責務: [参考音声の表示行: 未選択は任意と示し、選択時は同じ話者・ジョブ保存を示す] }
    [Fact]
    public void DescribeReferenceAudio_ShowsOptionalAndJobSaveNote()
    {
        Assert.Equal("参考音声: 未選択(任意)", TrainingPlanPreview.DescribeReferenceAudio(null));
        var line = TrainingPlanPreview.DescribeReferenceAudio("/x/ref.wav");
        Assert.Contains("ref.wav", line);
        Assert.Contains("同じ話者", line);
        Assert.Contains("ジョブ作成時に複製・保存", line);
    }
}

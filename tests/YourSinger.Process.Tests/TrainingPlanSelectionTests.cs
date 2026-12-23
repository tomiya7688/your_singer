using YourSinger.Data.Models;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// { 責務: [TrainingPlanSelectionTests: 質感の選択肢・設定への変換・解決済み計画の日本語説明を確認する] }
public sealed class TrainingPlanSelectionTests
{
    [Fact]
    public void ChoicesAreLimitedToThePurposeAndShowUnsupportedStateWithoutHidingThem()
    {
        var registry = new TexturePresetRegistry();
        var talk = TrainingPlanSelection.Choices(registry, "talk");
        Assert.NotEmpty(talk);
        Assert.Contains(talk, x => x.PresetId == "builtin.natural");
        // 実現工程が無い質感も選択肢に残し、未対応と理由を示す(黙って別の質感に変えない)。
        var natural = talk.Single(x => x.PresetId == "builtin.natural");
        Assert.Contains("未対応", natural.Label);
        Assert.Contains("効果は保証されません", natural.Description);
        Assert.Empty(TrainingPlanSelection.Choices(registry, "other"));
    }

    [Fact]
    public void DefaultSelectionStaysNullAndAChoiceIsKeptExactly()
    {
        Assert.Null(TrainingPlanSelection.BuildOptions(null, TrainingMode.Auto));
        var choice = new TextureChoice("builtin.powerful", "1.0.0", "力強い", "説明");
        var options = TrainingPlanSelection.BuildOptions(choice, TrainingMode.FromScratch)!;
        Assert.Equal("builtin.powerful", options.Texture!.Preset);
        Assert.Equal("1.0.0", options.Texture.PresetVersion);
        Assert.Equal(TrainingMode.FromScratch, options.Mode);
        Assert.Equal(TrainingMode.FineTune, TrainingPlanSelection.BuildOptions(null, TrainingMode.FineTune)!.Mode);
        Assert.Equal("最初から新規学習", TrainingPlanSelection.ModeLabel(TrainingMode.FromScratch));
    }

    [Fact]
    public void ThePlanIsDescribedPerStageWithInitializationWarningsAndStopReasons()
    {
        var plan = new TrainingResolvedPlanRecord
        {
            ManifestHash = "h",
            InventoryRevision = "r",
            Executable = false,
            Stages =
            [
                new TrainingResolvedStageRecord
                {
                    StageId = "acoustic", OperationId = "o", Mode = "fine_tune",
                    Initialization = new TrainingInitialization
                    {
                        Type = TrainingJobVocabulary.PretrainedCheckpoint,
                        Components = [new TrainingInitializationComponent { Name = "base", Sha256 = "s", Path = "p" }]
                    }
                },
                new TrainingResolvedStageRecord
                {
                    StageId = "duration", OperationId = "o", Mode = "from_scratch",
                    Initialization = new TrainingInitialization { Type = TrainingJobVocabulary.RandomInitialization }
                }
            ],
            Warnings = ["素材が少なめです"],
            StopReasons = ["GPUが見つかりません"]
        };
        var text = string.Join("\n", TrainingPlanSelection.DescribePlan(plan));
        Assert.Contains("実行できません", text);
        Assert.Contains("acoustic: 追加学習 / 初期化: 学習済み重み(base)", text);
        Assert.Contains("duration: 最初から新規学習 / 初期化: ランダム初期化(新規)", text);
        Assert.Contains("注意: 素材が少なめです", text);
        Assert.Contains("停止理由: GPUが見つかりません", text);
    }

    [Fact]
    public void ALegacyJobIsDescribedAsHavingNoTrainingMethodAndANewJobShowsItsRequest()
    {
        TrainingJobRecord Job(TrainingMode? mode) => new()
        {
            JobId = "j",
            SpeakerId = "s",
            Target = TrainingTarget.Talk,
            DatasetFingerprint = "fp",
            RequestedTrainingMode = mode,
            RequestedTexture = mode is null ? null : new TrainingTextureRequest { Preset = "builtin.powerful" }
        };
        var registry = new TexturePresetRegistry();
        Assert.Contains("旧形式", string.Join("\n", TrainingPlanSelection.DescribeJob(Job(null), registry)));
        var text = string.Join("\n", TrainingPlanSelection.DescribeJob(Job(TrainingMode.FineTune), registry));
        // 利用者には内部IDではなく登録の表示名を出す。
        Assert.Contains("質感: 力強い / 初期化モード: 追加学習", text);
        Assert.DoesNotContain("builtin.", text);
        Assert.Contains("計画: 未解決", text);
    }

    [Fact]
    public void TextureNameShowsTheRegisteredNameAndNeverTheRawIdForUnknownPresets()
    {
        var registry = new TexturePresetRegistry();
        // 既定(指定なし)は自然として表示する。
        Assert.Equal("自然", TrainingPlanSelection.TextureName(registry, null));
        Assert.Equal("力強い", TrainingPlanSelection.TextureName(registry, "builtin.powerful"));
        Assert.Equal("力強い", TrainingPlanSelection.TextureName(registry, "powerful"));
        // 登録に無い質感は内部IDを出さず、その旨を表示する。
        Assert.Equal("登録にない質感", TrainingPlanSelection.TextureName(registry, "builtin.unknown_xyz"));
    }
}

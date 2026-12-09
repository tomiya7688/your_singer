using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// {
//   責務: [BuiltInTrainingCoverageTests: 全ての組み込み質感プリセットと組み込み学習戦略を、検証器と計画器に通して網羅的に確認する]
//   補足: [
//     行は BuiltInTexturePresets.All と各カタログの CreateRegistry().Entries から作るため、件数を手で持たない。
//     組み込みを追加すると、その分の行が自動で増え、通らなければ失敗する(網羅の欠落を防ぐ)。
//     学習モデル・実音声・実際の学習は対象外。計画の構成・検証・解決の経路だけを確認する。
//     能力の付与は、宣言された能力をテスト用に与えるだけで、その能力の実装を意味しない。
//   ]
// }
public sealed class BuiltInTrainingCoverageTests
{
    private const string Speaker = "spk_a";
    private static readonly HardwareInfo Gpu = new(true, 12000);

    // {
    //   責務: [PresetRows: 組み込み質感の全件を、テストの行(ID)として返す]
    //   戻り値: [rows: BuiltInTexturePresets.All から作った ID の行]
    // }
    public static TheoryData<string> PresetRows()
    {
        var rows = new TheoryData<string>();
        foreach (var preset in BuiltInTexturePresets.All) rows.Add(preset.PresetId);
        return rows;
    }

    // {
    //   責務: [StrategyRows: 歌唱・トークの組み込み戦略の全件を、テストの行(目的, ID)として返す]
    //   戻り値: [rows: 各カタログの登録簿から作った行]
    // }
    public static TheoryData<string, string> StrategyRows()
    {
        var rows = new TheoryData<string, string>();
        foreach (var target in new[] { "singing", "talk" })
            foreach (var entry in Catalog(target).Entries) rows.Add(target, entry.Strategy.StrategyId);
        return rows;
    }

    // {
    //   責務: [Catalog: 目的ごとの組み込み戦略の登録簿を、既定の能力で作る]
    //   引数: [target: singing か talk]
    //   戻り値: [registry: 組み込み戦略を登録済みの登録簿]
    // }
    private static TrainingStrategyRegistry Catalog(string target) =>
        target == "singing" ? BuiltInSingingStrategies.CreateRegistry() : BuiltInTalkStrategies.CreateRegistry();

    // {
    //   責務: [AvailableFor: 目的ごとに、この版で実在する能力の集合を返す]
    //   引数: [target: singing か talk]
    //   戻り値: [capabilities: 実装済みの能力の集合]
    // }
    private static IReadOnlySet<string> AvailableFor(string target) =>
        target == "singing" ? BuiltInSingingStrategies.AvailableCapabilities : BuiltInTalkStrategies.AvailableCapabilities;

    // {
    //   責務: [AllGranted: 目的の全戦略が宣言する能力をテスト用に与えた登録簿を作る]
    //   補足: [能力の実装は無い。戦略の条件判定と計画の構成だけを、能力不足と切り離して確認するために使う。]
    //   引数: [target: singing か talk]
    //   戻り値: [registry: 全能力を与えた登録簿]
    // }
    private static TrainingStrategyRegistry AllGranted(string target)
    {
        var capabilities = new HashSet<string>(AvailableFor(target), StringComparer.Ordinal);
        foreach (var entry in Catalog(target).Entries) capabilities.UnionWith(entry.Strategy.RequiredCapabilities);
        return target == "singing" ? BuiltInSingingStrategies.CreateRegistry(capabilities) : BuiltInTalkStrategies.CreateRegistry(capabilities);
    }

    // {
    //   責務: [Inventory: 話者の棚卸しを、役割と指標ごとの値から作る]
    //   引数: [values: (role, metric, value) の並び。指定しないものは 0]
    //   戻り値: [inventory: 同一話者の棚卸し(duration は測定済み)]
    // }
    private static SpeakerDataInventory Inventory(params (string Role, string Metric, double Value)[] values)
    {
        double V(string role, string metric) => values.Where(x => x.Role == role && x.Metric == metric).Select(x => x.Value).DefaultIfEmpty(0).Last();
        return new()
        {
            SchemaVersion = "1",
            SpeakerId = Speaker,
            DatasetFingerprint = "fp",
            CalculationVersion = "v",
            InventoryRevision = "rev",
            Speech = new SpeechInventory
            {
                RawSeconds = V("speech_teacher", "eligible_seconds"),
                EligibleSeconds = V("speech_teacher", "eligible_seconds"),
                DistinctRecordings = (int)V("speech_teacher", "distinct_sources"),
                IndependentUtterances = (int)V("speech_teacher", "independent_utterances"),
                TranscriptUsableCount = (int)V("speech_teacher", "independent_utterances"),
                PhonemeCoverageCount = (int)V("speech_teacher", "phoneme_coverage_count")
            },
            Singing = new SingingInventory
            {
                RawSeconds = V("singing_teacher", "eligible_seconds"),
                EligibleSeconds = V("singing_teacher", "eligible_seconds"),
                DistinctRecordings = (int)V("singing_teacher", "distinct_sources"),
                IndependentPhrases = (int)V("singing_teacher", "independent_phrases"),
                PitchBinsObserved = (int)V("singing_teacher", "pitch_bins_observed")
            },
            IdentityReference = new IdentityReferenceInventory
            {
                EligibleSeconds = V("identity_reference", "eligible_seconds"),
                DistinctSources = (int)V("identity_reference", "distinct_sources")
            },
            MeasurementStatus = new() { ["duration"] = ConfidenceStatus.Measured },
            DerivedTags = []
        };
    }

    // {
    //   責務: [SatisfyingInventory: 戦略の全要件を満たす棚卸しを作る(その戦略の対象データ)]
    //   引数: [strategy: 対象の戦略]
    //   戻り値: [inventory: 要件の役割・指標に、要件の値をそのまま入れた棚卸し]
    // }
    private static SpeakerDataInventory SatisfyingInventory(TrainingStrategyDescriptor strategy) =>
        Inventory([.. strategy.Requirements.Select(x => (x.Role, x.Metric, x.Value))]);

    // {
    //   責務: [WrongProfileInventory: 戦略が要求しない役割にだけ素材を持つ棚卸しを作る(取り違えた素材)]
    //   引数: [strategy: 対象の戦略]
    //   戻り値: [inventory: 要求される役割は 0、要求されない役割は十分な量]
    // }
    private static SpeakerDataInventory WrongProfileInventory(TrainingStrategyDescriptor strategy)
    {
        var required = strategy.Requirements.Select(x => x.Role).ToHashSet(StringComparer.Ordinal);
        var other = TrainingStrategyVocabulary.Roles.Where(x => !required.Contains(x)).ToArray();
        var values = new List<(string Role, string Metric, double Value)>();
        foreach (var role in other)
            foreach (var metric in TrainingStrategyVocabulary.Metrics) values.Add((role, metric, 100000));
        return Inventory([.. values]);
    }

    // {
    //   責務: [PresetFor: 戦略の対象プリセットを選ぶ(宣言があればその先頭、無ければ既定の自然な質感)]
    //   引数: [strategy: 対象の戦略]
    //   戻り値: [presetId: 計画に使う質感の ID]
    // }
    private static string PresetFor(TrainingStrategyDescriptor strategy) =>
        strategy.SupportedPresetIds.FirstOrDefault() ?? "builtin.natural";

    // {
    //   責務: [CheckpointsFor: 目的の学習工程が要求する初期重みを、有効な状態で作る]
    //   引数: [target: singing か talk]
    //   戻り値: [checkpoints: 学習工程の初期重み(実ファイルではなく検証用の記録)]
    // }
    private static ResolverCheckpoint[] CheckpointsFor(string target) => target == "singing"
        ? [new("acoustic", "pretrained/acoustic.ckpt", "aa", "aa", true, TrainingBackendCatalog.SingingRevision)]
        : new[] { "G_0.safetensors", "D_0.safetensors", "DUR_0.safetensors" }
            .Select(name => new ResolverCheckpoint(name, $"pretrained/{name}", "aa", "aa", true, TrainingBackendCatalog.TalkRevision)).ToArray();

    // {
    //   責務: [PlanView: 計画の結果のうち検証に使う部分を、目的によらず同じ形で持つ]
    //   フィールド: [
    //     PresetStatus: 質感の状態, Candidates: 候補の戦略ID→工程ID, Rejected: 不採用の戦略ID→理由,
    //     Warnings: 警告, ResolverCandidates: モード解決へ渡す候補
    //   ]
    // }
    private sealed record PlanView(
        string PresetStatus, Dictionary<string, IReadOnlyList<string>> Candidates, Dictionary<string, IReadOnlyList<string>> Rejected,
        IReadOnlyList<string> Warnings, IReadOnlyList<ResolverCandidate> ResolverCandidates);

    // {
    //   責務: [PlanFor: 目的に応じた計画器で計画し、結果を PlanView にする]
    //   引数: [target: singing か talk, registry: 戦略の登録簿, presetId: 質感, inventory: 棚卸し, references: 参考区間(同一話者)]
    //   戻り値: [view: 計画の結果]
    //   エラー: [計画器が拒否したとき ArgumentException をそのまま流す]
    // }
    private static PlanView PlanFor(string target, TrainingStrategyRegistry registry, string presetId, SpeakerDataInventory inventory,
        IEnumerable<string>? references = null, string referenceSpeaker = Speaker)
    {
        var segments = (references ?? []).ToArray();
        if (target == "singing")
        {
            var plan = new SingingTrainingStrategyPlanner(registry, new TexturePresetRegistry()).Plan(new SingingPlanRequest(
                Speaker, presetId, null, inventory, [.. segments.Select(x => new SingingReferenceSegment(x, referenceSpeaker))]));
            return new PlanView(plan.PresetStatus,
                plan.Candidates.ToDictionary(x => x.Reference.StrategyId, x => (IReadOnlyList<string>)[.. x.Stages.Select(s => s.StageId)]),
                plan.Rejected.ToDictionary(x => x.StrategyId, x => (IReadOnlyList<string>)x.Reasons),
                plan.Warnings, [.. plan.Candidates.Select(ResolverCandidate.From)]);
        }
        var talk = new TalkTrainingStrategyPlanner(registry, new TexturePresetRegistry()).Plan(new TalkPlanRequest(
            Speaker, presetId, null, inventory, [.. segments.Select(x => new TalkReferenceSegment(x, referenceSpeaker))]));
        return new PlanView(talk.PresetStatus,
            talk.Candidates.ToDictionary(x => x.Reference.StrategyId, x => (IReadOnlyList<string>)[.. x.Stages.Select(s => s.StageId)]),
            talk.Rejected.ToDictionary(x => x.StrategyId, x => (IReadOnlyList<string>)x.Reasons),
            talk.Warnings, [.. talk.Candidates.Select(ResolverCandidate.From)]);
    }

    // {
    //   責務: [ToPresetJson: 質感の記録を preset.json の形(snake_case)の文字列にする]
    //   引数: [preset: 質感の記録]
    //   戻り値: [json: TexturePresetValidator.Parse に渡せる文字列]
    // }
    private static string ToPresetJson(TexturePresetRecord preset) => JsonSerializer.Serialize(new Dictionary<string, object>
    {
        ["schema_version"] = preset.SchemaVersion,
        ["preset_id"] = preset.PresetId,
        ["version"] = preset.Version,
        ["display_name_ja"] = preset.DisplayNameJa,
        ["description_ja"] = preset.DescriptionJa,
        ["supported_targets"] = preset.SupportedTargets,
        ["traits"] = preset.Traits,
        ["required_capability_tags"] = preset.RequiredCapabilityTags,
        ["preferred_strategy_tags"] = preset.PreferredStrategyTags
    });

    // {
    //   責務: [ToStrategyJson: 戦略の宣言を strategy.json の形(snake_case)の文字列にする]
    //   引数: [strategy: 戦略の宣言]
    //   戻り値: [json: TrainingStrategyValidator.Parse に渡せる文字列]
    // }
    private static string ToStrategyJson(TrainingStrategyDescriptor strategy) => JsonSerializer.Serialize(new Dictionary<string, object>
    {
        ["schema_version"] = strategy.SchemaVersion,
        ["strategy_id"] = strategy.StrategyId,
        ["version"] = strategy.Version,
        ["display_name_ja"] = strategy.DisplayNameJa,
        ["description_ja"] = strategy.DescriptionJa,
        ["supported_targets"] = strategy.SupportedTargets,
        ["supported_preset_ids"] = strategy.SupportedPresetIds,
        ["requirements"] = strategy.Requirements.Select(x => new Dictionary<string, object>
        {
            ["role"] = x.Role,
            ["metric"] = x.Metric,
            ["op"] = x.Op,
            ["value"] = x.Value
        }).ToArray(),
        ["required_capabilities"] = strategy.RequiredCapabilities,
        ["stages"] = strategy.Stages.Select(x => new Dictionary<string, object>
        {
            ["id"] = x.Id,
            ["operation_id"] = x.OperationId,
            ["depends_on"] = x.DependsOn,
            ["input_roles"] = x.InputRoles,
            ["output_types"] = x.OutputTypes
        }).ToArray(),
        ["expected_output_types"] = strategy.ExpectedOutputTypes
    });

    // ----- 質感プリセット -----

    [Fact]
    // {
    //   責務: [PresetList_IsNonEmptyAndHasUniqueBuiltInIds: 組み込み質感の一覧が空でなく、IDが一意で builtin. 始まりであることを確認する]
    // }
    public void PresetList_IsNonEmptyAndHasUniqueBuiltInIds()
    {
        var ids = BuiltInTexturePresets.All.Select(x => x.PresetId).ToArray();
        Assert.NotEmpty(ids);
        Assert.Equal(ids.Length, ids.Distinct(StringComparer.Ordinal).Count());
        Assert.All(ids, x => Assert.StartsWith("builtin.", x, StringComparison.Ordinal));
    }

    [Theory]
    [MemberData(nameof(PresetRows))]
    // {
    //   責務: [Preset_ValidatesWithTexturePresetValidator: 組み込み質感を preset.json の形にして検証器に通し、内容が変わらないことを確認する]
    //   引数: [presetId: 組み込み質感のID]
    //   エラー: [検証器が拒否したとき、テストは失敗する]
    // }
    public void Preset_ValidatesWithTexturePresetValidator(string presetId)
    {
        var preset = BuiltInTexturePresets.All.Single(x => x.PresetId == presetId);
        var parsed = TexturePresetValidator.Parse(ToPresetJson(preset));
        Assert.Equal(TexturePresetValidator.Hash(preset), TexturePresetValidator.Hash(parsed));
    }

    [Theory]
    [MemberData(nameof(PresetRows))]
    // {
    //   責務: [Preset_IsRegisteredAsBuiltInAndSelectableForEachSupportedTarget: 組み込み登録・状態・対応する target での選択を確認する]
    //   引数: [presetId: 組み込み質感のID]
    //   補足: [状態は unsupported を期待する。実現する学習工程を登録したら、この期待を意図して更新する]
    // }
    public void Preset_IsRegisteredAsBuiltInAndSelectableForEachSupportedTarget(string presetId)
    {
        var registry = new TexturePresetRegistry();
        var entry = registry.Find(presetId) ?? throw new InvalidOperationException($"登録されていません: {presetId}");
        Assert.Equal(TexturePresetSource.BuiltIn, entry.Source);
        // この版では実現する学習工程を登録していないため、全て unsupported と表示する(実現の保証は無い)。
        Assert.Equal(TexturePresetStatus.Unsupported, entry.Status);
        var references = RequiresSameSpeakerReference(entry.Preset) ? new[] { "seg_1" } : [];
        foreach (var target in entry.Preset.SupportedTargets)
        {
            var (request, selected) = registry.Select(presetId, null, target, references);
            Assert.Equal(presetId, request.Preset);
            Assert.Equal(entry.Hash, selected.Hash);
        }
    }

    [Theory]
    [MemberData(nameof(PresetRows))]
    // {
    //   責務: [Preset_PlanIsAcceptedOnEveryTargetItSupports: 対応する全 target で、計画器が質感を拒否せず計画することを確認する]
    //   引数: [presetId: 組み込み質感のID]
    //   エラー: [計画器が拒否したとき、テストは失敗する]
    // }
    public void Preset_PlanIsAcceptedOnEveryTargetItSupports(string presetId)
    {
        var preset = BuiltInTexturePresets.All.Single(x => x.PresetId == presetId);
        var references = RequiresSameSpeakerReference(preset) ? new[] { "seg_1" } : [];
        var inventory = Inventory(("speech_teacher", "eligible_seconds", 900), ("speech_teacher", "independent_utterances", 300),
            ("singing_teacher", "eligible_seconds", 900), ("singing_teacher", "independent_phrases", 200),
            ("singing_teacher", "pitch_bins_observed", 4));
        foreach (var target in preset.SupportedTargets)
        {
            var view = PlanFor(target, Catalog(target), presetId, inventory, references);
            Assert.Equal(TexturePresetStatus.Unsupported, view.PresetStatus);
        }
    }

    [Theory]
    [MemberData(nameof(PresetRows))]
    // {
    //   責務: [Preset_RequiredReferenceIsEnforcedByBothPlanners: same_speaker_reference を必要とする質感は、参考区間が無い・別話者で両計画器が拒否することを確認する]
    //   引数: [presetId: 組み込み質感のID]
    //   エラー: [必要な参考区間の拒否が起きないとき、テストは失敗する]
    // }
    public void Preset_RequiredReferenceIsEnforcedByBothPlanners(string presetId)
    {
        var preset = BuiltInTexturePresets.All.Single(x => x.PresetId == presetId);
        var inventory = Inventory(("speech_teacher", "eligible_seconds", 900), ("singing_teacher", "eligible_seconds", 900),
            ("singing_teacher", "independent_phrases", 200), ("singing_teacher", "pitch_bins_observed", 4));
        foreach (var target in preset.SupportedTargets)
        {
            if (RequiresSameSpeakerReference(preset))
            {
                // 参考区間が無ければ拒否し、別話者の区間も拒否する。同一話者の区間があれば受理する。
                Assert.Throws<ArgumentException>(() => PlanFor(target, Catalog(target), presetId, inventory));
                Assert.Throws<ArgumentException>(() => PlanFor(target, Catalog(target), presetId, inventory, ["seg_1"], "spk_other"));
                Assert.NotNull(PlanFor(target, Catalog(target), presetId, inventory, ["seg_1"]));
            }
            else
            {
                Assert.NotNull(PlanFor(target, Catalog(target), presetId, inventory));
            }
        }
    }

    [Theory]
    [MemberData(nameof(PresetRows))]
    // {
    //   責務: [Preset_RequiredControlTagsAreNotSilentlyTreatedAsFullySupported: 候補が提供しない必須の能力タグは、能力名を含む警告で示すことを確認する]
    //   引数: [presetId: 組み込み質感のID]
    //   補足: [拒否はしない。完全対応ではないことを警告で示す(learning-strategy-protocol.md §3)]
    // }
    public void Preset_RequiredControlTagsAreNotSilentlyTreatedAsFullySupported(string presetId)
    {
        var preset = BuiltInTexturePresets.All.Single(x => x.PresetId == presetId);
        var controls = preset.RequiredCapabilityTags.Where(x => x != "same_speaker_reference").ToArray();
        var references = RequiresSameSpeakerReference(preset) ? new[] { "seg_1" } : [];
        var inventory = Inventory(("speech_teacher", "eligible_seconds", 900), ("speech_teacher", "independent_utterances", 300),
            ("singing_teacher", "eligible_seconds", 900), ("singing_teacher", "independent_phrases", 200),
            ("singing_teacher", "pitch_bins_observed", 4));
        foreach (var target in preset.SupportedTargets)
        {
            var view = PlanFor(target, Catalog(target), presetId, inventory, references);
            // 必要な能力を候補の戦略が宣言しない場合、その能力名を含む警告を必ず出す。
            var provided = view.Candidates.Keys.SelectMany(id => Catalog(target).Find(id)?.Strategy.RequiredCapabilities ?? []).ToHashSet();
            foreach (var control in controls.Where(x => !provided.Contains(x)))
                Assert.Contains(view.Warnings, w => w.Contains(control, StringComparison.Ordinal));
        }
    }

    // ----- 学習戦略 -----

    [Theory]
    [MemberData(nameof(StrategyRows))]
    // {
    //   責務: [Strategy_ValidatesWithTrainingStrategyValidator: 組み込み戦略を strategy.json の形にして検証器に通し、内容が変わらないことを確認する]
    //   引数: [target: singing か talk, strategyId: 組み込み戦略のID]
    //   エラー: [検証器が拒否したとき、テストは失敗する]
    // }
    public void Strategy_ValidatesWithTrainingStrategyValidator(string target, string strategyId)
    {
        var strategy = Catalog(target).Find(strategyId)!.Strategy;
        var parsed = TrainingStrategyValidator.Parse(ToStrategyJson(strategy));
        Assert.Equal(TrainingStrategyValidator.Hash(strategy), TrainingStrategyValidator.Hash(parsed));
    }

    [Theory]
    [MemberData(nameof(StrategyRows))]
    // {
    //   責務: [Strategy_StageGraphIsAValidDagWithDeclaredRolesAndOutputs: 段の依存が有向非巡回で、役割・出力が語彙と操作に一致し、終端が検証を行うことを確認する]
    //   引数: [target: singing か talk, strategyId: 組み込み戦略のID]
    //   エラー: [いずれかの検査に違反したとき、テストは失敗する]
    // }
    public void Strategy_StageGraphIsAValidDagWithDeclaredRolesAndOutputs(string target, string strategyId)
    {
        var strategy = Catalog(target).Find(strategyId)!.Strategy;
        var operations = target == "singing" ? BuiltInSingingStrategies.CreateOperations() : BuiltInTalkStrategies.CreateOperations();
        TrainingStrategyValidator.ValidateDag(strategy, operations);

        var ids = strategy.Stages.Select(x => x.Id).ToHashSet(StringComparer.Ordinal);
        foreach (var stage in strategy.Stages)
        {
            Assert.All(stage.DependsOn, x => Assert.Contains(x, ids));
            Assert.All(stage.InputRoles, x => Assert.Contains(x, TrainingStrategyVocabulary.Roles));
            Assert.All(stage.OutputTypes, x => Assert.Contains(x, TrainingStrategyVocabulary.StageOutputTypes));
        }

        // 循環が無いことを、トポロジカル順で全工程が並ぶことで確認する。
        var remaining = strategy.Stages.ToDictionary(x => x.Id, x => x.DependsOn.ToHashSet(StringComparer.Ordinal), StringComparer.Ordinal);
        var ordered = 0;
        while (remaining.Count > 0)
        {
            var ready = remaining.Where(x => x.Value.Count == 0).Select(x => x.Key).ToArray();
            Assert.NotEmpty(ready);
            foreach (var id in ready) remaining.Remove(id);
            foreach (var deps in remaining.Values) deps.ExceptWith(ready);
            ordered += ready.Length;
        }
        Assert.Equal(strategy.Stages.Count, ordered);

        // 終端の工程は検証を行い、期待する出力とモデル成果物を作る。
        var dependedOn = strategy.Stages.SelectMany(x => x.DependsOn).ToHashSet(StringComparer.Ordinal);
        var sinks = strategy.Stages.Where(x => !dependedOn.Contains(x.Id)).ToArray();
        Assert.NotEmpty(sinks);
        Assert.All(sinks, x => Assert.Contains("verification_report", x.OutputTypes));
        var produced = strategy.Stages.SelectMany(x => x.OutputTypes).ToHashSet(StringComparer.Ordinal);
        Assert.Contains("model_artifact", produced);
        Assert.All(strategy.ExpectedOutputTypes, x => Assert.Contains(x, produced));
    }

    [Theory]
    [MemberData(nameof(StrategyRows))]
    // {
    //   責務: [Strategy_RegistryStatusFollowsItsRequiredCapabilities: 登録の状態が、必要な能力の実装状況と一致することを確認する]
    //   引数: [target: singing か talk, strategyId: 組み込み戦略のID]
    //   エラー: [状態と能力の実装状況が一致しないとき、テストは失敗する]
    // }
    public void Strategy_RegistryStatusFollowsItsRequiredCapabilities(string target, string strategyId)
    {
        var entry = Catalog(target).Find(strategyId)!;
        var missing = entry.Strategy.RequiredCapabilities.Where(x => !AvailableFor(target).Contains(x)).ToArray();
        if (missing.Length == 0)
        {
            Assert.Equal(TexturePresetStatus.Available, entry.Status);
        }
        else
        {
            Assert.Equal(TexturePresetStatus.Unsupported, entry.Status);
            Assert.All(missing, x => Assert.Contains(x, entry.Reason));
        }
    }

    [Theory]
    [MemberData(nameof(StrategyRows))]
    // {
    //   責務: [Strategy_IsPlannedUnderItsMatchingDataProfile: 全能力を与えた計画で、要件を満たす素材から候補が出て、工程の順序が宣言どおりであることを確認する]
    //   引数: [target: singing か talk, strategyId: 組み込み戦略のID]
    //   エラー: [候補が出ないか工程の順序が違うとき、テストは失敗する]
    // }
    public void Strategy_IsPlannedUnderItsMatchingDataProfile(string target, string strategyId)
    {
        var strategy = AllGranted(target).Find(strategyId)!.Strategy;
        var view = PlanFor(target, AllGranted(target), PresetFor(strategy), SatisfyingInventory(strategy));
        Assert.Contains(strategyId, view.Candidates.Keys);
        var stages = view.Candidates[strategyId];
        Assert.Equal(strategy.Stages.Select(x => x.Id), stages);
    }

    [Theory]
    [MemberData(nameof(StrategyRows))]
    // {
    //   責務: [Strategy_WithoutItsCapabilitiesIsRejectedWithTheMissingCapabilityNamed: 実装の無い能力を要求する戦略は、不足した能力名を理由にして不採用にすることを確認する]
    //   引数: [target: singing か talk, strategyId: 組み込み戦略のID]
    //   エラー: [不足した能力が理由に無い、または候補に残るとき、テストは失敗する]
    // }
    public void Strategy_WithoutItsCapabilitiesIsRejectedWithTheMissingCapabilityNamed(string target, string strategyId)
    {
        var strategy = Catalog(target).Find(strategyId)!.Strategy;
        var view = PlanFor(target, Catalog(target), PresetFor(strategy), SatisfyingInventory(strategy));
        var missing = strategy.RequiredCapabilities.Where(x => !AvailableFor(target).Contains(x)).ToArray();
        if (missing.Length == 0)
        {
            Assert.Contains(strategyId, view.Candidates.Keys);
        }
        else
        {
            Assert.DoesNotContain(strategyId, view.Candidates.Keys);
            Assert.Contains(strategyId, view.Rejected.Keys);
            Assert.All(missing, x => Assert.Contains(view.Rejected[strategyId], r => r.Contains(x, StringComparison.Ordinal)));
        }
    }

    [Theory]
    [MemberData(nameof(StrategyRows))]
    // {
    //   責務: [Strategy_IsRejectedForAMismatchedDataProfile: 要求しない役割の素材や素材の無い棚卸しでは、戦略が候補にならないことを確認する]
    //   引数: [target: singing か talk, strategyId: 組み込み戦略のID]
    //   エラー: [取り違えた素材で候補になったとき、テストは失敗する]
    // }
    public void Strategy_IsRejectedForAMismatchedDataProfile(string target, string strategyId)
    {
        var strategy = AllGranted(target).Find(strategyId)!.Strategy;
        var wrong = WrongProfileInventory(strategy);
        var view = PlanFor(target, AllGranted(target), PresetFor(strategy), wrong);
        Assert.DoesNotContain(strategyId, view.Candidates.Keys);
        Assert.NotEmpty(view.Rejected[strategyId]);

        var empty = PlanFor(target, AllGranted(target), PresetFor(strategy), Inventory());
        Assert.DoesNotContain(strategyId, empty.Candidates.Keys);
    }

    [Theory]
    [MemberData(nameof(StrategyRows))]
    // {
    //   責務: [Strategy_IsRejectedForTheOtherTargetEvenWithAMatchingProfile: 別の target では、素材が揃っていても戦略が対象外になることを確認する]
    //   引数: [target: 戦略の本来の target, strategyId: 組み込み戦略のID]
    //   エラー: [対象外の理由が無いとき、テストは失敗する]
    // }
    public void Strategy_IsRejectedForTheOtherTargetEvenWithAMatchingProfile(string target, string strategyId)
    {
        var entry = AllGranted(target).Find(strategyId)!;
        var other = target == "singing" ? "talk" : "singing";
        var fit = StrategyFitEvaluator.Evaluate(entry, SatisfyingInventory(entry.Strategy), other, null);
        Assert.Equal(StrategyOutcome.Unmet, fit.Outcome);
        Assert.Contains(fit.UnmetReasons, x => x.Contains(other, StringComparison.Ordinal));
    }

    [Theory]
    [MemberData(nameof(StrategyRows))]
    // {
    //   責務: [Strategy_IsAcceptedByTheModeResolverWhenPlanned: 計画された候補をモード解決が受理し、実行不可なら理由を持つことを確認する]
    //   引数: [target: singing か talk, strategyId: 組み込み戦略のID]
    //   エラー: [解決が例外を投げる、工程数が違う、または理由なしに不採用になったとき、テストは失敗する]
    // }
    public void Strategy_IsAcceptedByTheModeResolverWhenPlanned(string target, string strategyId)
    {
        var strategy = AllGranted(target).Find(strategyId)!.Strategy;
        var presetId = PresetFor(strategy);
        // 統合後の歌唱由来の声質の経路は発話教師で基本を学習するため、戦略の要求に加えて発話教師を満たす。
        // 戦略の要求に発話教師が無いことは別の不整合であり、この試験では経路の受理だけを確認する。
        var inventory = Inventory([.. strategy.Requirements.Select(x => (x.Role, x.Metric, x.Value)),
            ("speech_teacher", "eligible_seconds", 600.0)]);
        var view = PlanFor(target, AllGranted(target), presetId, inventory);
        var candidate = view.ResolverCandidates.Single(x => x.Reference.StrategyId == strategyId);
        var resolved = TrainingModeResolver.Resolve(new ModeResolutionRequest(
            target, Speaker, new TrainingTextureRequest { Preset = presetId }, inventory, TrainingMode.Auto,
            [candidate], Gpu, CheckpointsFor(target), 7));
        Assert.Equal(target, resolved.Target);
        Assert.Equal(strategy.Stages.Count, resolved.Stages.Count);
        // 実行できない場合は理由を必ず持つ(黙って不採用にしない)。
        Assert.True(resolved.Executable || resolved.Rejected.Count > 0);
    }

    // {
    //   責務: [RequiresSameSpeakerReference: 質感が同一話者の参考区間を必要とするか]
    //   引数: [preset: 質感]
    //   戻り値: [required: same_speaker_reference を必要とするなら true]
    // }
    private static bool RequiresSameSpeakerReference(TexturePresetRecord preset) =>
        preset.RequiredCapabilityTags.Contains("same_speaker_reference", StringComparer.Ordinal);
}

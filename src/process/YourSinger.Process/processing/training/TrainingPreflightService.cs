using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Data.Repositories;

namespace YourSinger.Process.Processing.Training;

// {
//   責務: [PreflightEnvironment: Preflight が参照する実行環境(GPU・初期重み・提供済みの歌唱 submodel)を運ぶ]
//   フィールド: [Hardware: GPUとVRAM / Checkpoints: 初期重みとして使える既存ファイル / ProvidedSingingSubmodels: 環境が実際に提供する歌唱 submodel。null なら組み込み既定(BuiltInSingingStrategies.AvailableSubmodels)]
//   補足: [
//     ProvidedSingingSubmodels は呼び出し側が実測した値だけを渡す。設定ファイルのスイッチで提供済みにしない。
//     提供されていない必須 submodel がある歌唱計画は、学習を始めない理由として残る。
//   ]
// }
public sealed record PreflightEnvironment(
    HardwareInfo Hardware, IReadOnlyList<ResolverCheckpoint> Checkpoints, IReadOnlySet<string>? ProvidedSingingSubmodels = null);

// {
//   責務: [TrainingPreflightService: ジョブの目的・質感・棚卸しから学習計画を解決し、結果をジョブに固定する]
//   フィールド: [_talk/_singing: 用途別のプランナー, _jobRepository: ジョブの永続化]
//   処理: [1: 旧ジョブ・実行済みジョブを拒否する 2: 用途別プランナーで候補を作る 3: TrainingModeResolver で解決する 4: 結果を保存する]
//   補足: [
//     解決できない構成でも結果(停止理由つき)を保存し、学習は始めない。ジョブの目的と質感は変更しない。
//     解決後に素材の棚卸しが変わった場合は RequireExecutable が失敗し、再度 Preflight が必要になる。
//   ]
// }
public sealed class TrainingPreflightService(
    TalkTrainingStrategyPlanner talk, SingingTrainingStrategyPlanner singing, TrainingJobRepository jobRepository)
{
    // {
    //   責務: [PreflightAsync: 指定ジョブの学習計画を解決し、ResolvedPlan として保存する]
    //   引数: [workspace: 作業領域, batchId/jobId: 対象ジョブ, inventory: 同一話者の最新の棚卸し, environment: GPUと初期重み]
    //   戻り値: [plan: 保存した解決結果(Executable=false なら学習を始めない)]
    //   エラー: [旧ジョブ・Pending以外・話者の不一致・ジョブが無い場合に InvalidOperationException]
    // }
    public async Task<TrainingResolvedPlanRecord> PreflightAsync(
        ProjectWorkspace workspace, string batchId, string jobId, SpeakerDataInventory inventory,
        PreflightEnvironment environment, CancellationToken cancellationToken = default)
    {
        var batch = await jobRepository.LoadBatchAsync(workspace, batchId, cancellationToken)
            ?? throw new InvalidOperationException("学習ジョブのバッチがありません。");
        var job = batch.Jobs.FirstOrDefault(x => x.JobId == jobId)
            ?? throw new InvalidOperationException("学習ジョブがありません。");
        if (job.IsLegacyWithoutTrainingContract)
            throw new InvalidOperationException("学習方式の契約を持たない旧ジョブです。新しいジョブを作成してください。");
        if (job.State != TrainingJobState.Pending)
            throw new InvalidOperationException("実行前(Pending)のジョブだけPreflightできます。");
        if (inventory.SpeakerId != job.SpeakerId)
            throw new InvalidOperationException("棚卸しの話者がジョブの話者と一致しません。");

        var target = job.Target == TrainingTarget.Talk ? "talk" : "singing";
        var texture = job.RequestedTexture!;
        var (candidates, plannerReasons) = target == "talk"
            ? TalkCandidates(job, texture, inventory)
            : SingingCandidates(job, texture, inventory, environment.ProvidedSingingSubmodels);
        var resolved = TrainingModeResolver.Resolve(new ModeResolutionRequest(
            target, job.SpeakerId, texture, inventory, job.RequestedTrainingMode!.Value, candidates,
            environment.Hardware, environment.Checkpoints, job.Seed));
        var record = ToRecord(resolved, plannerReasons);
        // D-35: 解決結果の正規JSONのhashを計画と一緒に保存し、実行前後で計画が変わっていないかの照合に使えるようにする。
        record.PlanHash = TrainingPlanHash.Compute(record);
        job.ResolvedPlan = record;
        await jobRepository.SaveBatchAsync(workspace, batch, cancellationToken);
        return record;
    }

    // {
    //   責務: [RequireExecutable: ジョブが実行できる解決済み計画を持ち、棚卸しが変わっていないことを確認する]
    //   エラー: [未Preflight・実行不可・棚卸しの版違いで InvalidOperationException(日本語の理由つき)]
    // }
    public static void RequireExecutable(TrainingJobRecord job, string currentInventoryRevision)
    {
        var plan = job.ResolvedPlan
            ?? throw new InvalidOperationException("学習計画がまだ解決されていません。実行前にPreflightを行ってください。");
        if (!plan.Executable)
            throw new InvalidOperationException("学習を始められません: " + string.Join(" / ", plan.StopReasons));
        if (plan.InventoryRevision != currentInventoryRevision)
            throw new InvalidOperationException("素材の棚卸しが計画の解決後に変わりました。Preflightをやり直してください。");
    }

    // {
    //   責務: [RequireResolvedPlan: Trainer 起動の直前に、ジョブが実行できる解決済み計画を持ち、ジョブ自体と矛盾しないことを確認する]
    //   処理: [1: 計画の有無と実行可否 2: ジョブのBackend・解決済みモードとの一致]
    //   エラー: [未解決・実行不可・Backendまたはモードの不一致で InvalidOperationException(日本語の理由つき)]
    //   補足: [棚卸しの版の照合は呼び出し側が RequireExecutable で行う(Trainer は棚卸しを持たない)]
    // }
    public static void RequireResolvedPlan(TrainingJobRecord job)
    {
        var plan = job.ResolvedPlan
            ?? throw new InvalidOperationException("学習計画がまだ解決されていません。学習の前にPreflightを行ってください。");
        if (!plan.Executable)
            throw new InvalidOperationException("学習を始められません: " + string.Join(" / ", plan.StopReasons));
        var foreignBackend = plan.Stages.FirstOrDefault(x => x.Backend is not null && x.Backend != job.Backend);
        if (foreignBackend is not null)
            throw new InvalidOperationException($"解決済み計画のBackend({foreignBackend.Backend})がジョブのBackend({job.Backend})と違います。Preflightをやり直してください。");
        if (job.ResolvedTrainingMode is { } jobMode && plan.ResolvedTrainingMode is { } planMode &&
            planMode != (jobMode == TrainingMode.FineTune ? "fine_tune" : "from_scratch"))
            throw new InvalidOperationException("解決済み計画の学習モードがジョブの指定と違います。Preflightをやり直してください。");
    }

    // {
    //   責務: [RequireProviderIntact: 解決済み計画が第三者Providerを使うとき、同じ内容のProviderが今も登録されていることを確認する]
    //   処理: [1: 計画のProvider情報の完全性 2: 登録済みで同じhashか 3: 有効化されているか 4: 登録後にファイルが変更されていないか]
    //   エラー: [Providerが削除・無効化・変更された場合に InvalidOperationException(別のレシピへ黙って再解決しない)]
    //   補足: [Providerを使わない計画(組み込み戦略)では何もしない]
    // }
    public static void RequireProviderIntact(TrainingJobRecord job, TrainingProviderRegistry providers)
    {
        ArgumentNullException.ThrowIfNull(providers);
        var plan = job.ResolvedPlan;
        if (plan?.ProviderId is null) return;
        if (plan.ProviderVersion is null || plan.ProviderHash is null)
            throw new InvalidOperationException("解決済み計画のProvider情報が不完全です。Preflightをやり直してください。");
        var entry = providers.Resolve(plan.ProviderId, plan.ProviderVersion, plan.ProviderHash);
        if (!entry.Enabled)
            throw new InvalidOperationException($"Provider {plan.ProviderId} {plan.ProviderVersion} は有効化されていません。有効化してから学習を始めてください。");
        TrainingProviderRegistry.EnsureUnchanged(entry);
    }

    private (ResolverCandidate[] Candidates, string[] Reasons) TalkCandidates(
        TrainingJobRecord job, TrainingTextureRequest texture, SpeakerDataInventory inventory)
    {
        var plan = talk.Plan(new TalkPlanRequest(job.SpeakerId, PresetId(texture), texture.PresetVersion, inventory,
            [.. texture.ReferenceSegmentIds.Select(x => new TalkReferenceSegment(x, job.SpeakerId))]));
        return ([.. plan.Candidates.Select(ResolverCandidate.From)],
            [.. plan.Rejected.SelectMany(r => r.Reasons.Select(reason => $"{r.StrategyId}: {reason}"))]);
    }

    // {
    //   責務: [SingingCandidates: 歌唱の計画候補のうち、環境が提供する submodel で対応済みのものだけを解決器へ渡す]
    //   引数: [job: 対象ジョブ / texture: 目標質感 / inventory: 棚卸し / providedSubmodels: 環境が提供する submodel。null なら組み込み既定]
    //   戻り値: [候補と、解決器へ渡さなかった候補の停止理由]
    // }
    private (ResolverCandidate[] Candidates, string[] Reasons) SingingCandidates(
        TrainingJobRecord job, TrainingTextureRequest texture, SpeakerDataInventory inventory,
        IReadOnlySet<string>? providedSubmodels)
    {
        var plan = singing.Plan(new SingingPlanRequest(job.SpeakerId, PresetId(texture), texture.PresetVersion, inventory,
            [.. texture.ReferenceSegmentIds.Select(x => new SingingReferenceSegment(x, job.SpeakerId))], providedSubmodels));
        // 未対応の学習Recipeは解決器へ渡さず、停止理由として残す(黙って別の候補へ切り替えない)。
        var recipes = singing.RecipesFor(plan);
        var candidates = new List<ResolverCandidate>();
        var reasons = new List<string>(plan.Rejected.SelectMany(r => r.Reasons.Select(reason => $"{r.StrategyId}: {reason}")));
        for (var i = 0; i < plan.Candidates.Count; i++)
        {
            if (recipes[i].Supported)
                candidates.Add(ResolverCandidate.From(plan.Candidates[i]));
            else
                reasons.Add($"{recipes[i].RecipeId}: {string.Join(" / ", recipes[i].BlockingReasons)}");
        }
        return ([.. candidates], [.. reasons]);
    }

    // ジョブの質感は "natural" のように短い名前で保存されることがあるため、組み込みIDへ正規化する。
    private static string PresetId(TrainingTextureRequest texture) =>
        texture.Preset.Contains('.') ? texture.Preset : "builtin." + texture.Preset;

    private static TrainingResolvedPlanRecord ToRecord(ResolvedTrainingPlan plan, string[] plannerReasons) => new()
    {
        ManifestHash = plan.ManifestHash,
        InventoryRevision = plan.InventoryRevision,
        Executable = plan.Executable,
        StrategyId = plan.Chosen?.Reference.StrategyId,
        StrategyVersion = plan.Chosen?.Reference.Version,
        StrategyHash = plan.Chosen?.Reference.Hash,
        ProviderId = plan.Chosen?.Reference.ProviderId,
        ProviderVersion = plan.Chosen?.Reference.ProviderVersion,
        ProviderHash = plan.Chosen?.Reference.ProviderHash,
        SelectionReason = plan.Chosen is null ? null
            : $"候補の順に検証し、最初に全工程が解決できた {plan.Chosen.Reference.StrategyId}@{plan.Chosen.Reference.Version} を選びました。",
        Alternatives = [.. plan.Rejected.Select(r => new TrainingRejectedAlternativeRecord
            { StrategyId = r.StrategyId, Version = r.Version, Reasons = [.. r.Reasons] })],
        Variant = plan.Chosen?.Variant,
        ResolvedTrainingMode = plan.ResolvedTrainingMode,
        Stages = [.. plan.Stages.Select(x => new TrainingResolvedStageRecord
        {
            StageId = x.StageId, OperationId = x.OperationId, Mode = x.Mode, Backend = x.Backend,
            BackendRevision = x.BackendRevision, Initialization = x.Initialization, Device = x.Device
        })],
        Warnings = [.. plan.Warnings],
        // 実行できないとき: プランナーが不成立とした理由と、解決段階で止めた理由の両方を残す。
        StopReasons = plan.Executable ? []
            : [.. plannerReasons, .. plan.Rejected.SelectMany(r => r.Reasons.Select(reason => $"{r.StrategyId}: {reason}"))]
    };
}

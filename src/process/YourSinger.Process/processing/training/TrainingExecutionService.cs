using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Data.Repositories;
using YourSinger.Process.Processing.Ml.Bridge;

namespace YourSinger.Process.Processing.Training;

// {
//   責務: [TrainingExecutionOutcome: 学習実行の結果。計画が実行不可で始めなかった場合は State が null で、理由を持つ]
//   フィールド: [State: 学習ジョブの終了状態, Plan: 解決済み計画, StopReasons: 始めなかった理由, VerificationError: 学習後の検証を記録できなかった理由]
// }
public sealed record TrainingExecutionOutcome(
    TrainingJobState? State, TrainingResolvedPlanRecord Plan, IReadOnlyList<string> StopReasons)
{
    public string? VerificationError { get; init; }
}

// {
//   責務: [TrainingExecutionService: Preflight → 棚卸し照合 → Trainer実行 → 終了状態の記録を順に行う]
//   フィールド: [preflight: 学習計画の解決, runner: 実行と終了状態の記録]
//   フィールド: [providers: 第三者Providerの登録簿。省略時は組み込み戦略だけを実行できる]
//   処理: [1: 計画を解決しjobに固定する 2: 実行不可なら学習を始めず理由を返す 3: 棚卸しの版を照合する 4: 第三者Providerが同じ内容で登録されているか照合する 5: 保存済みjobでTrainerを実行する]
// }
public sealed class TrainingExecutionService(TrainingPreflightService preflight, TrainingJobRunner runner,
    TrainingJobRepository jobRepository, TrainingProviderRegistry? providers = null)
{
    // {
    //   責務: [ExecuteAsync: 1件の学習を計画解決から終了状態の記録まで進める]
    //   引数: [workspace: 作業領域, batchId/jobId: 対象job, inventory: 最新の棚卸し, environment: GPUと初期重み,
    //          train: 解決済みjobでTrainerを実行する処理(ログのパスを返す。取消時はOperationCanceledException)]
    //   戻り値: [outcome: 終了状態と解決済み計画。実行不可なら State=null でjobはPendingのまま]
    //   エラー: [旧job・Pending以外・話者不一致は Preflight が拒否する。第三者Providerの登録簿が無い・無効・変更された場合は InvalidOperationException(Runningにせず Pending のまま)。Running記録に失敗した場合はそのまま送出する]
    //   補足: [実行不可はTrainerの失敗ではないため Failed にしない。理由は計画(StopReasons)に残り、条件を直して新しいPreflightで再開できる]
    // }
    public async Task<TrainingExecutionOutcome> ExecuteAsync(ProjectWorkspace workspace, string batchId, string jobId,
        SpeakerDataInventory inventory, PreflightEnvironment environment,
        Func<TrainingJobRecord, CancellationToken, Task<string>> train, CancellationToken cancellationToken = default)
    {
        var plan = await preflight.PreflightAsync(workspace, batchId, jobId, inventory, environment, cancellationToken);
        if (!plan.Executable) return new TrainingExecutionOutcome(null, plan, plan.StopReasons);

        // 保存済みのjob(計画が固定されたもの)を読み直し、棚卸しが変わっていないことを確認してから実行する。
        var job = await LoadJobAsync(workspace, batchId, jobId, cancellationToken);
        TrainingPreflightService.RequireExecutable(job, inventory.InventoryRevision);
        // 第三者Providerを使う計画は、登録簿が無ければ実行しない(組み込み戦略へ黙って切り替えない)。
        if (job.ResolvedPlan?.ProviderId is not null)
        {
            if (providers is null)
                throw new InvalidOperationException("第三者Providerを使う計画ですが、Providerの登録簿がありません。");
            TrainingPreflightService.RequireProviderIntact(job, providers);
        }
        var state = await runner.RunAsync(workspace, batchId, jobId, token => train(job, token), cancellationToken,
            observed: job);
        return new TrainingExecutionOutcome(state, plan, []);
    }

    // {
    //   責務: [CreatePluginRequest: 保存済みジョブから第三者Providerへの要求文脈を作り、保存済みplan_hashを実行前の照合に渡す(D-35)]
    //   引数: [job: 保存済みのジョブ(ResolvedPlan の PlanHash を使う), inputDirectory: 入力artifactの基準ディレクトリ, inputArtifacts: 入力artifactとsha256の一覧]
    //   戻り値: [request: job_id・plan_hash(要求)・保存済みplan_hash(照合用)を持つ要求文脈]
    //   処理: [1: job_id を写す 2: 保存済みPlanHashを要求のplan_hashと保存済みの両方に入れる 3: 旧データ(PlanHashなし)は要求のplan_hashを空のままにし、Adapterが従来どおり拒否する]
    //   補足: [旧データを黙って補完しない。PlanHash が空の要求は Adapter の既存の検証で Workerを起動せず拒否される]
    // }
    public static PluginRequestContext CreatePluginRequest(TrainingJobRecord job, string inputDirectory,
        IReadOnlyList<PluginArtifact> inputArtifacts)
    {
        var stored = job.ResolvedPlan?.PlanHash;
        return new PluginRequestContext(job.JobId, stored ?? string.Empty, inputDirectory, inputArtifacts, stored);
    }

    private async Task<TrainingJobRecord> LoadJobAsync(ProjectWorkspace workspace, string batchId, string jobId,
        CancellationToken cancellationToken)
    {
        var batch = await jobRepository.LoadBatchAsync(workspace, batchId, cancellationToken)
            ?? throw new InvalidOperationException("学習ジョブのバッチがありません。");
        return batch.Jobs.FirstOrDefault(x => x.JobId == jobId)
            ?? throw new InvalidOperationException("学習ジョブがありません。");
    }
}

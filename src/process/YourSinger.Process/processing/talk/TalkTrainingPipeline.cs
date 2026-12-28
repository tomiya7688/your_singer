using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Data.Repositories;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Processing.Talk;

// {
//   責務: [TalkTrainingPipeline: トーク学習1件を、棚卸し・GPU確認・初期重みの確認から学習入力の作成・学習・終了状態の記録まで進める]
//   フィールド: [inventory: 話者の棚卸し, execution: 計画解決から終了状態の記録, datasetBuilder: 学習入力の作成, trainer: Trainerの実行,
//     detectHardware: GPU情報の取得(テストで置き換える), scanCheckpoints: 初期重みの棚卸し(テストで置き換える),
//     verifier: 学習成功後の読み上げ検証(省略時は検証せず、記録は作らない)]
//   処理: [1: 棚卸しとGPU・初期重みを集める 2: 計画を解決し実行不可なら止める 3: 実行中に学習入力を作りTrainerを実行する 4: 成功したら読み上げ検証を行う]
// }
public sealed class TalkTrainingPipeline(
    SpeakerInventoryProvider inventory, TrainingExecutionService execution, StyleBertVits2DatasetBuilder datasetBuilder,
    StyleBertVits2TrainerService trainer, TrainingJobRepository jobs,
    Func<CancellationToken, Task<HardwareInfo>>? detectHardware = null,
    Func<CancellationToken, Task<IReadOnlyList<ResolverCheckpoint>>>? scanCheckpoints = null,
    TalkInferenceVerifier? verifier = null)
{
    // {
    //   責務: [RunAsync: Pendingのトークjobを学習し、結果を保存する]
    //   引数: [workspace: 作業領域, batchId/jobId: 対象job, trainerRoot: 同梱Trainerのフォルダ, lockPath: 固定記録のパス]
    //   戻り値: [outcome: 終了状態と計画。実行不可なら State=null で学習入力もTrainerも作らない]
    //   エラー: [jobが無い・トークでない場合 InvalidOperationException。学習入力の作成やTrainerの失敗はFailedとして記録される]
    //   補足: [モデル名は TrainingModelNaming に従う。学習入力は計画が実行可能と確定した後にだけ作る。
    //     検証の失敗・取消は学習の成功を取り消さず、検証記録または VerificationError に残す]
    // }
    public async Task<TrainingExecutionOutcome> RunAsync(ProjectWorkspace workspace, string batchId, string jobId,
        string trainerRoot, string lockPath, CancellationToken cancellationToken = default)
    {
        var batch = await jobs.LoadBatchAsync(workspace, batchId, cancellationToken)
            ?? throw new InvalidOperationException("学習ジョブのバッチがありません。");
        var job = batch.Jobs.FirstOrDefault(x => x.JobId == jobId)
            ?? throw new InvalidOperationException("学習ジョブがありません。");
        if (job.Target != TrainingTarget.Talk)
            throw new InvalidOperationException("トーク学習ジョブではありません。");
        var speakerInventory = await inventory.BuildAsync(workspace, job, cancellationToken);
        var hardware = await (detectHardware?.Invoke(cancellationToken) ?? HardwareProbe.DetectAsync(cancellationToken));
        var checkpoints = await (scanCheckpoints?.Invoke(cancellationToken)
            ?? TalkCheckpointInventory.ScanAsync(trainerRoot, lockPath, cancellationToken));
        var modelName = TrainingModelNaming.ModelName(job.SpeakerId, job.JobId);
        var outcome = await execution.ExecuteAsync(workspace, batchId, jobId, speakerInventory,
            new PreflightEnvironment(hardware, checkpoints), async (fixedJob, token) =>
            {
                // 実行可能と確定した後にだけ、学習入力を作る。失敗はFailedとして記録される。
                var timbre = await BuildTimbreAsync(workspace, fixedJob, token);
                await datasetBuilder.BuildAsync(workspace, fixedJob, modelName, token);
                return await trainer.AsExecution(workspace, modelName, timbre)(fixedJob, token);
            }, cancellationToken);
        if (verifier is null || outcome.State != TrainingJobState.Succeeded) return outcome;
        try
        {
            await verifier.VerifyAsync(workspace, job, modelName, trainerRoot, cancellationToken);
            return outcome;
        }
        catch (OperationCanceledException)
        {
            return outcome with { VerificationError = "検証は取り消されました。学習の結果は保存されています。" };
        }
        catch (Exception exception) when (exception is IOException or UnauthorizedAccessException
            or ArgumentException or InvalidDataException)
        {
            return outcome with { VerificationError = $"検証記録を保存できませんでした: {exception.Message}" };
        }
    }

    // {
    //   責務: [BuildTimbreAsync: 解決済み計画が歌唱由来の声質スタイルを含む場合だけ、同一話者の歌唱参照を用意する]
    //   処理: [1: 計画の工程を確認する 2: 区間と分類を読み、読める歌唱区間を参照に選ぶ]
    //   引数: [workspace: 作業領域, job: 計画を固定したjob, cancellationToken: 取消]
    //   戻り値: [timbre: 声質参照の入力。計画に声質の工程が無ければnull]
    //   エラー: [声質の工程があるのに使える参照が無いとき InvalidOperationException(声質なしで成功にしない)]
    // }
    private async Task<TalkTimbreAdaptationInput?> BuildTimbreAsync(ProjectWorkspace workspace, TrainingJobRecord job,
        CancellationToken cancellationToken)
    {
        if (job.ResolvedPlan?.Stages.Any(x => x.OperationId == BuiltInTalkStrategies.TimbreStyleOperationId) != true)
            return null;
        var (segments, classification) = await inventory.LoadMaterialAsync(workspace, job, cancellationToken);
        var timbre = new TalkTimbreAdaptationService().Build(segments, classification, job.SpeakerId,
            isAudioReadable: segment => WavDurationReader.Read(workspace, segment) is not null);
        if (job.ReferenceAudios.Count == 0)
            return timbre.HasReferences ? timbre : throw new InvalidOperationException(timbre.Usage.Reason);

        var externalRefs = job.ReferenceAudios
            .Where(x => File.Exists(Path.Combine(workspace.RootPath, x.RelativePath)))
            .Select(x => new TalkTimbreReference($"ref:{x.Sha256[..Math.Min(12, x.Sha256.Length)]}", x.OriginalName, x.RelativePath))
            .ToArray();
        if (externalRefs.Length == 0)
            return timbre.HasReferences ? timbre : throw new InvalidOperationException(timbre.Usage.Reason);

        var merged = timbre.References.Concat(externalRefs).ToArray();
        return new TalkTimbreAdaptationInput
        {
            SpeakerId = timbre.SpeakerId,
            References = merged,
            Skipped = timbre.Skipped,
            Usage = new SharedFeatureUsageEntry
            {
                Domain = timbre.Usage.Domain,
                Feature = timbre.Usage.Feature,
                Support = timbre.Usage.Support,
                Used = true,
                Reason = timbre.HasReferences ? timbre.Usage.Reason : "ジョブに保存した外部参考音声を声質参照として使用します。"
            }
        };
    }
}

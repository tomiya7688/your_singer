using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Data.Repositories;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Processing.Singing;

// {
//   責務: [SingingTrainingPipeline: 歌唱学習1件を、棚卸し・GPU・初期重みの確認から、学習入力・binarization・学習・終了状態の記録まで進める]
//   フィールド: [inventory/execution/jobs: トーク側と同じ共通部品, datasetBuilder/acousticInput/binarize/trainer: 歌唱の各段階,
//     detectHardware/scanCheckpoints: テストで置き換える取得処理, durationInput/durationBinarize: 指定時だけ音響学習の後にDurationを学習する, vocoderFetch: 指定時だけ学習の前にvocoderを取得・検査する]
//   処理: [1: 棚卸しとGPU・初期重みを集める 2: 計画を解決し実行不可なら止める 3: 実行中に学習入力→音響入力→binarization→学習を順に行う 4: Duration段階が指定されていれば、音響学習の後にDuration入力→binarization→学習を行う]
// }
public sealed class SingingTrainingPipeline(
    SpeakerInventoryProvider inventory, TrainingExecutionService execution, DiffSingerDatasetBuilder datasetBuilder,
    DiffSingerAcousticInputService acousticInput, DiffSingerBinarizeService binarize, DiffSingerTrainerService trainer,
    TrainingJobRepository jobs,
    Func<CancellationToken, Task<HardwareInfo>>? detectHardware = null,
    Func<CancellationToken, Task<IReadOnlyList<ResolverCheckpoint>>>? scanCheckpoints = null,
    DiffSingerDurationInputService? durationInput = null,
    DiffSingerDurationBinarizeService? durationBinarize = null,
    DiffSingerVocoderFetchService? vocoderFetch = null,
    DiffSingerVarianceBinarizeService? varianceBinarize = null,
    bool trainPitch = false,
    bool trainVariance = false)
{
    public static readonly string VocoderRelativePath = Path.Combine("models", "vocoder", "nsf_hifigan", "model.ckpt");
    public static readonly string VocoderConfigRelativePath = Path.Combine("models", "vocoder", "nsf_hifigan", "config.json");

    // {
    //   責務: [HasVocoder: vocoderの model.ckpt と config.json の両方がbundleに実在するかを返す]
    //   引数: [trainerRoot: 固定版trainerの配置先]
    //   補足: [公式の vocoder は model.ckpt の隣の config.json を必ず読むため、両方で配置が揃ったと扱う]
    // }
    public static bool HasVocoder(string trainerRoot) =>
        File.Exists(Path.Combine(trainerRoot, VocoderRelativePath)) && File.Exists(Path.Combine(trainerRoot, VocoderConfigRelativePath));

    // {
    //   責務: [ProvidedSubmodels: この実行が事前に用意できる歌唱 submodel の集合を、実ファイルと段階の指定から作る]
    //   引数: [trainerRoot: 固定版trainerの配置先, hasDurationStages: Duration入力・binarization・学習の段階が指定されているか]
    //   戻り値: [acoustic・duration・vocoderのうち用意できるものの集合]
    //   処理: [acousticは本パイプラインが学習するため常に含める。durationは段階が指定されている時だけ含める(学習はこの実行の中で行う)。
    //     vocoderは同梱しないため、学習済みファイルが実在する時だけ含める(ファイルの中身は読まず有無だけ確認する)]
    //   補足: [戻り値はPreflightEnvironment.ProvidedSingingSubmodelsへ渡す。空の判定をここで行うと未用意として止まる]
    // }
    public static IReadOnlySet<string> ProvidedSubmodels(
        string trainerRoot,
        bool hasDurationStages,
        bool hasPitchStage = false,
        bool hasVarianceStage = false)
    {
        var provided = new HashSet<string>(StringComparer.Ordinal) { "acoustic" };
        if (hasDurationStages)
            provided.Add("duration");
        if (hasPitchStage)
            provided.Add("pitch");
        if (hasVarianceStage)
            provided.Add("variance");
        if (HasVocoder(trainerRoot))
            provided.Add("vocoder");
        return provided;
    }

    // {
    //   責務: [RequireVocoder: 音響モデルの学習に必須のvocoder学習済みモデルとconfig.jsonがbundleにあることを確認する]
    //   エラー: [無いとき InvalidOperationException(自動取得に失敗した場合の案内として、手動での置き場所と、本アプリは同梱しない旨と、OpenVPI vocoders の案内ページ https://openvpi.github.io/vocoders を示す)]
    // }
    public static void RequireVocoder(string trainerRoot)
    {
        if (!HasVocoder(trainerRoot))
            throw new InvalidOperationException(
                $"音響モデルの学習にはvocoderの学習済みモデルが必要です。{VocoderRelativePath} と同じ場所の {Path.GetFileName(VocoderConfigRelativePath)} の両方を置いてください(CC BY-NC-SA 4.0・非商用のため本アプリは同梱しません。OpenVPI vocoders（https://openvpi.github.io/vocoders）の pc-nsf-hifigan-44.1k-hop512-128bin-2025.02 リリースから取得してください)。");
    }

    // {
    //   責務: [RecordUnsupportedSharedFeatures: D-09に従いDiffSingerが未対応の共有特徴と根拠をジョブへ記録する]
    // }
    public static void RecordUnsupportedSharedFeatures(TrainingJobRecord job)
    {
        if (job.SharedFeatureUsage is { Count: > 0 })
            return;
        job.SharedFeatureUsage = BackendCapabilities.DiffSinger.Features
            .Where(x => x.Support == SharedFeatureSupport.Unsupported)
            .Select(x => new SharedFeatureUsageEntry
            {
                Domain = "singing",
                Feature = x.Feature,
                Support = SharedFeatureSupport.Unsupported,
                Used = false,
                Reason = $"{x.ReasonJa} (根拠: {x.Evidence})"
            })
            .ToList();
    }

    // {
    //   責務: [RunAsync: Pendingの歌唱jobを学習し、結果を保存する]
    //   引数: [workspace: 作業領域, batchId/jobId: 対象job, trainerRoot: 同梱DiffSingerのフォルダ, checkpointDirectory: 歌唱の初期重みの置き場]
    //   戻り値: [outcome: 終了状態と計画。実行不可なら State=null で学習入力もTrainerも作らない]
    //   エラー: [jobが無い・歌唱でない場合 InvalidOperationException。各段階の失敗はFailedとして記録される]
    // }
    public async Task<TrainingExecutionOutcome> RunAsync(ProjectWorkspace workspace, string batchId, string jobId,
        string trainerRoot, string checkpointDirectory, CancellationToken cancellationToken = default)
    {
        var batch = await jobs.LoadBatchAsync(workspace, batchId, cancellationToken)
            ?? throw new InvalidOperationException("学習ジョブのバッチがありません。");
        var job = batch.Jobs.FirstOrDefault(x => x.JobId == jobId)
            ?? throw new InvalidOperationException("学習ジョブがありません。");
        if (job.Target != TrainingTarget.Singing)
            throw new InvalidOperationException("歌唱学習ジョブではありません。");
        // vocoderが無ければ、棚卸しの前に固定revisionから取得してSHA-256で検査する。失敗しても別物で代用せず、手動配置の案内つきで止める。
        if (vocoderFetch is not null && !HasVocoder(trainerRoot))
        {
            try
            {
                await vocoderFetch.FetchAsync(trainerRoot, cancellationToken);
            }
            catch (Exception exception) when (exception is not OperationCanceledException)
            {
                throw new InvalidOperationException(
                    $"vocoderの自動取得に失敗しました: {exception.Message} 手動で置く場合: {VocoderRelativePath} と {Path.GetFileName(VocoderConfigRelativePath)} を配置してください(CC BY-NC-SA 4.0・非商用。OpenVPI vocoders https://openvpi.github.io/vocoders の pc-nsf-hifigan-44.1k-hop512-128bin-2025.02)。", exception);
            }
            RequireVocoder(trainerRoot);
        }
        var speakerInventory = await inventory.BuildAsync(workspace, job, cancellationToken);
        var hardware = await (detectHardware?.Invoke(cancellationToken) ?? HardwareProbe.DetectAsync(cancellationToken));
        var checkpoints = await (scanCheckpoints?.Invoke(cancellationToken)
            ?? SingingCheckpointInventory.ScanAsync(checkpointDirectory, cancellationToken));
        return await execution.ExecuteAsync(workspace, batchId, jobId, speakerInventory,
            new PreflightEnvironment(hardware, checkpoints,
                ProvidedSubmodels(
                    trainerRoot,
                    durationInput is not null && durationBinarize is not null,
                    trainPitch && varianceBinarize is not null,
                    trainVariance && varianceBinarize is not null)), async (fixedJob, token) =>
            {
                // 実行可能と確定した後にだけ入力を作る。どの段階の失敗もFailedとして記録される。
                // 音響モデルの学習はvocoderの学習済みモデルを必須とする。入力作成の前に確認し、無ければ理由付きで失敗にする。
                RecordUnsupportedSharedFeatures(fixedJob);
                RequireVocoder(trainerRoot);
                await datasetBuilder.BuildAsync(workspace, fixedJob, token);
                await acousticInput.PrepareAsync(workspace, fixedJob, token);
                var configPath = await binarize.BinarizeAsync(workspace, fixedJob, trainerRoot, token);
                var acousticLog = await trainer.TrainAsync(workspace, fixedJob, configPath, token);
                if (durationInput is not null && durationBinarize is not null)
                {
                    // Durationは音響モデルと別の出力先で学習する。失敗は例外としてjobをFailedにする(音響の成果は出力先に残る)。
                    await durationInput.PrepareAsync(workspace, fixedJob, token);
                    var durationResult = await durationBinarize.BinarizeAsync(workspace, fixedJob, trainerRoot, token);
                    await trainer.TrainDurationAsync(workspace, fixedJob, durationResult.ConfigPath, token);
                }
                if (varianceBinarize is not null && trainPitch)
                {
                    var pitchResult = await varianceBinarize.BinarizeAsync(workspace, fixedJob, trainerRoot, "pitch", cancellationToken: token);
                    await trainer.TrainPitchAsync(workspace, fixedJob, pitchResult.ConfigPath, token);
                }
                if (varianceBinarize is not null && trainVariance)
                {
                    var varianceResult = await varianceBinarize.BinarizeAsync(workspace, fixedJob, trainerRoot, "variance", cancellationToken: token);
                    await trainer.TrainVarianceAsync(workspace, fixedJob, varianceResult.ConfigPath, token);
                }
                return acousticLog;
            }, cancellationToken);
    }
}

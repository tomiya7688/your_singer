using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Processing.Singing;

public sealed class DiffSingerTrainerService
{
    private readonly MlWorkerClient _workerClient;

    public DiffSingerTrainerService(MlWorkerClient workerClient)
    {
        _workerClient = workerClient;
    }

    // {
    //   責務: [AsExecution: TrainingExecutionService に渡す学習処理を作る]
    //   引数: [workspace: 作業領域, configPath: 学習設定]
    //   戻り値: [train: 固定済みjobを受けてTrainAsyncを実行し、ログのパスを返す処理]
    // }
    public Func<TrainingJobRecord, CancellationToken, Task<string>> AsExecution(ProjectWorkspace workspace, string configPath) =>
        (job, token) => TrainAsync(workspace, job, configPath, token);

    // {
    //   責務: [TrainAsync: 解決済みの歌唱jobを、実configと任意のRecipe設定overlayでDiffSinger Trainerへ渡して学習する]
    //   処理: [1: 解決済み計画を確認する 2: configとoverlayのSHA-256を起動前に固定する 3: workerの結果のhashを照合し、run reportを記録する]
    //   引数: [workspace: 作業領域, job: 解決済み計画を持つ歌唱job, configPath: 学習config, cancellationToken: 取消, configRecipe: 質感Recipe(null なら overlay を渡さない)]
    //   戻り値: [logPath: 学習ログのパス]
    //   エラー: [教師不足などで作れないRecipe・true を含むoverlay・hash不一致・run report不一致は InvalidOperationException]
    // }
    public async Task<string> TrainAsync(
        ProjectWorkspace workspace,
        TrainingJobRecord job,
        string configPath,
        CancellationToken cancellationToken = default,
        DiffSingerConfigRecipe? configRecipe = null)
    {
        if (job.Target != TrainingTarget.Singing)
            throw new InvalidOperationException("歌唱学習ジョブのみDiffSinger trainerを実行できます。");
        // 学習前に、解決済みで実行可能な計画を要求する(未解決・実行不可は起動しない)。
        YourSinger.Process.Processing.Training.TrainingPreflightService.RequireResolvedPlan(job);

        // Trainerへ渡す実configのSHA-256を、起動前に固定してworkerへ渡す(通常経路では必ず渡す)。
        var expectedConfigSha256 = ConfigSha256(configPath);
        // Recipeの設定overlayは起動前に作り、内容のhashを固定する(作れない・教師のないtrueは起動しない)。
        var overlay = ConfigOverlayPayload(configRecipe);
        var trainerRoot = Path.Combine(AppContext.BaseDirectory, "workers", "diffsinger");
        var outputDirectory = Path.Combine(
            workspace.RootPath,
            "training",
            "diffsinger",
            job.JobId,
            "trainer");

        // 保存済みのCPUコア数指定を読み、指定がある時だけ payload の cpu_threads に入れる。
        var cpuThreads = await TrainingWorkerPayload.LoadCpuThreadsAsync(workspace, cancellationToken);
        var result = await _workerClient.SendAsync(
            "train_diffsinger",
            TrainingWorkerPayload.WithCpuThreads(new
            {
                trainer_root = trainerRoot,
                config_path = configPath,
                expected_config_sha256 = expectedConfigSha256,
                config_overlay_yaml = overlay?.Yaml,
                expected_config_overlay_sha256 = overlay?.Sha256,
                exp_name = job.JobId,
                output_dir = outputDirectory,
                job_id = job.JobId,
                seed = job.Seed,
                resolved_training_mode = job.ResolvedPlan?.ResolvedTrainingMode,
                initialization = InitializationPayload(workspace, job)
            }, cpuThreads),
            cancellationToken);

        if (!result.TryGetProperty("log_path", out JsonElement logPath))
            throw new InvalidOperationException("DiffSinger trainer結果にlog_pathがありません。");

        // workerが実際に読んだconfigのhashが、渡したhashと一致することを要求する(欠落も失敗)。
        VerifyReportedConfigHash(result, expectedConfigSha256);
        VerifyReportedOverlayHash(result, overlay?.Sha256);

        // worker の実行記録を、計画と実ファイルに照合する。矛盾・欠損は失敗にし、成功として残さない。
        TrainingRunReportVerifier.VerifyAndRecord(job, result, outputDirectory);

        return logPath.GetString()
            ?? throw new InvalidOperationException("DiffSinger trainer log pathが空です。");
    }

    // {
    //   責務: [ConfigSha256: 学習configファイルのSHA-256(16進小文字)を返す]
    //   引数: [configPath: 学習config]
    //   戻り値: [hash: ファイル全体のSHA-256]
    //   エラー: [ファイルが無い場合は FileNotFoundException]
    // }
    public static string ConfigSha256(string configPath) =>
        Convert.ToHexStringLower(System.Security.Cryptography.SHA256.HashData(File.ReadAllBytes(configPath)));

    // {
    //   責務: [ConfigOverlayPayload: Recipeの設定overlayを、workerへ渡すYAMLとそのSHA-256にする(Recipeが無ければ null)]
    //   引数: [recipe: 質感から作った設定Recipe。null なら overlay を渡さない]
    //   戻り値: [payload: Yaml(キー昇順・末尾改行つき)とSha256(UTF-8のYAML全体・16進小文字)。null は overlay なし]
    //   エラー: [作れないRecipe(教師不足・未登録質感)は InvalidOperationException。true を含む overlay も、表現教師の特徴列が学習入力に無いため InvalidOperationException]
    //   補足: [workerも同じ理由で true を拒否する。教師の特徴列をbinarizeで作るまでは use_*_embed=true を実configへ入れない]
    // }
    public static (string Yaml, string Sha256)? ConfigOverlayPayload(DiffSingerConfigRecipe? recipe)
    {
        if (recipe is null) return null;
        var yaml = DiffSingerConfigRecipeCompiler.ToOverlayYaml(recipe);
        if (recipe.Overrides.Any(x => x.Value))
            throw new InvalidOperationException(
                "表現埋込(use_*_embed=true)には実測の教師の特徴列が必要ですが、学習入力にはまだ作られていないため渡せません。");
        return (yaml, Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(yaml))));
    }

    // {
    //   責務: [VerifyReportedOverlayHash: workerの結果のconfig_overlay_sha256が、渡したoverlayのhashと一致するか確認する]
    //   引数: [result: workerの結果, expected: 渡したoverlayのSHA-256。overlayを渡さなかったときは null]
    //   エラー: [渡していないのに値がある、渡したのに無い・一致しない場合は InvalidOperationException]
    // }
    public static void VerifyReportedOverlayHash(JsonElement result, string? expected)
    {
        var reported = result.TryGetProperty("config_overlay_sha256", out var element) && element.ValueKind == JsonValueKind.String
            ? element.GetString()
            : null;
        if (expected is null)
        {
            if (reported is null) return;
            throw new InvalidOperationException("overlayを渡していないのに、run reportにconfig_overlay_sha256があります。");
        }
        if (!string.Equals(reported, expected, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException(
                $"run reportのconfig_overlay_sha256が渡したoverlayと一致しません(渡した {expected}、記録 {reported ?? "なし"})。");
    }

    // {
    //   責務: [VerifyReportedConfigHash: workerの結果のconfig_sha256が、渡したhashと一致するか確認する]
    //   引数: [result: workerの結果, expected: Trainerへ渡したconfigのSHA-256]
    //   エラー: [config_sha256が無い・一致しない場合は InvalidOperationException]
    // }
    public static void VerifyReportedConfigHash(JsonElement result, string expected)
    {
        var reported = result.TryGetProperty("config_sha256", out var element) && element.ValueKind == JsonValueKind.String
            ? element.GetString()
            : null;
        if (!string.Equals(reported, expected, StringComparison.OrdinalIgnoreCase))
            throw new InvalidOperationException(
                $"run reportのconfig_sha256が渡したconfigと一致しません(渡した {expected}、記録 {reported ?? "なし"})。");
    }

    // {
    //   責務: [TrainDurationAsync: Duration(variance)モデルを、音響モデルとは別の出力先と実験名で学習する]
    //   引数: [workspace: 作業領域, job: 解決済み計画を持つ歌唱job, configPath: Duration binarization で作った学習設定]
    //   戻り値: [logPath: 学習ログのパス]
    //   エラー: [歌唱job以外・計画が未解決または実行不可・worker異常・ログ欠落で失敗する]
    //   補足: [
    //     解決済み計画は音響モデル(builtin.diffsinger.acoustic)のものを、実行可否・学習モード・初期化の関門として使う。
    //     resolved_training_mode と initialization は音響と同じ計画の値を worker へ渡し、worker の run report を音響と同じ規則で照合する。
    //     重みmanifest(区間weight)は音響学習と同じものを、同名のクリップに対して使う。
    //     終了時の照合は、config_sha256・overlay hash・checkpoint の実在に加え、TrainingRunReportVerifier.Verify による mode・初期重み・成果物hash の照合を行う。
    //     照合結果は job.RunVerification へ書かない(音響の記録を上書きしないため)。Failed は例外にする。
    //   ]
    // }
    public Task<string> TrainDurationAsync(ProjectWorkspace workspace, TrainingJobRecord job, string configPath,
        CancellationToken cancellationToken = default) =>
        TrainSubmodelAsync(workspace, job, configPath, "duration", "Duration", cancellationToken);

    // {
    //   責務: [TrainPitchAsync: Pitchモデルを音響・Durationとは別の出力先と実験名で学習する]
    // }
    public Task<string> TrainPitchAsync(ProjectWorkspace workspace, TrainingJobRecord job, string configPath,
        CancellationToken cancellationToken = default) =>
        TrainSubmodelAsync(workspace, job, configPath, "pitch", "Pitch", cancellationToken);

    // {
    //   責務: [TrainVarianceAsync: Varianceモデルを音響・Duration・Pitchとは別の出力先と実験名で学習する]
    // }
    public Task<string> TrainVarianceAsync(ProjectWorkspace workspace, TrainingJobRecord job, string configPath,
        CancellationToken cancellationToken = default) =>
        TrainSubmodelAsync(workspace, job, configPath, "variance", "Variance", cancellationToken);

    private async Task<string> TrainSubmodelAsync(
        ProjectWorkspace workspace,
        TrainingJobRecord job,
        string configPath,
        string stageSuffix,
        string label,
        CancellationToken cancellationToken)
    {
        if (job.Target != TrainingTarget.Singing)
            throw new InvalidOperationException($"歌唱学習ジョブのみ{label} trainerを実行できます。");
        TrainingPreflightService.RequireResolvedPlan(job);
        var jobId = TrainingInputDirectory.RequireComponent(job.JobId);
        var outputDirectory = Path.Combine(workspace.RootPath, "training", "diffsinger", jobId, $"trainer-{stageSuffix}");
        var expName = $"{jobId}-{stageSuffix}";
        var expectedConfigSha256 = ConfigSha256(configPath);
        // 保存済みのCPUコア数指定を読み、指定がある時だけ payload の cpu_threads に入れる。
        var cpuThreads = await TrainingWorkerPayload.LoadCpuThreadsAsync(workspace, cancellationToken);
        var result = await _workerClient.SendAsync("train_diffsinger", TrainingWorkerPayload.WithCpuThreads(new
        {
            trainer_root = Path.Combine(AppContext.BaseDirectory, "workers", "diffsinger"),
            config_path = configPath,
            expected_config_sha256 = expectedConfigSha256,
            exp_name = expName,
            output_dir = outputDirectory,
            job_id = jobId,
            seed = job.Seed,
            resolved_training_mode = job.ResolvedPlan?.ResolvedTrainingMode,
            initialization = InitializationPayload(workspace, job)
        }, cpuThreads), cancellationToken);
        if (!result.TryGetProperty("log_path", out var logPath) || logPath.GetString() is not { Length: > 0 } path)
            throw new InvalidOperationException($"{label} trainer結果にlog_pathがありません。");
        VerifyReportedConfigHash(result, expectedConfigSha256);
        VerifyReportedOverlayHash(result, null);
        RequireCheckpoints(outputDirectory, expName);
        RequireRunReport(job, result, outputDirectory);
        return path;
    }

    // {
    //   責務: [RequireRunReport: Duration学習のworker実行記録を、音響と同じ照合規則で計画と実ファイルに照合する]
    //   処理: [1: 応答の run_report を読む 2: TrainingRunReportVerifier.Verify で mode・初期重み・成果物hash・seed を照合する 3: Failed なら例外にする]
    //   引数: [job: 解決済み計画つきのDurationジョブ, result: worker の応答, outputDirectory: Duration学習の出力先]
    //   戻り値: []
    //   エラー: [記録が無い・旧形式・計画と不一致(Failed)の場合は InvalidOperationException]
    //   副作用: [job.RunVerification は書き換えない(音響学習の記録を残すため)]
    // }
    public static void RequireRunReport(TrainingJobRecord job, JsonElement result, string outputDirectory)
    {
        var report = result.TryGetProperty("run_report", out var element)
            ? TrainingRunReportVerifier.Parse(element)
            : null;
        var record = TrainingRunReportVerifier.Verify(job, report, outputDirectory);
        if (record.Status == TrainingRunVerificationStatus.Failed)
            throw new InvalidOperationException(
                "Duration学習の実行記録が計画と一致しません: " + string.Join(" / ", record.Problems));
    }

    // {
    //   責務: [RequireCheckpoints: Duration学習の出力先に、空でない model_ckpt_steps_*.ckpt があることを確認する]
    //   引数: [outputDirectory: Duration学習の出力先, expName: 学習の実験名(checkpoints/<exp> の下を見る)]
    //   エラー: [checkpointが1件も無い、または空のものがある場合は InvalidOperationException]
    //   補足: [worker の collect_checkpoints と同じ規則で、C#側から実ファイルを確認する]
    // }
    public static void RequireCheckpoints(string outputDirectory, string expName)
    {
        var workDirectory = Path.Combine(outputDirectory, "checkpoints", expName);
        var checkpoints = Directory.Exists(workDirectory)
            ? Directory.GetFiles(workDirectory, "model_ckpt_steps_*.ckpt")
            : [];
        if (checkpoints.Length == 0 || checkpoints.Any(path => new FileInfo(path).Length == 0))
            throw new InvalidOperationException(
                "Duration trainerが終了しましたが、checkpointが出力されていません(空のcheckpointも失敗にします)。");
    }

    // {
    //   責務: [InitializationPayload: 解決済み計画の初期化方式を、workerへ渡す形にする(重みのパスはワークスペース内の絶対パス)]
    //   戻り値: [payload: type と components(name・sha256・絶対path)。計画が無ければ null(旧形式の要求)]
    //   エラー: [初期重みのパスがワークスペース外を指すとき InvalidOperationException]
    // }
    public static object? InitializationPayload(ProjectWorkspace workspace, TrainingJobRecord job)
    {
        var initialization = job.ResolvedPlan?.Stages.FirstOrDefault(x => x.Initialization is not null)?.Initialization;
        if (initialization is null) return null;
        var root = Path.GetFullPath(workspace.RootPath);
        var prefix = root.EndsWith(Path.DirectorySeparatorChar) ? root : root + Path.DirectorySeparatorChar;
        return new
        {
            type = initialization.Type,
            components = initialization.Components.Select(x =>
            {
                var full = Path.GetFullPath(x.Path, root);
                if (!full.StartsWith(prefix, StringComparison.OrdinalIgnoreCase))
                    throw new InvalidOperationException($"初期重みがワークスペース外を指しています: {x.Name}");
                return new { name = x.Name, sha256 = x.Sha256, path = full };
            }).ToArray()
        };
    }
}

using System.Text;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Singing;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// {
//   責務: [DiffSingerDurationVerificationTests: Duration学習の終了時照合(config hash・checkpoint実在・run reportのmode/初期重み/成果物hash)を、代替workerで確認する]
//   補足: [本物のDiffSinger学習は動かさない(GPU・実データは対象外)。worker応答の欠落・改ざん・計画との不一致を拒否できることだけを確認する]
// }
public sealed class DiffSingerDurationVerificationTests
{
    // {
    //   責務: [Job: 解決済み計画(指定mode・from_scratchの初期化)を持つDuration用の歌唱jobを作る]
    //   引数: [mode: 計画の学習モード(既定 from_scratch)]
    //   戻り値: [job: 実行可能な解決済み計画つきのジョブ]
    // }
    private static TrainingJobRecord Job(string mode = "from_scratch") => new()
    {
        JobId = "j",
        SpeakerId = "spk_a",
        Target = TrainingTarget.Singing,
        DatasetFingerprint = "fp",
        SegmentIds = ["s"],
        Backend = TrainingBackendCatalog.SingingBackend,
        BackendRevision = TrainingBackendCatalog.SingingRevision,
        ResolvedPlan = new TrainingResolvedPlanRecord
        {
            ManifestHash = "manifest",
            InventoryRevision = "inventory",
            Executable = true,
            ResolvedTrainingMode = mode,
            Stages =
            [
                new TrainingResolvedStageRecord
                {
                    StageId = "acoustic", OperationId = "builtin.diffsinger.acoustic", Mode = mode,
                    Initialization = new TrainingInitialization { Type = TrainingJobVocabulary.RandomInitialization }
                }
            ]
        }
    };

    // {
    //   責務: [Script: Duration学習の応答を scenario に応じて作る代替workerのコードを返す]
    //   引数: [scenario: ok(正常) / bad_hash(config_sha256を改ざん) / no_hash(config_sha256なし) / no_checkpoint(checkpointを作らない) / no_report(run_reportなし) / wrong_mode(報告modeが計画と違う) / tampered_artifact(成果物hashを改ざん) / loaded_pretrained(計画と違う初期重みを読んだと報告)]
    //   戻り値: [code: python -c で実行するコード]
    //   補足: [run_report は要求された resolved_training_mode をそのまま写す(worker が mode を受け取ったことの確認になる)]
    // }
    private static string Script(string scenario) => $$"""
        import hashlib, json, sys
        from pathlib import Path
        r = json.loads(sys.stdin.readline())
        p = r['payload']
        m = '{{scenario}}'
        out = Path(p['output_dir'])
        out.mkdir(parents=True, exist_ok=True)
        log = out / 'trainer.log'
        log.write_text('fixture\n', encoding='utf-8')
        ck_path = out / 'checkpoints' / p['exp_name'] / 'model_ckpt_steps_1.ckpt'
        if m != 'no_checkpoint':
            ck_path.parent.mkdir(parents=True, exist_ok=True)
            ck_path.write_bytes(b'weights')
        sha = hashlib.sha256(Path(p['config_path']).read_bytes()).hexdigest()
        result = {'log_path': str(log)}
        if m == 'bad_hash':
            result['config_sha256'] = '0' * 64
        elif m != 'no_hash':
            result['config_sha256'] = sha
        mode = p.get('resolved_training_mode')
        observed = mode
        if m == 'wrong_mode':
            mode = 'fine_tune'
            observed = 'fine_tune'
        init = {'type': 'random_initialization', 'components': []}
        if m == 'loaded_pretrained':
            init = {'type': 'pretrained_checkpoint', 'components': [{'name': 'G', 'sha256': 'a' * 64, 'path': 'x'}]}
        artifact_sha = '0' * 64 if m == 'tampered_artifact' else hashlib.sha256(ck_path.read_bytes()).hexdigest()
        if m != 'no_report' and m != 'no_checkpoint':
            result['run_report'] = {
                'schema_version': '2',
                'job_id': p['job_id'],
                'resolved_mode': mode,
                'observed_mode': observed,
                'seed': p.get('seed'),
                'trainer_exit_code': 0,
                'initialization_observed': init,
                'initialization_evidence': 'loaded',
                'resource_revision': {'lock': 'diffsinger-source.lock.json', 'sha256': 'a' * 64},
                'artifacts': [{'kind': 'checkpoint', 'path': ck_path.relative_to(out).as_posix(), 'sha256': artifact_sha}],
            }
        print(json.dumps({'request_id': r['request_id'], 'status': 'ok', 'result': result}))
        """;

    // {
    //   責務: [RunDurationAsync: 指定scenarioの代替workerでDuration学習を1回実行する]
    //   引数: [project: テスト用の作業領域, scenario: Script と同じ値, mode: 計画の学習モード]
    //   戻り値: [logPath: TrainDurationAsync の返り値]
    // }
    private static async Task<string> RunDurationAsync(TestProject project, string scenario, string mode = "from_scratch")
    {
        var config = Path.Combine(project.Workspace.RootPath, "duration.yaml");
        await File.WriteAllTextAsync(config, "exp_name: fixture\n", new UTF8Encoding(false), TestProject.Token);
        var client = new MlWorkerClient(Environment.GetEnvironmentVariable("YOURSINGER_TEST_PYTHON"), ["-c", Script(scenario)]);
        return await new DiffSingerTrainerService(client)
            .TrainDurationAsync(project.Workspace, Job(mode), config, TestProject.Token);
    }

    // {
    //   責務: [ADurationRunWithMatchingConfigHashAndCheckpointIsAccepted: 正しいhash・checkpoint・run reportを返すDuration学習を受理することを確認する]
    // }
    [PythonWorkerFact]
    public async Task ADurationRunWithMatchingConfigHashAndCheckpointIsAccepted()
    {
        using var project = new TestProject();
        var logPath = await RunDurationAsync(project, "ok");
        Assert.EndsWith("trainer.log", logPath);
        Assert.True(File.Exists(logPath));
    }

    // {
    //   責務: [ADurationRunWhoseReportedConfigHashDiffersIsRejected: 報告されたconfig_sha256が違うDuration学習を拒否することを確認する]
    // }
    [PythonWorkerFact]
    public async Task ADurationRunWhoseReportedConfigHashDiffersIsRejected()
    {
        using var project = new TestProject();
        await Assert.ThrowsAsync<InvalidOperationException>(() => RunDurationAsync(project, "bad_hash"));
    }

    // {
    //   責務: [ADurationRunWithoutReportedConfigHashIsRejected: config_sha256が無い応答を拒否することを確認する]
    // }
    [PythonWorkerFact]
    public async Task ADurationRunWithoutReportedConfigHashIsRejected()
    {
        using var project = new TestProject();
        await Assert.ThrowsAsync<InvalidOperationException>(() => RunDurationAsync(project, "no_hash"));
    }

    // {
    //   責務: [ADurationRunWithExitZeroButNoCheckpointIsRejected: 終了コード0でもcheckpointが無ければ拒否することを確認する]
    // }
    [PythonWorkerFact]
    public async Task ADurationRunWithExitZeroButNoCheckpointIsRejected()
    {
        using var project = new TestProject();
        await Assert.ThrowsAsync<InvalidOperationException>(() => RunDurationAsync(project, "no_checkpoint"));
    }

    // {
    //   責務: [ADurationRunWithoutRunReportIsRejected: run_reportが無いDuration学習(旧形式・別経路の応答)を拒否することを確認する]
    // }
    [PythonWorkerFact]
    public async Task ADurationRunWithoutRunReportIsRejected()
    {
        using var project = new TestProject();
        var error = await Assert.ThrowsAsync<InvalidOperationException>(() => RunDurationAsync(project, "no_report"));
        Assert.Contains("実行記録", error.Message);
    }

    // {
    //   責務: [ADurationRunWhoseModeDiffersFromPlanIsRejected: 報告されたmodeが計画と違うDuration学習を拒否することを確認する(暗黙のfallbackを認めない)]
    // }
    [PythonWorkerFact]
    public async Task ADurationRunWhoseModeDiffersFromPlanIsRejected()
    {
        using var project = new TestProject();
        await Assert.ThrowsAsync<InvalidOperationException>(() => RunDurationAsync(project, "wrong_mode"));
    }

    // {
    //   責務: [ADurationRunThatLoadedAnUnplannedInitializationIsRejected: 計画のfrom_scratchなのに初期重みを読んだ報告を拒否することを確認する]
    // }
    [PythonWorkerFact]
    public async Task ADurationRunThatLoadedAnUnplannedInitializationIsRejected()
    {
        using var project = new TestProject();
        await Assert.ThrowsAsync<InvalidOperationException>(() => RunDurationAsync(project, "loaded_pretrained"));
    }

    // {
    //   責務: [ADurationRunWithTamperedArtifactHashIsRejected: 記録した成果物hashがcheckpointの実ファイルと違うDuration学習を拒否することを確認する]
    // }
    [PythonWorkerFact]
    public async Task ADurationRunWithTamperedArtifactHashIsRejected()
    {
        using var project = new TestProject();
        await Assert.ThrowsAsync<InvalidOperationException>(() => RunDurationAsync(project, "tampered_artifact"));
    }

    // {
    //   責務: [ADurationRunWithFineTunePlanIsRejectedWhenReportedInitializationDoesNotMatch: fine_tune計画なのに初期重みを読んでいない報告を拒否することを確認する]
    //   補足: [fine_tune の計画では、初期重みを読んだ(pretrained_checkpoint)報告が必要。random_initialization の報告は計画と違うため拒否する]
    // }
    [PythonWorkerFact]
    public async Task ADurationRunWithFineTunePlanIsRejectedWhenReportedInitializationDoesNotMatch()
    {
        using var project = new TestProject();
        // fine_tune の計画に対して、観測は random_initialization のまま(初期重みを読んでいない)報告するため拒否される。
        await Assert.ThrowsAsync<InvalidOperationException>(() => RunDurationAsync(project, "ok", "fine_tune"));
    }
}

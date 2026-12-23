using System.Text;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Singing;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// {
//   責務: [DiffSingerDurationVerificationTests: Duration学習の終了時照合(config hash・checkpoint実在)を、代替workerで確認する]
//   補足: [本物のDiffSinger学習は動かさない(GPU・実データは対象外)。worker応答の欠落・改ざんを拒否できることだけを確認する]
// }
public sealed class DiffSingerDurationVerificationTests
{
    private static TrainingJobRecord Job() => new()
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
            Executable = true
        }
    };

    // {
    //   責務: [Script: Duration学習の応答を mode に応じて作る代替workerのコードを返す]
    //   引数: [mode: ok(正常) / bad_hash(config_sha256を改ざん) / no_hash(config_sha256なし) / no_checkpoint(checkpointを作らない)]
    //   戻り値: [code: python -c で実行するコード]
    // }
    private static string Script(string mode) => $$"""
        import hashlib, json, sys
        from pathlib import Path
        r = json.loads(sys.stdin.readline())
        p = r['payload']
        out = Path(p['output_dir'])
        out.mkdir(parents=True, exist_ok=True)
        log = out / 'trainer.log'
        log.write_text('fixture\n', encoding='utf-8')
        if '{{mode}}' != 'no_checkpoint':
            ck = out / 'checkpoints' / p['exp_name']
            ck.mkdir(parents=True, exist_ok=True)
            (ck / 'model_ckpt_steps_1.ckpt').write_bytes(b'weights')
        sha = hashlib.sha256(Path(p['config_path']).read_bytes()).hexdigest()
        result = {'log_path': str(log)}
        if '{{mode}}' == 'bad_hash':
            result['config_sha256'] = '0' * 64
        elif '{{mode}}' != 'no_hash':
            result['config_sha256'] = sha
        print(json.dumps({'request_id': r['request_id'], 'status': 'ok', 'result': result}))
        """;

    // {
    //   責務: [RunDurationAsync: 指定modeの代替workerでDuration学習を1回実行する]
    //   引数: [mode: Script と同じ値]
    //   戻り値: [logPath: TrainDurationAsync の返り値]
    // }
    private static async Task<string> RunDurationAsync(TestProject project, string mode)
    {
        var config = Path.Combine(project.Workspace.RootPath, "duration.yaml");
        await File.WriteAllTextAsync(config, "exp_name: fixture\n", new UTF8Encoding(false), TestProject.Token);
        var client = new MlWorkerClient(Environment.GetEnvironmentVariable("YOURSINGER_TEST_PYTHON"), ["-c", Script(mode)]);
        return await new DiffSingerTrainerService(client)
            .TrainDurationAsync(project.Workspace, Job(), config, TestProject.Token);
    }

    // {
    //   責務: [ADurationRunWithMatchingConfigHashAndCheckpointIsAccepted: 正しいhashとcheckpointを返すDuration学習を受理することを確認する]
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
}

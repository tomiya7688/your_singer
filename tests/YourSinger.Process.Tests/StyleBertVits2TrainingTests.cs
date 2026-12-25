using YourSinger.Data.Models;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Talk;

namespace YourSinger.Process.Tests;

// {
//   責務: [StyleBertVits2TrainingTests: 公式前処理への入力とTrainer要求を確認する]
//   処理: [1: 合成データを計画する 2: パス形式とIPC要求を確認する]
// }
public sealed class StyleBertVits2TrainingTests
{
    // { 責務: [TalkListUsesPathsRelativeToRawDirectory: 公式がwavs/を付ける前の音声名を確認する] }
    [Fact]
    public async Task TalkListUsesPathsRelativeToRawDirectory()
    {
        using var project = new TestProject();
        await project.SeedAsync(project.Segment("sample"));
        var job = await CreateJob(project);
        var dataset = await new StyleBertVits2DatasetBuilder(project.DatasetRepository)
            .BuildAsync(project.Workspace, job, "話者", TestProject.Token);
        var audio = Assert.Single(dataset.Items);
        var root = Path.GetDirectoryName(Path.GetDirectoryName(audio.AudioPath))!;
        Assert.Equal("sample.wav|話者|JP|あいうえお", Assert.Single(await File.ReadAllLinesAsync(Path.Combine(root, "esd.list"), TestProject.Token)));
        Assert.True(File.Exists(Path.Combine(root, "raw", "sample.wav")));
    }

    // { 責務: [UnsafeTalkColumnsDoNotPublishInput: 列の区切りを含む話者名で入力が公開されないことを確認する] }
    [Theory]
    [InlineData("話|者")]
    [InlineData("話\n者")]
    [InlineData("")]
    public async Task UnsafeTalkColumnsDoNotPublishInput(string speakerName)
    {
        using var project = new TestProject();
        await project.SeedAsync(project.Segment("sample"));
        var job = await CreateJob(project);
        await Assert.ThrowsAsync<InvalidDataException>(() => new StyleBertVits2DatasetBuilder(project.DatasetRepository)
            .BuildAsync(project.Workspace, job, speakerName, TestProject.Token));
        TestProject.AssertNoTrainingInputPublished(project.Workspace);
    }

    // { 責務: [TrainerReceivesThePreparedDatasetAndJobIdentity: ワーカーへ入力と補正設定が渡ることを確認する。CPUスレッド未指定なら cpu_threads は入らない] }
    [Fact]
    public async Task TrainerReceivesThePreparedDatasetAndJobIdentity() =>
        await RunTrainerPayloadCheck(null, "assert 'cpu_threads' not in payload");

    // { 責務: [TrainerSendsCpuThreadsWhenSpecified: CPUスレッド数を指定したジョブでは cpu_threads がワーカーへ渡ることを確認する] }
    [Fact]
    public async Task TrainerSendsCpuThreadsWhenSpecified() =>
        await RunTrainerPayloadCheck(4, "assert payload['cpu_threads']==4");

    // {
    //   責務: [RunTrainerPayloadCheck: 指定したCPUスレッド数でTrainerを起動し、ワーカーのpayload照合を通ることを確認する]
    //   引数: [cpuThreads: ジョブのCPUスレッド数(null は未指定), cpuCheck: 合成ワーカーが実行するpython上のpayload照合文]
    //   エラー: [ワーカー側の照合やTrainerの結果が契約と違う場合は例外]
    // }
    private static async Task RunTrainerPayloadCheck(int? cpuThreads, string cpuCheck)
    {
        using var project = new TestProject();
        await project.SeedAsync(project.Segment("sample"));
        var job = await CreateJob(project, cpuThreads);
        await new StyleBertVits2DatasetBuilder(project.DatasetRepository)
            .BuildAsync(project.Workspace, job, "話者", TestProject.Token);
        // 合成ワーカーは学習せず、アプリからの入力契約だけを照合する。
        var code = $$"""
            import json,sys
            from pathlib import Path
            request=json.loads(sys.stdin.readline()); payload=request['payload']
            assert request['command']=='train_style_bert_vits2'
            dataset=Path(payload['dataset_dir']); record=json.loads((dataset/'dataset.json').read_text(encoding='utf-8'))
            for key in ['job_id','dataset_fingerprint','auto_correction_enabled']:
                assert payload[key]==record[key]
            assert Path(payload['output_dir'])==dataset/'trainer'
            assert payload['resolved_training_mode'] is None and payload['seed'] is None
            {{cpuCheck}}
            import hashlib
            trainer=dataset/'trainer'; trainer.mkdir(exist_ok=True)
            (trainer/'model.safetensors').write_bytes(b'weights')
            report=dict(schema_version='2',job_id=payload['job_id'],resolved_mode=None,observed_mode=None,seed=None,trainer_exit_code=0,resource_revision=dict(lock='style-bert-vits2-training.lock.json',sha256='0'*64),initialization_observed=None,
                        artifacts=[dict(kind='model_weights',path='model.safetensors',sha256=hashlib.sha256(b'weights').hexdigest())],
                        weight_sampling=dict(applied=True,sampler_version='weighted-bucket-v1',seed=None,item_count=1,min_weight=1.0,max_weight=1.0,manifest_sha256=hashlib.sha256((dataset/'train_weights.json').read_bytes()).hexdigest(),iterations=1,last_epoch=0))
            print(json.dumps(dict(request_id=request['request_id'],status='ok',result=dict(log_path=str(trainer/'trainer.log'),run_report=report))))
            """;
        var python = Environment.GetEnvironmentVariable("YOURSINGER_TEST_PYTHON") ?? "python";
        var service = new StyleBertVits2TrainerService(new MlWorkerClient(python, ["-u", "-c", code]));
        // 起動前の計画解決(Preflight)済みのジョブとして扱う。解決の内容自体は TrainingPreflightServiceTests で確認する。
        job.ResolvedPlan = new TrainingResolvedPlanRecord { ManifestHash = "h", InventoryRevision = "r", Executable = true };
        var log = await service.TrainAsync(project.Workspace, job, "話者モデル", TestProject.Token);
        Assert.EndsWith(Path.Combine(job.JobId, "trainer", "trainer.log"), log);
        Assert.Equal(TrainingRunVerificationStatus.Verified, job.RunVerification!.Status);
    }

    // {
    //   責務: [CreateJob: 補正OFFの合成トーク学習ジョブを作成する]
    //   引数: [project: テスト用の作業領域, cpuThreads: 指定するCPUスレッド数(null は未指定)]
    //   戻り値: [TrainingJobRecord: 作成された唯一のトーク学習ジョブ]
    // }
    private static async Task<TrainingJobRecord> CreateJob(TestProject project, int? cpuThreads = null) => Assert.Single((await project.Planner()
        .CreateBatchAsync(project.Workspace, [new SpeakerTrainingSelection
        {
            SpeakerId = "spk_a", Target = TrainingTarget.Talk, AutoCorrectionEnabled = false,
            TalkOptions = cpuThreads is null ? null : new TrainingJobOptions { CpuThreads = cpuThreads }
        }], TestProject.Token)).Jobs);
}

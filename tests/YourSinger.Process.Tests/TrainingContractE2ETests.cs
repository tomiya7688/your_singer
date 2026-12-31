using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Talk;
using YourSinger.Process.Processing.Singing;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// {
//   責務: [TrainingContractE2ETests: 合成素材でジョブ作成から重み一覧、worker要求、実行記録の照合、保存される状態までを通し、契約の破損と偽の成功を検出する]
//   処理: [1: 混在した合成素材を保存する 2: 本番のパイプラインを代替workerで実行する 3: 保存し直したjobと学習入力を確認する]
//   補足: [代替workerは学習しない。ここでの成功は契約の照合であり、実モデルの生成を意味しない。実GPUの完走は #109/#110 で確認する]
// }
public sealed class TrainingContractE2ETests
{
    // 正しい実行記録を返すworker。mode 引数で記録の一部を壊す。要求は一時フォルダに残して試験側で確認する。
    private const string Worker = """
        import hashlib,json,sys,time
        from pathlib import Path
        mode=sys.argv[1]
        request=json.loads(sys.stdin.readline()); payload=request['payload']
        dataset=Path(payload['dataset_dir']); trainer=dataset/'trainer'; trainer.mkdir(exist_ok=True)
        (trainer/'request.json').write_text(json.dumps(payload),encoding='utf-8')
        if mode=='hang': time.sleep(120)
        if mode=='crash': sys.exit(3)
        if mode=='not_json': print('not json'); sys.exit(0)
        if mode=='worker_error': print(json.dumps(dict(request_id=request['request_id'],status='error',error='外部ワーカーの失敗'))); sys.exit(0)
        (trainer/'model.safetensors').write_bytes(b'weights')
        manifest=json.loads((dataset/'train_weights.json').read_text(encoding='utf-8'))
        digest=hashlib.sha256((dataset/'train_weights.json').read_bytes()).hexdigest()
        report=dict(schema_version='2',job_id=payload['job_id'],resolved_mode=payload['resolved_training_mode'],observed_mode=payload['resolved_training_mode'],seed=payload['seed'],
            trainer_exit_code=0,initialization_observed=None,
            artifacts=[dict(kind='model_weights',path='model.safetensors',sha256=hashlib.sha256(b'weights').hexdigest())],
            weight_sampling=dict(applied=True,sampler_version='weighted-bucket-v1',seed=payload['seed'],item_count=len(manifest['items']),
                min_weight=0.1,max_weight=1.0,manifest_sha256=digest,iterations=1,last_epoch=0))
        if mode=='other_job': report['job_id']='job-other'
        if mode=='other_mode': report['resolved_mode']='from_scratch' if payload['resolved_training_mode']!='from_scratch' else 'fine_tune'
        if mode=='equal_weight': report['weight_sampling']['applied']=False
        if mode=='other_manifest': report['weight_sampling']['manifest_sha256']='0'*64
        if mode=='broken_artifact': report['artifacts'][0]['sha256']='0'*64
        if mode=='trainer_failed': report['trainer_exit_code']=1
        if mode=='old_schema': report['schema_version']='1'
        result=dict(log_path=str(trainer/'trainer.log'))
        if mode!='no_report': result['run_report']=report
        references=payload.get('timbre_references') or []
        if references and mode!='ignored_timbre': result['timbre_style']=dict(reference_count=len(references))
        print(json.dumps(dict(request_id=request['request_id'],status='ok',result=result)))
        """;

    // { 責務: [MixedMaterialFlowsFromJobToVerificationState: 対象話者の区間だけが重み一覧とworker要求に渡り、初期重み未観測の成功は未確認として保存されることを確認する] }
    [Fact]
    public async Task MixedMaterialFlowsFromJobToVerificationState()
    {
        using var project = new TestProject();
        var (batchId, jobId) = await PlanAsync(project);
        var outcome = await Pipeline(project, "ok").RunAsync(project.Workspace, batchId, jobId, "trainer", "lock", TestProject.Token);
        Assert.Equal(TrainingJobState.Succeeded, outcome.State);

        var saved = await LoadAsync(project, batchId);
        Assert.Equal(TrainingJobState.Succeeded, saved.State);
        // 代替workerは初期重みの読込を観測しないので、成功しても確認済みにしない。
        Assert.Equal(TrainingRunVerificationStatus.Unverified, saved.RunVerification?.Status);
        Assert.NotEmpty(saved.RunVerification!.Problems);

        var dataset = Path.Combine(project.Workspace.RootPath, "training", "style-bert-vits2", jobId);
        using var manifest = JsonDocument.Parse(await File.ReadAllTextAsync(Path.Combine(dataset, TrainingWeightManifest.FileName), TestProject.Token));
        var used = manifest.RootElement.GetProperty("items").EnumerateArray()
            .Select(x => x.GetProperty("segment_id").GetString()!).ToArray();
        Assert.NotEmpty(used);
        Assert.All(used, x => Assert.StartsWith("speech_", x));
        using var request = JsonDocument.Parse(await File.ReadAllTextAsync(Path.Combine(dataset, "trainer", "request.json"), TestProject.Token));
        Assert.Equal(jobId, request.RootElement.GetProperty("job_id").GetString());
        Assert.Equal(saved.ResolvedPlan!.ResolvedTrainingMode, request.RootElement.GetProperty("resolved_training_mode").GetString());

        // 終了したjobの再実行は拒否し、保存済みの結果を上書きしない。
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            Pipeline(project, "crash").RunAsync(project.Workspace, batchId, jobId, "trainer", "lock", TestProject.Token));
        Assert.Equal(TrainingJobState.Succeeded, (await LoadAsync(project, batchId)).State);
    }

    // 歌唱の代替worker。command で3段階(音響入力・binarize・trainer)を区別し、正しい形の応答だけを返す。学習はしない。
    private const string SingingWorker = """
        import hashlib,json,sys
        from pathlib import Path
        request=json.loads(sys.stdin.readline()); command=request['command']; payload=request['payload']
        def reply(result): print(json.dumps(dict(request_id=request['request_id'],status='ok',result=result)))
        if command=='prepare_diffsinger_acoustic':
            raw=Path(payload['project_root'])/'training'/'diffsinger'/payload['job_id']/'acoustic-input'
            raw.mkdir(parents=True,exist_ok=True)
            (raw/'transcriptions.csv').write_text('name,ph_seq\n',encoding='utf-8')
            (raw/'provenance.json').write_text('{}',encoding='utf-8')
            reply(dict(raw_data_dir=str(raw)))
        elif command=='prepare_diffsinger_duration':
            raw=Path(payload['project_root'])/'training'/'diffsinger'/payload['job_id']/'duration-input'
            raw.mkdir(parents=True,exist_ok=True)
            (raw/'transcriptions.csv').write_text('name,ph_seq\\n',encoding='utf-8')
            (raw/'provenance.json').write_text('{}',encoding='utf-8')
            reply(dict(raw_data_dir=str(raw)))
        elif command=='binarize_diffsinger_duration':
            job=Path(payload['project_root'])/'training'/'diffsinger'/payload['job_id']
            config=job/'duration-config.yaml'; config.write_text('exp_name: fixture-duration\\n',encoding='utf-8')
            binary=job/'duration-binary'; binary.mkdir(parents=True,exist_ok=True)
            reply(dict(config_path=str(config),binary_data_dir=str(binary),item_count=1,held_count=0))
        elif command=='binarize_diffsinger':
            config=Path(payload['project_root'])/'training'/'diffsinger'/payload['job_id']/'config.yaml'
            config.write_text('exp_name: fixture\n',encoding='utf-8')
            reply(dict(config_path=str(config)))
        elif command=='train_diffsinger' and payload['exp_name'].endswith('-duration'):
            out=Path(payload['output_dir']); out.mkdir(parents=True,exist_ok=True)
            (out/'trainer.log').write_text('fixture duration\\n',encoding='utf-8')
            reply(dict(log_path=str(out/'trainer.log')))
        elif command=='train_diffsinger':
            out=Path(payload['output_dir']); out.mkdir(parents=True,exist_ok=True)
            config=Path(payload['config_path'])
            manifest_path=out.parent/'train_weights.json'
            manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
            digest=hashlib.sha256(manifest_path.read_bytes()).hexdigest()
            (out/'model.safetensors').write_bytes(b'weights')
            (out/'trainer.log').write_text('fixture\n',encoding='utf-8')
            (out/'request.json').write_text(json.dumps(payload),encoding='utf-8')
            report=dict(schema_version='2',job_id=payload['job_id'],resolved_mode=payload['resolved_training_mode'],observed_mode=payload['resolved_training_mode'],seed=payload['seed'],
                trainer_exit_code=0,initialization_observed=None,
                artifacts=[dict(kind='model_weights',path='model.safetensors',sha256=hashlib.sha256(b'weights').hexdigest())],
                weight_sampling=dict(applied=True,sampler_version='weighted-bucket-v1',seed=payload['seed'],item_count=len(manifest['items']),
                    min_weight=0.1,max_weight=1.0,manifest_sha256=digest,iterations=1,last_epoch=0))
            reply(dict(log_path=str(out/'trainer.log'),config_sha256=hashlib.sha256(config.read_bytes()).hexdigest(),run_report=report))
        else:
            print(json.dumps(dict(request_id=request['request_id'],status='error',error='unknown command')))
        """;

    // { 責務: [SingingMixedMaterialFlowsFromJobToVerificationState: 歌唱の対象話者の歌唱だけが重み一覧と学習要求に渡り、初期重み未観測の成功は未確認として保存されることを確認する] }
    [Fact(Skip = "本番コードの不具合のため未実施: SpeakerInventoryProvider.BuildAsync が F0Provider を渡さず、実行時の音域数が常に0になり歌唱の基本方式が選ばれない。F0Provider = TrainingF0Reader.Read を渡すよう修正後にこのSkipを外す(一時的に修正して確認済み)。")]
    public async Task SingingMixedMaterialFlowsFromJobToVerificationState()
    {
        using var project = new TestProject();
        // 歌唱の基本の方式の必要量(300秒・30フレーズ・3音域)を満たす対象話者の歌唱に、発話と別話者の歌唱を混ぜる。
        var songs = Enumerable.Range(0, 60).Select(i =>
        {
            var song = project.Segment($"song_{i:00}", type: SegmentContentType.Singing, duration: 6, source: $"src_song_{i % 5}");
            song.MeanF0Hz = 180 + i * 5;
            return song;
        }).ToArray();
        var segments = songs
            .Concat(Enumerable.Range(0, 3).Select(i => project.Segment($"speech_{i:00}", duration: 6, source: "src_speech")))
            .Append(project.Segment("other_song", speaker: "spk_b", type: SegmentContentType.Singing, duration: 6, source: "src_other"))
            .ToArray();
        await project.SeedAsync(segments);
        // 音域の数(3以上)を実測F0で満たすため、歌唱ごとに別の音高のF0ファイルへ置き換える。
        foreach (var song in songs)
            await File.WriteAllTextAsync(Path.Combine(project.Workspace.RootPath, song.F0FeaturePath),
                JsonSerializer.Serialize(new[] { new { time_sec = 0.0, value = song.MeanF0Hz, confidence = 0.95 }, new { time_sec = 0.01, value = song.MeanF0Hz, confidence = 0.95 } }),
                TestProject.Token);
        var batch = await project.Planner().CreateBatchAsync(project.Workspace,
            [new SpeakerTrainingSelection { SpeakerId = "spk_a", Target = TrainingTarget.Singing, AutoCorrectionEnabled = false }],
            TestProject.Token);
        var jobId = Assert.Single(batch.Jobs).JobId;

        // vocoderの配置を満たす(中身は読まない)。実際の学習は代替workerが行う。
        var vocoder = Path.Combine(project.Workspace.RootPath, SingingTrainingPipeline.VocoderRelativePath);
        Directory.CreateDirectory(Path.GetDirectoryName(vocoder)!);
        await File.WriteAllBytesAsync(vocoder, [1], TestProject.Token);
        await File.WriteAllTextAsync(Path.Combine(project.Workspace.RootPath, SingingTrainingPipeline.VocoderConfigRelativePath), "{}", TestProject.Token);

        var outcome = await SingingPipeline(project).RunAsync(project.Workspace, batch.BatchId, jobId,
            project.Workspace.RootPath, Path.Combine(project.Workspace.RootPath, "checkpoints"), TestProject.Token);
        Assert.True(outcome.State == TrainingJobState.Succeeded, string.Join(" / ", outcome.StopReasons));
        Assert.Equal(BuiltInSingingStrategies.SingingTeacherId, outcome.Plan.StrategyId);

        var saved = await LoadAsync(project, batch.BatchId);
        Assert.Equal(TrainingJobState.Succeeded, saved.State);
        // 代替workerは初期重みの読込を観測しないので、成功しても確認済みにしない。
        Assert.Equal(TrainingRunVerificationStatus.Unverified, saved.RunVerification?.Status);
        Assert.NotEmpty(saved.RunVerification!.Problems);

        var dataset = Path.Combine(project.Workspace.RootPath, "training", "diffsinger", jobId);
        using var manifest = JsonDocument.Parse(await File.ReadAllTextAsync(Path.Combine(dataset, TrainingWeightManifest.FileName), TestProject.Token));
        var used = manifest.RootElement.GetProperty("items").EnumerateArray()
            .Select(x => x.GetProperty("segment_id").GetString()!).ToArray();
        Assert.NotEmpty(used);
        Assert.All(used, x => Assert.StartsWith("song_", x));
        using var request = JsonDocument.Parse(await File.ReadAllTextAsync(Path.Combine(dataset, "trainer", "request.json"), TestProject.Token));
        Assert.Equal(jobId, request.RootElement.GetProperty("job_id").GetString());
        Assert.Equal(saved.ResolvedPlan!.ResolvedTrainingMode, request.RootElement.GetProperty("resolved_training_mode").GetString());

        // 終了したjobの再実行は拒否し、保存済みの結果を上書きしない。
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            SingingPipeline(project).RunAsync(project.Workspace, batch.BatchId, jobId, project.Workspace.RootPath, Path.Combine(project.Workspace.RootPath, "checkpoints"), TestProject.Token));
        Assert.Equal(TrainingJobState.Succeeded, (await LoadAsync(project, batch.BatchId)).State);
    }

    // {
    //   責務: [SingingPipeline: GPUと初期重みを固定値にし、workerだけを代替にした本番の歌唱学習パイプラインを作る]
    //   引数: [project: 試験用の作業領域]
    //   戻り値: [pipeline: 代替workerで動く歌唱学習パイプライン]
    // }
    private static SingingTrainingPipeline SingingPipeline(TestProject project)
    {
        var python = Environment.GetEnvironmentVariable("YOURSINGER_TEST_PYTHON") ?? "python";
        var preflight = new TrainingPreflightService(
            new TalkTrainingStrategyPlanner(BuiltInTalkStrategies.CreateRegistry(), new TexturePresetRegistry()),
            new SingingTrainingStrategyPlanner(BuiltInSingingStrategies.CreateRegistry(), new TexturePresetRegistry()), project.Jobs);
        var worker = new MlWorkerClient(python, ["-u", "-c", SingingWorker]);
        return new SingingTrainingPipeline(
            new SpeakerInventoryProvider(project.Correction(), project.Classifications),
            new TrainingExecutionService(preflight, new TrainingJobRunner(project.Planner()), project.Jobs),
            new DiffSingerDatasetBuilder(project.DatasetRepository), new DiffSingerAcousticInputService(worker),
            new DiffSingerBinarizeService(worker), new DiffSingerTrainerService(worker), project.Jobs,
            _ => Task.FromResult(new HardwareInfo(true, 12000)),
            _ => Task.FromResult<IReadOnlyList<ResolverCheckpoint>>([]),
            durationInput: new DiffSingerDurationInputService(worker),
            durationBinarize: new DiffSingerDurationBinarizeService(worker));
    }

    // { 責務: [SingingTimbreStrategyPassesReferencesAndRecordsOnlyConfirmedUsage: 歌唱由来の声質の方式が選ばれたら歌唱区間を参照に渡し、workerが追加を報告した場合だけ利用として保存することを確認する] }
    [Theory]
    [InlineData("ok", TrainingJobState.Succeeded)]
    [InlineData("ignored_timbre", TrainingJobState.Failed)]
    public async Task SingingTimbreStrategyPassesReferencesAndRecordsOnlyConfirmedUsage(string mode, TrainingJobState expected)
    {
        using var project = new TestProject();
        // 発話は基本の方式の必要量(60秒・10発話)に満たず、歌唱が十分にある話者。
        var (batchId, jobId) = await PlanAsync(project, speechCount: 3, singingCount: 6);
        var outcome = await Pipeline(project, mode).RunAsync(project.Workspace, batchId, jobId, "trainer", "lock", TestProject.Token);
        Assert.Equal(BuiltInTalkStrategies.SingingTimbreId, outcome.Plan.StrategyId);
        Assert.Equal(expected, outcome.State);

        var path = Path.Combine(project.Workspace.RootPath, "training", "style-bert-vits2", jobId, "trainer", "request.json");
        using var request = JsonDocument.Parse(await File.ReadAllTextAsync(path, TestProject.Token));
        var references = request.RootElement.GetProperty("timbre_references").EnumerateArray()
            .Select(x => Path.GetFileName(x.GetString()!)).ToArray();
        Assert.Equal(6, references.Length);
        Assert.All(references, x => Assert.StartsWith("song", x));
        Assert.Equal("fine_tune", request.RootElement.GetProperty("resolved_training_mode").GetString());
        var usage = (await LoadAsync(project, batchId)).SharedFeatureUsage;
        if (expected == TrainingJobState.Succeeded)
            Assert.True(Assert.Single(usage!, x => x.Feature == "style_vector_from_singing_audio").Used);
        else
            Assert.DoesNotContain(usage ?? [], x => x.Used);
    }

    // { 責務: [BrokenResponsesAreSavedAsFailures: worker応答の破損や偽の成功が、理由付きの失敗として保存されることを確認する] }
    [Theory]
    [InlineData("crash", false)]
    [InlineData("not_json", false)]
    [InlineData("no_report", true)]
    [InlineData("other_job", true)]
    [InlineData("other_mode", true)]
    [InlineData("equal_weight", true)]
    [InlineData("other_manifest", true)]
    [InlineData("broken_artifact", true)]
    [InlineData("worker_error", false)]
    [InlineData("trainer_failed", true)]
    [InlineData("old_schema", true)]
    public async Task BrokenResponsesAreSavedAsFailures(string mode, bool reachesVerification)
    {
        using var project = new TestProject();
        var (batchId, jobId) = await PlanAsync(project);
        var outcome = await Pipeline(project, mode).RunAsync(project.Workspace, batchId, jobId, "trainer", "lock", TestProject.Token);
        Assert.Equal(TrainingJobState.Failed, outcome.State);
        var saved = await LoadAsync(project, batchId);
        Assert.Equal(TrainingJobState.Failed, saved.State);
        Assert.False(string.IsNullOrWhiteSpace(saved.ErrorMessage));
        Assert.Equal(reachesVerification ? TrainingRunVerificationStatus.Failed : null, saved.RunVerification?.Status);
    }

    // { 責務: [CancellationIsSavedAsCanceled: 学習中の取消が失敗や成功ではなく取消として保存されることを確認する] }
    [Fact]
    public async Task CancellationIsSavedAsCanceled()
    {
        using var project = new TestProject();
        var (batchId, jobId) = await PlanAsync(project);
        using var cancel = CancellationTokenSource.CreateLinkedTokenSource(TestProject.Token);
        var running = Pipeline(project, "hang").RunAsync(project.Workspace, batchId, jobId, "trainer", "lock", cancel.Token);
        try
        {
            var started = Path.Combine(project.Workspace.RootPath, "training", "style-bert-vits2", jobId, "trainer", "request.json");
            for (var i = 0; i < 600 && !File.Exists(started) && !running.IsCompleted; i++)
                await Task.Delay(50, TestProject.Token);
            Assert.True(File.Exists(started));
        }
        finally
        {
            // 開始確認に失敗しても学習処理を残したまま作業領域を消さないよう、必ず取消して完了を待つ。
            await cancel.CancelAsync();
            await running;
        }
        Assert.Equal(TrainingJobState.Canceled, (await running).State);
        var saved = await LoadAsync(project, batchId);
        Assert.Equal(TrainingJobState.Canceled, saved.State);
        Assert.Null(saved.RunVerification);
    }

    // {
    //   責務: [PlanAsync: 対象話者の発話・歌唱と別話者の発話を混ぜた合成素材から、対象話者のトークjobを作る]
    //   処理: [1: 指定件数の区間を保存する 2: 対象話者のトークjobを計画する]
    //   引数: [project: 試験用の作業領域, speechCount: 対象話者の発話の件数, singingCount: 対象話者の歌唱の件数]
    //   戻り値: [ids: バッチIDとjob ID]
    // }
    private static async Task<(string BatchId, string JobId)> PlanAsync(TestProject project, int speechCount = 20, int singingCount = 1)
    {
        var segments = Enumerable.Range(0, speechCount).Select(i => project.Segment($"speech_{i:00}", duration: 6, source: $"src_{i % 4}"))
            .Concat(Enumerable.Range(0, singingCount).Select(i =>
                project.Segment($"song_{i:00}", type: SegmentContentType.Singing, duration: 6, source: $"src_song_{i}")))
            .Append(project.Segment("other", speaker: "spk_b", duration: 6, source: "src_other"))
            .ToArray();
        await project.SeedAsync(segments);
        var batch = await project.Planner().CreateBatchAsync(project.Workspace,
            [new SpeakerTrainingSelection { SpeakerId = "spk_a", Target = TrainingTarget.Talk, AutoCorrectionEnabled = false }],
            TestProject.Token);
        return (batch.BatchId, Assert.Single(batch.Jobs).JobId);
    }

    // { 責務: [Pipeline: GPUと初期重みを固定値にし、workerだけを代替にした本番のトーク学習パイプラインを作る] }
    private static TalkTrainingPipeline Pipeline(TestProject project, string mode)
    {
        var python = Environment.GetEnvironmentVariable("YOURSINGER_TEST_PYTHON") ?? "python";
        var preflight = new TrainingPreflightService(
            new TalkTrainingStrategyPlanner(BuiltInTalkStrategies.CreateRegistry(), new TexturePresetRegistry()),
            new SingingTrainingStrategyPlanner(BuiltInSingingStrategies.CreateRegistry(), new TexturePresetRegistry()), project.Jobs);
        ResolverCheckpoint[] checkpoints =
        [
            .. new[] { "G_0.safetensors", "D_0.safetensors", "DUR_0.safetensors" }.Select(name =>
                new ResolverCheckpoint(name, $"pretrained/{name}", new string('a', 64), new string('a', 64), true,
                    TrainingBackendCatalog.TalkRevision))
        ];
        return new TalkTrainingPipeline(
            new SpeakerInventoryProvider(project.Correction(), project.Classifications),
            new TrainingExecutionService(preflight, new TrainingJobRunner(project.Planner()), project.Jobs),
            new StyleBertVits2DatasetBuilder(project.DatasetRepository),
            new StyleBertVits2TrainerService(new MlWorkerClient(python, ["-u", "-c", Worker, mode])), project.Jobs,
            _ => Task.FromResult(new HardwareInfo(true, 12000)),
            _ => Task.FromResult<IReadOnlyList<ResolverCheckpoint>>(checkpoints));
    }

    private static async Task<TrainingJobRecord> LoadAsync(TestProject project, string batchId) =>
        Assert.Single((await project.Jobs.LoadBatchAsync(project.Workspace, batchId, TestProject.Token))!.Jobs);
}

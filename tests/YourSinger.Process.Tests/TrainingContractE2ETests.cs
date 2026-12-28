using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Repositories;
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
        report=dict(schema_version='2',job_id=payload['job_id'],resolved_mode=payload['resolved_training_mode'],observed_mode=payload['resolved_training_mode'],seed=payload['seed'],resource_revision=dict(lock='style-bert-vits2-training.lock.json',sha256='0'*64),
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
            job=Path(payload['project_root'])/'training'/'diffsinger'/payload['job_id']
            config=job/'config.yaml'
            config.write_text('exp_name: fixture\n',encoding='utf-8')
            # 公式binarizationと同じく、学習item名(segment_ + 区間IDのSHA-256)をbinary/train.names.jsonへ記録する。
            dataset=json.loads((job/'dataset.json').read_text(encoding='utf-8'))
            names=['segment_'+hashlib.sha256(item['segment_id'].encode('utf-8')).hexdigest() for item in dataset['items']]
            binary=job/'binary'; binary.mkdir(parents=True,exist_ok=True)
            (binary/'train.names.json').write_text(json.dumps({'names':names}),encoding='utf-8')
            reply(dict(config_path=str(config)))
        elif command=='train_diffsinger' and payload['exp_name'].endswith('-duration'):
            out=Path(payload['output_dir']); out.mkdir(parents=True,exist_ok=True)
            (out/'trainer.log').write_text('fixture duration\\n',encoding='utf-8')
            ck=out/'checkpoints'/payload['exp_name']; ck.mkdir(parents=True,exist_ok=True)
            (ck/'model_ckpt_steps_1.ckpt').write_bytes(b'weights')
            ckpt=ck/'model_ckpt_steps_1.ckpt'
            manifest_path=out.parent/'train_weights.json'
            manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
            digest=hashlib.sha256(manifest_path.read_bytes()).hexdigest()
            report=dict(schema_version='2',job_id=payload['job_id'],resolved_mode=payload['resolved_training_mode'],observed_mode=payload['resolved_training_mode'],seed=payload['seed'],resource_revision=dict(lock='diffsinger-source.lock.json',sha256='0'*64),
                trainer_exit_code=0,initialization_observed=None,
                artifacts=[dict(kind='checkpoint',path=ckpt.relative_to(out).as_posix(),sha256=hashlib.sha256(ckpt.read_bytes()).hexdigest())],
                weight_sampling=dict(applied=True,sampler_version='weighted-bucket-v1',seed=payload['seed'],item_count=len(manifest['items']),
                    min_weight=0.1,max_weight=1.0,manifest_sha256=digest,iterations=1,last_epoch=0))
            reply(dict(log_path=str(out/'trainer.log'),config_sha256=hashlib.sha256(Path(payload['config_path']).read_bytes()).hexdigest(),run_report=report))
        elif command=='train_diffsinger':
            out=Path(payload['output_dir']); out.mkdir(parents=True,exist_ok=True)
            config=Path(payload['config_path'])
            manifest_path=out.parent/'train_weights.json'
            manifest=json.loads(manifest_path.read_text(encoding='utf-8'))
            digest=hashlib.sha256(manifest_path.read_bytes()).hexdigest()
            (out/'model.safetensors').write_bytes(b'weights')
            (out/'trainer.log').write_text('fixture\n',encoding='utf-8')
            (out/'request.json').write_text(json.dumps(payload),encoding='utf-8')
            report=dict(schema_version='2',job_id=payload['job_id'],resolved_mode=payload['resolved_training_mode'],observed_mode=payload['resolved_training_mode'],seed=payload['seed'],resource_revision=dict(lock='diffsinger-source.lock.json',sha256='0'*64),
                trainer_exit_code=0,initialization_observed=None,
                artifacts=[dict(kind='model_weights',path='model.safetensors',sha256=hashlib.sha256(b'weights').hexdigest())],
                weight_sampling=dict(applied=True,sampler_version='weighted-bucket-v1',seed=payload['seed'],item_count=len(manifest['items']),
                    min_weight=0.1,max_weight=1.0,manifest_sha256=digest,iterations=1,last_epoch=0))
            reply(dict(log_path=str(out/'trainer.log'),config_sha256=hashlib.sha256(config.read_bytes()).hexdigest(),run_report=report))
        else:
            print(json.dumps(dict(request_id=request['request_id'],status='error',error='unknown command')))
        """;

    // {
    //   責務: [TrainWeightChangeChangesSnapshotAndTrainingInput: 区間の学習重みの入力(ASR信頼度)を1件だけ変えると、素材のsnapshot・学習入力の指紋・学習器へ渡す重み一覧が変わることを確認する]
    //   処理: [1: 同じ素材の2つの作業領域を用意し、片方の1区間だけ信頼度を下げる 2: 両方のjobを作って指紋を比べる 3: 両方を代替workerで学習し、重み一覧の該当区間を比べる]
    //   補足: [重みは観測データから決まる。学習器の出力は見ない。代替workerの成功は契約の照合であり、重みの学習効果を示さない]
    // }
    [Fact]
    public async Task TrainWeightChangeChangesSnapshotAndTrainingInput()
    {
        using var before = new TestProject();
        using var after = new TestProject();
        var (batchA, jobA) = await PlanAsync(before);
        var (batchB, jobB) = await PlanAsync(after, editFirstSpeech: s => s.AsrConfidence = 0.2);
        var a = await LoadAsync(before, batchA);
        var b = await LoadAsync(after, batchB);
        Assert.NotEqual(a.DatasetFingerprint, b.DatasetFingerprint);
        Assert.NotEqual(a.InputFingerprint, b.InputFingerprint);

        Assert.Equal(TrainingJobState.Succeeded, (await Pipeline(before, "ok").RunAsync(before.Workspace, batchA, jobA, "trainer", "lock", TestProject.Token)).State);
        Assert.Equal(TrainingJobState.Succeeded, (await Pipeline(after, "ok").RunAsync(after.Workspace, batchB, jobB, "trainer", "lock", TestProject.Token)).State);
        var weightsA = await ReadTrainingWeightsAsync(before, jobA);
        var weightsB = await ReadTrainingWeightsAsync(after, jobB);
        Assert.NotEqual(weightsA["speech_00"], weightsB["speech_00"]);
        Assert.NotEqual(await ManifestHashAsync(before, jobA), await ManifestHashAsync(after, jobB));
    }

    // {
    //   責務: [TrainingModeChangeChangesInputFingerprintButNotSnapshot: 同じ素材で学習方式(fine_tune と from_scratch)だけを変えると、素材のsnapshotは変わらず学習入力の指紋と契約の指紋だけが変わることを確認する]
    //   処理: [1: 同じ素材の2つの作業領域で方式だけを変えてjobを作る 2: 素材の指紋・契約の指紋・学習入力の指紋を比べる 3: fine_tune は代替workerで学習し方式を確認する 4: from_scratch は固定版のトークで実行されず、学習要求が作られないことを確認する]
    //   補足: [固定版のトーク(SBV2)は from_scratch に対応しないため、from_scratch の成功は確認できない。その理由が停止理由に残ることを確かめる]
    // }
    [Fact]
    public async Task TrainingModeChangeChangesInputFingerprintButNotSnapshot()
    {
        using var fineTune = new TestProject();
        using var fromScratch = new TestProject();
        var (batchA, jobA) = await PlanAsync(fineTune, mode: TrainingMode.FineTune);
        var (batchB, jobB) = await PlanAsync(fromScratch, mode: TrainingMode.FromScratch);
        var a = await LoadAsync(fineTune, batchA);
        var b = await LoadAsync(fromScratch, batchB);
        Assert.Equal(a.DatasetFingerprint, b.DatasetFingerprint);
        Assert.NotEqual(TrainingJobContractFingerprint.Compute(a), TrainingJobContractFingerprint.Compute(b));
        Assert.NotEqual(a.InputFingerprint, b.InputFingerprint);

        var fineOutcome = await Pipeline(fineTune, "ok").RunAsync(fineTune.Workspace, batchA, jobA, "trainer", "lock", TestProject.Token);
        Assert.True(fineOutcome.State == TrainingJobState.Succeeded, string.Join(" / ", fineOutcome.StopReasons));
        Assert.Equal("fine_tune", await ReadRequestModeAsync(fineTune, jobA));

        var scratchOutcome = await Pipeline(fromScratch, "ok").RunAsync(fromScratch.Workspace, batchB, jobB, "trainer", "lock", TestProject.Token);
        Assert.Null(scratchOutcome.State);
        Assert.Contains(scratchOutcome.StopReasons, x => x.Contains("from_scratch", StringComparison.Ordinal));
        Assert.False(File.Exists(Path.Combine(fromScratch.Workspace.RootPath, "training", "style-bert-vits2", jobB, "trainer", "request.json")));
    }

    // { 責務: [SingingMixedMaterialFlowsFromJobToVerificationState: 歌唱の対象話者の歌唱だけが重み一覧と学習要求に渡り、初期重み未観測の成功は未確認として保存されることを確認する] }
    [Fact]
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

    // {
    //   責務: [MaterialProblemsAreSavedAsUserVisibleState: 未知の信頼度・未校正のMFAが、学習の評価に値なしの利用者向けの状態として保存されることを確認する]
    //   処理: [1: 対象話者の1区間に問題を入れてjobを作る 2: 代替workerで学習し、job の状態を保存された記録と照合する 3: 保存された評価の該当区間の状態を確認する]
    //   引数: [kind: 問題の種類(unknown_confidence・uncalibrated_mfa)]
    //   補足: [未知・未校正の値は0として扱わず、値なしの状態のまま保存する。破損音声は別のテストで扱う]
    // }
    [Theory]
    [InlineData("unknown_confidence")]
    [InlineData("uncalibrated_mfa")]
    public async Task MaterialProblemsAreSavedAsUserVisibleState(string kind)
    {
        using var project = new TestProject();
        Action<UniversalVoiceSegment> edit = kind == "unknown_confidence"
            ? s => { s.AsrConfidence = 0; s.AsrConfidenceStatus = ConfidenceStatus.LegacyUnknown; }
        : s => { s.AlignmentConfidence = 0; s.AlignmentConfidenceStatus = ConfidenceStatus.Uncalibrated; };
        var (batchId, jobId) = await PlanAsync(project, editFirstSpeech: edit);
        var outcome = await Pipeline(project, "ok").RunAsync(project.Workspace, batchId, jobId, "trainer", "lock", TestProject.Token);

        var saved = await LoadAsync(project, batchId);
        Assert.Equal(outcome.State, saved.State);
        if (saved.State == TrainingJobState.Failed)
            Assert.False(string.IsNullOrWhiteSpace(saved.ErrorMessage));
        else
            Assert.Equal(TrainingRunVerificationStatus.Unverified, saved.RunVerification?.Status);

        var assessment = await new TrainingAssessmentRepository().LoadAsync(project.Workspace, jobId, TestProject.Token);
        var item = Assert.Single(assessment!.Items, x => x.SegmentId == "speech_00");
        if (kind == "unknown_confidence")
        {
            Assert.Equal(ConfidenceStatus.LegacyUnknown, item.Quality.Components["asr_confidence"].Status);
            Assert.Null(item.Quality.Components["asr_confidence"].Value);
        }
        else
        {
            Assert.Equal(ConfidenceStatus.Uncalibrated, item.Quality.Components["alignment_confidence"].Status);
            Assert.Null(item.Quality.Components["alignment_confidence"].Value);
        }
    }

    // {
    //   責務: [BrokenAudioIsSavedAsUnreadableAudio: 音声が壊れた区間を除外して学習が成功し、読めない理由つきで評価に保存されることを確認する]
    //   処理: [1: 対象話者の1区間の音声を壊してjobを作る 2: 学習を実行し、結果が Succeeded であることを確認する 3: 評価の該当区間が unreadable_audio として除外されて保存されたことを確認する]
    //   補足: [壊れた区間は excluded/unreadable_audio とし、残りの eligible 区間で学習を続行する設計(docs/design/packets/training-a01-a19.md)に従う]
    // }
    [Fact]
    public async Task BrokenAudioIsSavedAsUnreadableAudio()
    {
        using var project = new TestProject();
        var (batchId, jobId) = await PlanAsync(project, corruptFirstSpeechAudio: true);
        var outcome = await Pipeline(project, "ok").RunAsync(project.Workspace, batchId, jobId, "trainer", "lock", TestProject.Token);
        Assert.Equal(TrainingJobState.Succeeded, outcome.State);
        var assessment = await new TrainingAssessmentRepository().LoadAsync(project.Workspace, jobId, TestProject.Token);
        var item = Assert.Single(assessment!.Items, x => x.SegmentId == "speech_00");
        Assert.NotEqual("eligible", item.Eligibility);
        Assert.Contains("unreadable_audio", item.ReasonCodes);
    }

    // {
    //   責務: [WrongSpeakerSegmentIsExcludedFromTalkTraining: 別話者の発話が学習の重み一覧と学習要求に入らず、対象話者の評価にも載らないことを確認する]
    //   処理: [1: 対象話者の発話と別話者の発話を含む素材からjobを作る 2: 代替workerで学習する 3: 重み一覧と学習要求に別話者の区間が無く、評価の候補にも載らないことを確認する]
    //   補足: [別話者の区間は対象話者の候補にしないため評価に載らない。確認済みの誤話者除外を評価へ保存する配線は未実装（設計判断待ち）。代替workerの成功は契約の照合であり、重みの学習効果を示さない]
    // }
    [Fact]
    public async Task WrongSpeakerSegmentIsExcludedFromTalkTraining()
    {
        using var project = new TestProject();
        var (batchId, jobId) = await PlanAsync(project);
        var outcome = await Pipeline(project, "ok").RunAsync(project.Workspace, batchId, jobId, "trainer", "lock", TestProject.Token);
        Assert.Equal(TrainingJobState.Succeeded, outcome.State);

        var weights = await ReadTrainingWeightsAsync(project, jobId);
        Assert.NotEmpty(weights);
        Assert.DoesNotContain("other", weights.Keys);

        using var request = JsonDocument.Parse(await File.ReadAllTextAsync(
            Path.Combine(project.Workspace.RootPath, "training", "style-bert-vits2", jobId, "trainer", "request.json"), TestProject.Token));
        Assert.DoesNotContain("other", request.RootElement.GetRawText(), StringComparison.Ordinal);

        var assessment = await new TrainingAssessmentRepository().LoadAsync(project.Workspace, jobId, TestProject.Token);
        Assert.DoesNotContain(assessment!.Items, x => x.SegmentId == "other");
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
    //   引数: [project: 試験用の作業領域, speechCount: 対象話者の発話の件数, singingCount: 対象話者の歌唱の件数, editFirstSpeech: 先頭の発話の値を変える処理(省略可), mode: 学習方式, corruptFirstSpeechAudio: 先頭の発話の音声を壊すか]
    //   戻り値: [ids: バッチIDとjob ID]
    // }
    private static async Task<(string BatchId, string JobId)> PlanAsync(TestProject project, int speechCount = 20, int singingCount = 1,
        Action<UniversalVoiceSegment>? editFirstSpeech = null, TrainingMode mode = TrainingMode.Auto, bool corruptFirstSpeechAudio = false)
    {
        var segments = Enumerable.Range(0, speechCount).Select(i => project.Segment($"speech_{i:00}", duration: 6, source: $"src_{i % 4}"))
            .Concat(Enumerable.Range(0, singingCount).Select(i =>
                project.Segment($"song_{i:00}", type: SegmentContentType.Singing, duration: 6, source: $"src_song_{i}")))
            .Append(project.Segment("other", speaker: "spk_b", duration: 6, source: "src_other"))
            .ToArray();
        editFirstSpeech?.Invoke(segments.First(x => x.SegmentId == "speech_00"));
        await project.SeedAsync(segments);
        if (corruptFirstSpeechAudio)
            await File.WriteAllBytesAsync(Path.Combine(project.Workspace.RootPath, "segments", "speech_00.wav"), [0x00, 0x01, 0x02], TestProject.Token);
        var selection = new SpeakerTrainingSelection { SpeakerId = "spk_a", Target = TrainingTarget.Talk, AutoCorrectionEnabled = false };
        if (mode != TrainingMode.Auto)
            selection = new SpeakerTrainingSelection
            {
                SpeakerId = "spk_a",
                Target = TrainingTarget.Talk,
                AutoCorrectionEnabled = false,
                TalkOptions = new()
                {
                    Mode = mode,
                    Texture = new TrainingTextureRequest { Preset = "natural" },
                    BaseCheckpoints = mode == TrainingMode.FineTune ? TalkBaseCheckpoints() : []
                }
            };
        var batch = await project.Planner().CreateBatchAsync(project.Workspace, [selection], TestProject.Token);
        return (batch.BatchId, Assert.Single(batch.Jobs).JobId);
    }

    // {
    //   責務: [TalkBaseCheckpoints: fine_tune に渡すトークの初期重み(G・D・DUR)の指定を作る。Pipelineの解決結果と同じ名前・hashにする]
    //   戻り値: [components: 初期重みの指定の一覧]
    // }
    private static List<TrainingInitializationComponent> TalkBaseCheckpoints() =>
        [.. new[] { "G_0.safetensors", "D_0.safetensors", "DUR_0.safetensors" }.Select(name =>
            new TrainingInitializationComponent { Name = name, Sha256 = new string('a', 64), Path = $"pretrained/{name}" })];

    // { 責務: [ReadTrainingWeightsAsync: 学習器へ渡した重み一覧から、区間ごとの学習重みを読む] 引数: [project: 作業領域, jobId: 対象job] 戻り値: [weights: 区間IDから学習重みへの対応] }
    private static async Task<Dictionary<string, double>> ReadTrainingWeightsAsync(TestProject project, string jobId)
    {
        using var manifest = JsonDocument.Parse(await File.ReadAllTextAsync(ManifestPath(project, jobId), TestProject.Token));
        return manifest.RootElement.GetProperty("items").EnumerateArray()
            .ToDictionary(x => x.GetProperty("segment_id").GetString()!, x => x.GetProperty("training_weight").GetDouble(), StringComparer.Ordinal);
    }

    // { 責務: [ManifestHashAsync: 学習器へ渡した重み一覧ファイルのSHA-256を計算する] 引数: [project: 作業領域, jobId: 対象job] 戻り値: [hash: 16進のSHA-256] }
    private static async Task<string> ManifestHashAsync(TestProject project, string jobId) =>
        Convert.ToHexString(System.Security.Cryptography.SHA256.HashData(await File.ReadAllBytesAsync(ManifestPath(project, jobId), TestProject.Token))).ToLowerInvariant();

    // { 責務: [ReadRequestModeAsync: 代替workerが受け取った学習要求の学習方式を読む] 引数: [project: 作業領域, jobId: 対象job] 戻り値: [mode: 学習方式の文字列] }
    private static async Task<string?> ReadRequestModeAsync(TestProject project, string jobId)
    {
        using var request = JsonDocument.Parse(await File.ReadAllTextAsync(
            Path.Combine(project.Workspace.RootPath, "training", "style-bert-vits2", jobId, "trainer", "request.json"), TestProject.Token));
        return request.RootElement.GetProperty("resolved_training_mode").GetString();
    }

    // { 責務: [ManifestPath: job の学習入力に置かれた重み一覧のパスを作る] 引数: [project: 作業領域, jobId: 対象job] 戻り値: [path: 重み一覧の絶対パス] }
    private static string ManifestPath(TestProject project, string jobId) =>
        Path.Combine(project.Workspace.RootPath, "training", "style-bert-vits2", jobId, TrainingWeightManifest.FileName);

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

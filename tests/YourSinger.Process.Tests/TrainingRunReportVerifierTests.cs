using System.Security.Cryptography;
using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// worker の実行記録と計画の照合を確認する。初期重みの実読込の観測は worker 側(#93/#94)が未実装のため、未観測の扱いも確認する。
public sealed class TrainingRunReportVerifierTests : IDisposable
{
    private readonly string _input = Path.Combine(Path.GetTempPath(), "YourSinger.Tests", Guid.NewGuid().ToString("N"));
    private readonly string _output;

    public TrainingRunReportVerifierTests()
    {
        // 実際の配置と同じく、学習出力の親をジョブの学習入力にして重み一覧を置く。
        _output = Path.Combine(_input, "trainer");
        Directory.CreateDirectory(_output);
        File.WriteAllText(ManifestPath, Manifest("job-1", "fp"));
        File.WriteAllText(Path.Combine(_output, "m.safetensors"), "weights");
    }

    public void Dispose()
    {
        if (Directory.Exists(_input)) Directory.Delete(_input, true);
    }

    private static string Hash(string text) => Convert.ToHexStringLower(SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(text)));

    private string ManifestPath => Path.Combine(_input, TrainingWeightManifest.FileName);

    private static string Manifest(string jobId, string fingerprint) =>
        $$"""{"schema_version":"1","job_id":"{{jobId}}","policy_version":"p","input_fingerprint":"{{fingerprint}}","items":[]}""";

    private static TrainingJobRecord Job(string? mode = "fine_tune", int? seed = 7, params (string Name, string Sha)[] components) => new()
    {
        JobId = "job-1",
        SpeakerId = "spk_a",
        Target = TrainingTarget.Talk,
        DatasetFingerprint = "fp",
        Seed = seed,
        ResolvedPlan = new TrainingResolvedPlanRecord
        {
            ManifestHash = "h",
            InventoryRevision = "r",
            Executable = true,
            ResolvedTrainingMode = mode,
            Stages = mode is null ? [] :
            [
                new TrainingResolvedStageRecord
                {
                    StageId = "s", OperationId = "o", Mode = mode,
                    Initialization = mode == "fine_tune"
                        ? Pretrained(components)
                        : new TrainingInitialization { Type = TrainingJobVocabulary.RandomInitialization }
                }
            ]
        }
    };

    private static TrainingRunReport Report(string? mode = "fine_tune", int? seed = 7, int exit = 0, string? path = "m.safetensors",
        string? sha = null, TrainingInitialization? observed = null, string schema = "2", string jobId = "job-1",
        string? evidence = TrainingInitializationEvidence.Loaded, bool sampled = true) => new()
        {
            SchemaVersion = schema,
            JobId = jobId,
            ResolvedMode = mode,
            ObservedMode = mode,
            Seed = seed,
            TrainerExitCode = exit,
            InitializationObserved = observed,
            InitializationEvidence = observed is null ? null : evidence,
            ResourceRevision = new TrainingResourceRevision { Lock = "diffsinger-source.lock.json", Sha256 = Hash("lock") },
            WeightSampling = sampled ? new TrainingWeightSamplingRecord { Applied = true, SamplerVersion = "weighted-bucket-v1", Seed = seed, ItemCount = 1, Iterations = 1, ManifestSha256 = Hash(Manifest("job-1", "fp")) } : null,
            Artifacts = path is null ? [] : [new TrainingRunArtifact { Kind = "model_weights", Path = path, Sha256 = sha ?? Hash("weights") }]
        };

    private static TrainingInitialization Pretrained(params (string Name, string Sha)[] components) => new()
    {
        Type = TrainingJobVocabulary.PretrainedCheckpoint,
        Components = [.. components.Select(x => new TrainingInitializationComponent { Name = x.Name, Sha256 = x.Sha, Path = "p" })]
    };

    [Fact]
    public void MatchingReportWithObservedInitialization_IsVerified()
    {
        var job = Job("fine_tune", 7, ("G", "aa"));
        var record = TrainingRunReportVerifier.Verify(job, Report(observed: Pretrained(("G", "AA"))), _output);
        Assert.Equal(TrainingRunVerificationStatus.Verified, record.Status);
    }

    [Fact]
    public void StagedInitialization_WithMatchingHashes_IsUnverifiedBecauseLoadingWasNotObserved()
    {
        var record = TrainingRunReportVerifier.Verify(Job("fine_tune", 7, ("G", "aa")),
            Report(observed: Pretrained(("G", "aa")), evidence: TrainingInitializationEvidence.StagedBeforeLaunch), _output);
        Assert.Equal(TrainingRunVerificationStatus.Unverified, record.Status);
        Assert.Contains(record.Problems, x => x.Contains("起動前"));
    }

    [Fact]
    public void UnobservedInitialization_IsUnverified_NotVerified()
    {
        var record = TrainingRunReportVerifier.Verify(Job("fine_tune", 7, ("G", "aa")), Report(), _output);
        Assert.Equal(TrainingRunVerificationStatus.Unverified, record.Status);
        Assert.NotEmpty(record.Problems);
    }

    [Fact]
    public void MissingLegacyOrForeignReports_Fail()
    {
        Assert.Equal(TrainingRunVerificationStatus.Failed, TrainingRunReportVerifier.Verify(Job(), null, _output).Status);
        Assert.Equal(TrainingRunVerificationStatus.Failed, TrainingRunReportVerifier.Verify(Job(), Report(schema: "0"), _output).Status);
        Assert.Equal(TrainingRunVerificationStatus.Failed, TrainingRunReportVerifier.Verify(Job(), Report(jobId: "other"), _output).Status);
    }

    // {
    //   責務: [MissingOrMalformedResourceRevision_Fails: 資源revisionが無い・形式が不正な実行記録を失敗にすることを確認する]
    //   処理: [1: revisionを省いた記録を照合する 2: sha256が16進64桁でないrevisionを照合する]
    //   エラー: [どちらも Failed にならなければテストが失敗する]
    // }
    [Fact]
    public void MissingOrMalformedResourceRevision_Fails()
    {
        // 資源revisionが無い・sha256の形式が不正な実行は、どの資源で学習したか特定できないため成功にしない。
        var artifacts = new[] { new TrainingRunArtifact { Kind = "w", Path = "m.safetensors", Sha256 = Hash("weights") } };
        var missing = new TrainingRunReport
        {
            SchemaVersion = "2",
            JobId = "job-1",
            ResolvedMode = "fine_tune",
            ObservedMode = "fine_tune",
            Seed = 7,
            TrainerExitCode = 0,
            Artifacts = [.. artifacts]
        };
        var record = TrainingRunReportVerifier.Verify(Job(), missing, _output);
        Assert.Equal(TrainingRunVerificationStatus.Failed, record.Status);
        Assert.Contains(record.Problems, x => x.Contains("資源revision"));
        var malformed = new TrainingRunReport
        {
            SchemaVersion = "2",
            JobId = "job-1",
            ResolvedMode = "fine_tune",
            ObservedMode = "fine_tune",
            Seed = 7,
            TrainerExitCode = 0,
            Artifacts = [.. artifacts],
            ResourceRevision = new TrainingResourceRevision { Lock = "diffsinger-source.lock.json", Sha256 = "not-a-hash" }
        };
        Assert.Equal(TrainingRunVerificationStatus.Failed, TrainingRunReportVerifier.Verify(Job(), malformed, _output).Status);
    }

    [Fact]
    public void ModeFallback_SeedMismatch_AndNonZeroExit_Fail()
    {
        var fallback = TrainingRunReportVerifier.Verify(Job("fine_tune"), Report("from_scratch"), _output);
        Assert.Equal(TrainingRunVerificationStatus.Failed, fallback.Status);
        Assert.Contains(fallback.Problems, x => x.Contains("学習モードが計画と違います"));
        Assert.Equal(TrainingRunVerificationStatus.Failed, TrainingRunReportVerifier.Verify(Job(seed: 7), Report(seed: 8), _output).Status);
        Assert.Equal(TrainingRunVerificationStatus.Failed, TrainingRunReportVerifier.Verify(Job(), Report(exit: 1), _output).Status);
    }

    [Fact]
    public void FromScratch_ThatLoadedAPretrainedWeight_FailsAndFineTuneWithDifferentWeightsFails()
    {
        var scratch = TrainingRunReportVerifier.Verify(Job("from_scratch"),
            Report("from_scratch", observed: Pretrained(("G", "aa"))), _output);
        Assert.Equal(TrainingRunVerificationStatus.Failed, scratch.Status);
        var wrong = TrainingRunReportVerifier.Verify(Job("fine_tune", 7, ("G", "aa")),
            Report(observed: Pretrained(("G", "bb"))), _output);
        Assert.Equal(TrainingRunVerificationStatus.Failed, wrong.Status);
    }

    [Theory]
    [InlineData("missing.safetensors")]
    [InlineData("../outside.safetensors")]
    [InlineData("C:/x/m.safetensors")]
    public void MissingOutsideAndAbsoluteArtifacts_Fail(string path)
    {
        Assert.Equal(TrainingRunVerificationStatus.Failed, TrainingRunReportVerifier.Verify(Job(), Report(path: path), _output).Status);
    }

    [Fact]
    public void TamperedHashAndEmptyArtifacts_Fail()
    {
        Assert.Equal(TrainingRunVerificationStatus.Failed, TrainingRunReportVerifier.Verify(Job(), Report(sha: Hash("other")), _output).Status);
        Assert.Equal(TrainingRunVerificationStatus.Failed, TrainingRunReportVerifier.Verify(Job(), Report(path: null), _output).Status);
        File.WriteAllText(Path.Combine(_output, "m.safetensors"), "");
        Assert.Equal(TrainingRunVerificationStatus.Failed, TrainingRunReportVerifier.Verify(Job(), Report(), _output).Status);
    }

    [Fact]
    public void Parse_ReadsTheWorkerJsonAndRejectsGarbage()
    {
        using var document = JsonDocument.Parse("""
            {"schema_version":"1","job_id":"job-1","resolved_mode":"fine_tune","seed":7,"trainer_exit_code":0,
             "initialization_observed":null,"artifacts":[{"kind":"model_weights","path":"m.safetensors","sha256":"x"}]}
            """);
        var report = TrainingRunReportVerifier.Parse(document.RootElement);
        Assert.Equal("fine_tune", report!.ResolvedMode);
        Assert.Single(report.Artifacts);
        Assert.Null(TrainingRunReportVerifier.Parse(null));
        using var bad = JsonDocument.Parse("""{"artifacts":"nope"}""");
        Assert.Null(TrainingRunReportVerifier.Parse(bad.RootElement));
    }

    [Fact]
    public void TrainerPayload_CarriesThePlannedInitialization_AndIsNullWithoutAPlan()
    {
        var job = Job("fine_tune", 7, ("G_0.safetensors", "aa"));
        var json = JsonSerializer.Serialize(YourSinger.Process.Processing.Talk.StyleBertVits2TrainerService.InitializationPayload(job));
        Assert.Contains("pretrained_checkpoint", json);
        Assert.Contains("G_0.safetensors", json);
        job.ResolvedPlan = null;
        Assert.Null(YourSinger.Process.Processing.Talk.StyleBertVits2TrainerService.InitializationPayload(job));
    }

    [Fact]
    public void DiffSingerPayload_ResolvesCheckpointsInsideTheWorkspaceOnly()
    {
        var workspace = new YourSinger.Data.Processing.ProjectWorkspace(_output);
        var job = Job("fine_tune", 7, ("acoustic", "aa"));
        var json = JsonSerializer.Serialize(YourSinger.Process.Processing.Singing.DiffSingerTrainerService.InitializationPayload(workspace, job));
        Assert.Contains(Path.GetFullPath(_output).Replace("\\", "\\\\"), json);
        job.ResolvedPlan!.Stages[0].Initialization!.Components[0] = new TrainingInitializationComponent { Name = "acoustic", Sha256 = "aa", Path = "../escape.ckpt" };
        Assert.Throws<InvalidOperationException>(() =>
            YourSinger.Process.Processing.Singing.DiffSingerTrainerService.InitializationPayload(workspace, job));
        job.ResolvedPlan = null;
        Assert.Null(YourSinger.Process.Processing.Singing.DiffSingerTrainerService.InitializationPayload(workspace, job));
    }

    [Fact]
    public async Task DiffSingerTrainer_SendsThePlanAndRecordsTheVerification() =>
        await RunDiffSingerTrainer(echoConfig: true);

    [Fact]
    public async Task DiffSingerTrainer_RejectsAReportWhoseConfigHashDiffers() =>
        await Assert.ThrowsAsync<InvalidOperationException>(() => RunDiffSingerTrainer(echoConfig: false));

    [Fact]
    public async Task DiffSingerTrainer_SendsCpuThreadsWhenSpecified() =>
        await RunDiffSingerTrainer(echoConfig: true, cpuThreads: 4, cpuCheck: "assert payload['cpu_threads']==4");

    // {
    //   責務: [RunDiffSingerTrainer: 合成ワーカーでDiffSinger Trainerを起動し、payloadと実行記録の照合を確認する]
    //   引数: [echoConfig: 報告するconfig hashを正しく返すか, cpuThreads: ジョブのCPUスレッド数(null は未指定), cpuCheck: 合成ワーカーが実行するpython上のpayload照合文]
    //   エラー: [報告hashが違う、または照合が失敗する場合は例外]
    // }
    private async Task RunDiffSingerTrainer(bool echoConfig, int? cpuThreads = null,
        string cpuCheck = "assert 'cpu_threads' not in payload")
    {
        using var project = new TestProject();
        var output = Path.Combine(project.Workspace.RootPath, "training", "diffsinger", "job-1", "trainer");
        Directory.CreateDirectory(Path.Combine(output, "checkpoints", "job-1"));
        File.WriteAllText(Path.Combine(output, "checkpoints", "job-1", "model_ckpt_steps_1.ckpt"), "trained");
        var sha = Hash("trained");
        var code = $$"""
            import json,sys
            request=json.loads(sys.stdin.readline()); payload=request['payload']
            assert payload['resolved_training_mode']=='from_scratch' and payload['job_id']=='job-1' and payload['seed']==7
            assert payload['initialization']['type']=='random_initialization'
            {{cpuCheck}}
            report=dict(schema_version='2',job_id='job-1',resolved_mode='from_scratch',observed_mode='from_scratch',seed=7,trainer_exit_code=0,resource_revision=dict(lock='diffsinger-source.lock.json',sha256='0'*64),
                        initialization_observed=dict(type='random_initialization',components=[]),initialization_evidence='staged_before_launch',
                        artifacts=[dict(kind='checkpoint',path='checkpoints/job-1/model_ckpt_steps_1.ckpt',sha256='{{sha}}')])
            print(json.dumps(dict(request_id=request['request_id'],status='ok',result=dict(log_path='x.log',config_sha256=payload['expected_config_sha256'] if {{echoConfig}} else 'bad',run_report=report))))
            """;
        var python = Environment.GetEnvironmentVariable("YOURSINGER_TEST_PYTHON") ?? "python";
        var service = new YourSinger.Process.Processing.Singing.DiffSingerTrainerService(
            new YourSinger.Process.Processing.Ml.Bridge.MlWorkerClient(python, ["-u", "-c", code]));
        var job = Job("from_scratch", 7);
        var typed = new TrainingJobRecord
        {
            JobId = "job-1",
            SpeakerId = "spk_a",
            Target = TrainingTarget.Singing,
            DatasetFingerprint = "fp",
            Seed = 7,
            CpuThreads = cpuThreads,
            ResolvedPlan = job.ResolvedPlan
        };
        var configPath = Path.Combine(project.Workspace.RootPath, "config.yaml");
        File.WriteAllText(configPath, "use_energy_embed: false\n");
        await service.TrainAsync(project.Workspace, typed, configPath, TestProject.Token);
        Assert.Equal(TrainingRunVerificationStatus.Unverified, typed.RunVerification!.Status);
    }

    [Fact]
    public void TalkJobsWithAnAssessment_RequireTheWeightedSamplerToHaveRun()
    {
        var job = Job();
        job.InputFingerprint = "fp";
        var missing = TrainingRunReportVerifier.Verify(job, Report(sampled: false), _output);
        Assert.Equal(TrainingRunVerificationStatus.Failed, missing.Status);
        Assert.Contains(missing.Problems, x => x.Contains("重み付きサンプリング"));
        Assert.NotEqual(TrainingRunVerificationStatus.Failed, TrainingRunReportVerifier.Verify(job, Report(), _output).Status);
        var unused = new TrainingRunReport
        {
            SchemaVersion = "2",
            JobId = "job-1",
            ResolvedMode = "fine_tune",
            ObservedMode = "fine_tune",
            Seed = 7,
            TrainerExitCode = 0,
            WeightSampling = new TrainingWeightSamplingRecord { Applied = true, SamplerVersion = "v", Seed = 7, Iterations = 0 },
            Artifacts = [new TrainingRunArtifact { Kind = "w", Path = "m.safetensors", Sha256 = Hash("weights") }]
        };
        Assert.Equal(TrainingRunVerificationStatus.Failed, TrainingRunReportVerifier.Verify(job, unused, _output).Status);
        var wrongSeed = new TrainingRunReport
        {
            SchemaVersion = "2",
            JobId = "job-1",
            ResolvedMode = "fine_tune",
            ObservedMode = "fine_tune",
            Seed = 7,
            TrainerExitCode = 0,
            WeightSampling = new TrainingWeightSamplingRecord { Applied = true, SamplerVersion = "v", Seed = 8, Iterations = 2 },
            Artifacts = [new TrainingRunArtifact { Kind = "w", Path = "m.safetensors", Sha256 = Hash("weights") }]
        };
        Assert.Equal(TrainingRunVerificationStatus.Failed, TrainingRunReportVerifier.Verify(job, wrongSeed, _output).Status);
    }

    [Theory]
    [InlineData(null, "重み一覧(train_weights.json)がありません")]
    [InlineData("changed", "hashが、ジョブの重み一覧と一致しません")]
    public void MissingOrChangedWeightManifest_Fails(string? content, string reason)
    {
        var job = Job();
        job.InputFingerprint = "fp";
        var report = Report();
        if (content is null) File.Delete(ManifestPath);
        else File.WriteAllText(ManifestPath, content);
        var record = TrainingRunReportVerifier.Verify(job, report, _output);
        Assert.Equal(TrainingRunVerificationStatus.Failed, record.Status);
        Assert.Contains(record.Problems, x => x.Contains(reason));
    }

    [Theory]
    [InlineData("other", "fp")]
    [InlineData("job-1", "other")]
    public void WeightManifestOfAnotherInput_Fails(string jobId, string fingerprint)
    {
        var content = Manifest(jobId, fingerprint);
        File.WriteAllText(ManifestPath, content);
        var job = Job();
        job.InputFingerprint = "fp";
        var report = new TrainingRunReport
        {
            SchemaVersion = "2",
            JobId = "job-1",
            ResolvedMode = "fine_tune",
            ObservedMode = "fine_tune",
            Seed = 7,
            TrainerExitCode = 0,
            WeightSampling = new TrainingWeightSamplingRecord { Applied = true, SamplerVersion = "v", Seed = 7, Iterations = 1, ManifestSha256 = Hash(content) },
            Artifacts = [new TrainingRunArtifact { Kind = "w", Path = "m.safetensors", Sha256 = Hash("weights") }]
        };
        var record = TrainingRunReportVerifier.Verify(job, report, _output);
        Assert.Equal(TrainingRunVerificationStatus.Failed, record.Status);
        Assert.Contains(record.Problems, x => x.Contains("学習入力のものではありません"));
    }

    [Fact]
    public void SingingJobsWithAnAssessment_AlsoRequireTheWeightedSamplerToHaveRun()
    {
        var job = new TrainingJobRecord
        {
            JobId = "job-1",
            SpeakerId = "spk_a",
            Target = TrainingTarget.Singing,
            DatasetFingerprint = "fp",
            Seed = 7,
            InputFingerprint = "fp",
            ResolvedPlan = Job().ResolvedPlan
        };
        var missing = TrainingRunReportVerifier.Verify(job, Report(sampled: false), _output);
        Assert.Equal(TrainingRunVerificationStatus.Failed, missing.Status);
        Assert.Contains(missing.Problems, x => x.Contains("重み付きサンプリング"));
        Assert.NotEqual(TrainingRunVerificationStatus.Failed, TrainingRunReportVerifier.Verify(job, Report(), _output).Status);
    }
}

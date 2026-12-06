using System.Security.Cryptography;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// {
//   責務: [TrainingRunRecordSchemaTests: 実行記録の版(schema_version 2)と、旧版・旧形式の保存データの読込を確認する]
//   補足: [旧版の記録を新仕様の成功として読み替えないこと、版なしの旧形式の保存データを例外なく読めることを確認する]
// }
public sealed class TrainingRunRecordSchemaTests : IDisposable
{
    private readonly string _output = Path.Combine(Path.GetTempPath(), "YourSinger.Tests", Guid.NewGuid().ToString("N"));

    public TrainingRunRecordSchemaTests()
    {
        Directory.CreateDirectory(_output);
        File.WriteAllText(Path.Combine(_output, "m.safetensors"), "weights");
    }

    public void Dispose()
    {
        if (Directory.Exists(_output)) Directory.Delete(_output, true);
    }

    private static string Hash(string text) => Convert.ToHexStringLower(SHA256.HashData(System.Text.Encoding.UTF8.GetBytes(text)));

    private static TrainingJobRecord Job(string mode = "fine_tune") => new()
    {
        JobId = "job-1",
        SpeakerId = "spk_a",
        Target = TrainingTarget.Talk,
        DatasetFingerprint = "fp",
        Seed = 7,
        ResolvedPlan = new TrainingResolvedPlanRecord
        {
            ManifestHash = "h",
            InventoryRevision = "r",
            Executable = true,
            ResolvedTrainingMode = mode,
            Stages =
            [
                new TrainingResolvedStageRecord
                {
                    StageId = "s", OperationId = "o", Mode = mode,
                    Initialization = mode == "fine_tune"
                        ? new TrainingInitialization
                        {
                            Type = TrainingJobVocabulary.PretrainedCheckpoint,
                            Components = [new TrainingInitializationComponent { Name = "G", Sha256 = "aa", Path = "p" }]
                        }
                        : new TrainingInitialization { Type = TrainingJobVocabulary.RandomInitialization }
                }
            ]
        }
    };

    // 版2の成功想定の記録。観測したモードと初期重みを計画と一致させ、初期重みの実読込も観測済みにする。
    private static TrainingRunReport V2Report(string schema = "2", string? observed = "fine_tune", List<TrainingRunArtifact>? artifacts = null) => new()
    {
        SchemaVersion = schema,
        JobId = "job-1",
        ResolvedMode = "fine_tune",
        ObservedMode = observed,
        Seed = 7,
        TrainerExitCode = 0,
        InitializationObserved = new TrainingInitialization
        {
            Type = TrainingJobVocabulary.PretrainedCheckpoint,
            Components = [new TrainingInitializationComponent { Name = "G", Sha256 = "aa", Path = "p" }]
        },
        InitializationEvidence = TrainingInitializationEvidence.Loaded,
        Artifacts = artifacts ?? [new TrainingRunArtifact { Kind = "model_weights", Path = "m.safetensors", Sha256 = Hash("weights") }]
    };

    [Fact]
    public void LegacyVersion1Report_FailsEvenWhenEverythingElseMatches()
    {
        var record = TrainingRunReportVerifier.Verify(Job(), V2Report(schema: "1", observed: null), _output);
        Assert.Equal(TrainingRunVerificationStatus.Failed, record.Status);
        Assert.Contains(record.Problems, x => x.Contains("旧形式"));
    }

    [Fact]
    public void Version2Report_WithoutObservedMode_Fails()
    {
        var record = TrainingRunReportVerifier.Verify(Job(), V2Report(observed: null), _output);
        Assert.Equal(TrainingRunVerificationStatus.Failed, record.Status);
        Assert.Contains(record.Problems, x => x.Contains("実際の学習モード"));
    }

    [Fact]
    public void ObservedModeThatDiffersFromThePlan_Fails()
    {
        var record = TrainingRunReportVerifier.Verify(Job("fine_tune"), V2Report(observed: "from_scratch"), _output);
        Assert.Equal(TrainingRunVerificationStatus.Failed, record.Status);
        Assert.Contains(record.Problems, x => x.Contains("実際の学習モードが計画と違います"));
    }

    [Fact]
    public void VerificationRecord_CarriesSchemaObservedModeAndArtifactHashes()
    {
        var verified = TrainingRunReportVerifier.Verify(Job(), V2Report(), _output);
        Assert.Equal("2", verified.SchemaVersion);
        Assert.Equal("fine_tune", verified.ObservedMode);
        var artifact = Assert.Single(verified.Artifacts);
        Assert.Equal("m.safetensors", artifact.Path);
        Assert.Equal(Hash("weights"), artifact.Sha256);

        // 失敗でも、worker が報告した成果物のhashは実行記録に残す。
        var tampered = TrainingRunReportVerifier.Verify(Job(), V2Report(artifacts:
        [
            new TrainingRunArtifact { Kind = "model_weights", Path = "m.safetensors", Sha256 = Hash("other") }
        ]), _output);
        Assert.Equal(TrainingRunVerificationStatus.Failed, tampered.Status);
        Assert.Equal(Hash("other"), Assert.Single(tampered.Artifacts).Sha256);
    }

    [Fact]
    public async Task LegacyJobRecords_LoadWithoutTheNewFields()
    {
        // 版なし・観測モードなし・成果物なしの旧形式の保存データを、現在の読込でも例外なく読めることを確認する。
        using var project = new TestProject();
        var directory = Path.Combine(project.Workspace.MetadataPath, "training-jobs");
        Directory.CreateDirectory(directory);
        const string legacy = """
            {"batch_id":"legacy-batch","created_at":"2026-01-01T00:00:00+00:00","input_version":"",
             "jobs":[
               {"job_id":"job-old","speaker_id":"spk","target":"talk","dataset_fingerprint":"fp","state":"succeeded",
                "run_verification":{"status":"unverified","problems":["旧"],"verified_at":"2026-01-01T00:00:00+00:00"}},
               {"job_id":"job-none","speaker_id":"spk","target":"talk","dataset_fingerprint":"fp","state":"failed"}
             ]}
            """;
        await File.WriteAllTextAsync(Path.Combine(directory, "legacy-batch.json"), legacy, TestProject.Token);

        var batch = await project.Jobs.LoadBatchAsync(project.Workspace, "legacy-batch", TestProject.Token);

        Assert.NotNull(batch);
        var old = batch!.Jobs[0];
        Assert.Equal("unverified", old.RunVerification!.Status);
        Assert.Null(old.RunVerification.SchemaVersion);
        Assert.Null(old.RunVerification.ObservedMode);
        Assert.Empty(old.RunVerification.Artifacts);
        Assert.Null(batch.Jobs[1].RunVerification);
        Assert.True(old.IsLegacyWithoutTrainingContract);
    }
}

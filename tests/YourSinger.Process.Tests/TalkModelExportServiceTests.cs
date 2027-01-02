using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Process.Processing.Export;

namespace YourSinger.Process.Tests;

// トークジョブの書き出し要求づくりと書き出しを確認する。実モデルや学習は使わない。
public sealed class TalkModelExportServiceTests : IDisposable
{
    private readonly string _root = Path.Combine(
        Path.GetTempPath(), "your-singer-export-test", Guid.NewGuid().ToString("N"));

    public TalkModelExportServiceTests() => Directory.CreateDirectory(_root);

    public void Dispose()
    {
        if (Directory.Exists(_root))
            Directory.Delete(_root, recursive: true);
    }

    // {
    //   責務: [BuildRequest_resolves_artifacts_under_trainer_output: 実行記録の相対パスを学習出力ディレクトリの下で解決する]
    // }
    [Fact]
    public void BuildRequest_resolves_artifacts_under_trainer_output()
    {
        var workspace = new ProjectWorkspace(_root);
        WriteArtifacts(workspace, "job-1");
        var job = SucceededTalkJob("job-1");

        var request = TalkModelExportService.BuildRequest(workspace, job);

        var trainer = Path.Combine(_root, "training", "style-bert-vits2", "job-1", "trainer");
        Assert.Equal("maru-talk", request.ModelName);
        Assert.Equal("speaker-1", request.SpeakerId);
        Assert.Equal(Path.Combine(trainer, "assets", "config.json"), request.ConfigJsonPath);
        Assert.Equal(Path.Combine(trainer, "assets", "style_vectors.npy"), request.StyleVectorsPath);
        Assert.Equal(
            Path.Combine(trainer, "assets", "maru-talk_e10_s100.safetensors"),
            request.ModelWeightsPath);
    }

    // {
    //   責務: [Export_writes_model_files_and_validates: 書き出すと exports 配下に config・style_vectors・重みが揃う]
    // }
    [Fact]
    public async Task Export_writes_model_files_and_validates()
    {
        var workspace = new ProjectWorkspace(_root);
        WriteArtifacts(workspace, "job-2");
        var job = SucceededTalkJob("job-2");

        var result = await new TalkModelExportService().ExportAsync(
            workspace, job, TestContext.Current.CancellationToken);

        Assert.Equal(
            Path.Combine(_root, "exports", "speaker-1", "talk", "maru-talk"),
            result.OutputDirectory);
        Assert.True(File.Exists(Path.Combine(result.OutputDirectory, "config.json")));
        Assert.True(File.Exists(Path.Combine(result.OutputDirectory, "style_vectors.npy")));
        Assert.True(File.Exists(Path.Combine(result.OutputDirectory, "maru-talk_e10_s100.safetensors")));
        Assert.Equal(3, result.GeneratedFiles.Count);
    }

    // {
    //   責務: [Unfinished_job_is_rejected: 学習が完了していないジョブは書き出さない]
    // }
    [Fact]
    public void Unfinished_job_is_rejected()
    {
        var workspace = new ProjectWorkspace(_root);
        WriteArtifacts(workspace, "job-3");
        var job = SucceededTalkJob("job-3");
        job.State = TrainingJobState.Running;

        var error = Assert.Throws<InvalidOperationException>(
            () => TalkModelExportService.BuildRequest(workspace, job));
        Assert.Contains("実行中", error.Message);
    }

    // {
    //   責務: [Singing_job_is_rejected: 歌唱ジョブはトークの書き出しでは扱わない]
    // }
    [Fact]
    public void Singing_job_is_rejected()
    {
        var workspace = new ProjectWorkspace(_root);
        var job = SucceededTalkJob("job-4");
        var singing = new TrainingJobRecord
        {
            JobId = job.JobId,
            SpeakerId = job.SpeakerId,
            Target = TrainingTarget.Singing,
            DatasetFingerprint = job.DatasetFingerprint,
            State = TrainingJobState.Succeeded,
            RunVerification = job.RunVerification
        };

        var error = Assert.Throws<InvalidOperationException>(
            () => TalkModelExportService.BuildRequest(workspace, singing));
        Assert.Contains("トーク", error.Message);
    }

    // {
    //   責務: [Missing_artifact_is_rejected_with_reason: 実行記録に成果物が無い時は、記録にある種類を理由に出す]
    // }
    [Fact]
    public void Missing_artifact_is_rejected_with_reason()
    {
        var workspace = new ProjectWorkspace(_root);
        var job = SucceededTalkJob("job-5");
        job.RunVerification = new TrainingRunVerificationRecord
        {
            Status = TrainingRunVerificationStatus.Verified,
            Artifacts =
            [
                new TrainingRunArtifact { Kind = "config", Path = "assets/config.json", Sha256 = "aa" }
            ]
        };

        var error = Assert.Throws<InvalidOperationException>(
            () => TalkModelExportService.BuildRequest(workspace, job));
        Assert.Contains("style_vectors", error.Message);
        Assert.Contains("config", error.Message);
    }

    // {
    //   責務: [Artifact_outside_output_directory_is_rejected: 学習出力ディレクトリの外を指す成果物は使わない]
    // }
    [Fact]
    public void Artifact_outside_output_directory_is_rejected()
    {
        var workspace = new ProjectWorkspace(_root);
        var job = SucceededTalkJob("job-6");
        job.RunVerification = new TrainingRunVerificationRecord
        {
            Status = TrainingRunVerificationStatus.Verified,
            Artifacts =
            [
                new TrainingRunArtifact { Kind = "config", Path = "../escape/config.json", Sha256 = "aa" }
            ]
        };

        var error = Assert.Throws<InvalidOperationException>(
            () => TalkModelExportService.BuildRequest(workspace, job));
        Assert.Contains("相対パスではありません", error.Message);
    }

    private static TrainingJobRecord SucceededTalkJob(string jobId) => new()
    {
        JobId = jobId,
        SpeakerId = "speaker-1",
        Target = TrainingTarget.Talk,
        DatasetFingerprint = "fingerprint",
        State = TrainingJobState.Succeeded,
        RunVerification = new TrainingRunVerificationRecord
        {
            Status = TrainingRunVerificationStatus.Verified,
            Artifacts =
            [
                new TrainingRunArtifact { Kind = "config", Path = "assets/config.json", Sha256 = "aa" },
                new TrainingRunArtifact { Kind = "style_vectors", Path = "assets/style_vectors.npy", Sha256 = "bb" },
                new TrainingRunArtifact
                {
                    Kind = "model_weights",
                    Path = "assets/maru-talk_e10_s100.safetensors",
                    Sha256 = "cc"
                }
            ]
        }
    };

    private static void WriteArtifacts(ProjectWorkspace workspace, string jobId)
    {
        var assets = Path.Combine(workspace.RootPath, "training", "style-bert-vits2", jobId, "trainer", "assets");
        Directory.CreateDirectory(assets);
        File.WriteAllText(
            Path.Combine(assets, "config.json"),
            """
            {
              "version": "2.7.0",
              "model_name": "maru-talk",
              "data": {
                "n_speakers": 1,
                "num_styles": 1,
                "spk2id": { "speaker-1": 0 },
                "style2id": { "Neutral": 0 }
              }
            }
            """);
        File.WriteAllBytes(Path.Combine(assets, "style_vectors.npy"), [1, 2, 3]);
        File.WriteAllBytes(Path.Combine(assets, "maru-talk_e10_s100.safetensors"), [4, 5, 6]);
    }
}

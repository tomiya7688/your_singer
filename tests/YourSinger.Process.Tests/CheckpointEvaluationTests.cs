using YourSinger.Data.Models;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// 実Pythonワーカー（your_singer_ml/main.py の compare_checkpoints）を使い、
// 3候補・1破損・全測定不能・同点・異なるターゲット・版変更・ユーザー選択分離・checkpoint非破壊を検証する。
public sealed class CheckpointEvaluationTests
{
    private static CancellationToken Token => TestProject.Token;

    private static CheckpointEvaluationService CreateService()
    {
        var python = Environment.GetEnvironmentVariable("YOURSINGER_TEST_PYTHON") ?? "python";
        var workerRoot = Path.GetFullPath(Path.Combine(
            AppContext.BaseDirectory, "..", "..", "..", "..", "..",
            "src", "process", "YourSinger.Process", "processing", "ml", "worker"));
        var entryCode = $"import sys; sys.path.insert(0, {System.Text.Json.JsonSerializer.Serialize(workerRoot)}); from your_singer_ml.main import main; main()";
        return new CheckpointEvaluationService(new MlWorkerClient(python, ["-c", entryCode]));
    }

    private static CheckpointComparisonKey DefaultKey(
        string target = "sbv2-cvja-cpu-subset",
        string metricVersion = "checkpoint-compare-v1") => new()
        {
            EvalSetId = "cvja-test-heldout-v1",
            MetricSetVersion = metricVersion,
            Target = target
        };

    private static CheckpointCandidateInput Candidate(
        string name,
        double? dtwDistance,
        string? loadError = null,
        string target = "sbv2-cvja-cpu-subset",
        string metricVersion = "checkpoint-compare-v1",
        string? checkpointPath = null,
        string sha256 = "deadbeef") => new()
        {
            Name = name,
            Key = DefaultKey(target, metricVersion),
            LoadError = loadError,
            Checkpoint = new CheckpointMetadataRef { Path = checkpointPath ?? $"{name}.safetensors", Sha256 = sha256 },
            Utterances =
            [
                new CheckpointUtteranceInput
                {
                    Index = 0,
                    Text = "テスト文です。",
                    Measures = new CheckpointUtteranceMeasures
                    {
                        Decodable = true,
                        NonfiniteSamples = 0,
                        DurationSeconds = 1.5,
                        RmsDbfs = -20.0,
                        ClipRate = 0.0,
                        MelDtwDistance = dtwDistance,
                        DurationRatio = 1.0
                    }
                }
            ]
        };

    [Fact]
    public async Task ThreeCandidatesSelectsLowestScoreAndPreservesCheckpoints()
    {
        using var project = new TestProject();
        var ckptA = Path.Combine(project.Workspace.RootPath, "a.safetensors");
        var ckptB = Path.Combine(project.Workspace.RootPath, "b.safetensors");
        var ckptC = Path.Combine(project.Workspace.RootPath, "c.safetensors");
        await File.WriteAllBytesAsync(ckptA, [1, 2, 3], Token);
        await File.WriteAllBytesAsync(ckptB, [4, 5, 6], Token);
        await File.WriteAllBytesAsync(ckptC, [7, 8, 9], Token);

        var record = await CreateService().EvaluateAsync(
            project.Workspace, "job-105-three", DefaultKey(),
            [
                Candidate("ckpt-a", 1.20, checkpointPath: ckptA, sha256: "sha-a"),
                Candidate("ckpt-b", 0.85, checkpointPath: ckptB, sha256: "sha-b"),
                Candidate("ckpt-c", 1.05, checkpointPath: ckptC, sha256: "sha-c")
            ], Token);

        Assert.Equal("selected", record.Decision);
        Assert.Equal("ckpt-b", record.Selected);
        Assert.Equal(["ckpt-b", "ckpt-c", "ckpt-a"], record.Ranking);
        // 選定前のcheckpointは削除・上書きされない。
        Assert.True(File.Exists(ckptA) && File.Exists(ckptB) && File.Exists(ckptC));
        Assert.Equal("テスト文です。", record.Candidates[0].UtteranceTexts[0]);
    }

    [Fact]
    public async Task OneBrokenCandidateIsExcludedAndBestEligibleSelected()
    {
        using var project = new TestProject();
        var record = await CreateService().EvaluateAsync(
            project.Workspace, "job-105-broken", DefaultKey(),
            [
                Candidate("ckpt-broken", null, loadError: "corrupt header"),
                Candidate("ckpt-good", 0.90)
            ], Token);

        Assert.Equal("selected_single", record.Decision);
        Assert.Equal("ckpt-good", record.Selected);
        Assert.Equal("broken", record.Candidates.Single(x => x.Name == "ckpt-broken").Status);
    }

    [Fact]
    public async Task AllUnmeasuredHoldsSelectionPending()
    {
        using var project = new TestProject();
        var record = await CreateService().EvaluateAsync(
            project.Workspace, "job-105-unmeasured", DefaultKey(),
            [
                Candidate("ckpt-1", null),
                Candidate("ckpt-2", null)
            ], Token);

        Assert.Equal("held_not_run", record.Decision);
        Assert.Null(record.Selected);
        Assert.All(record.Candidates, x => Assert.Equal("not_run", x.Status));
        Assert.Equal("pending", CheckpointEvaluationService.ToVerificationSelection(record).State);
    }

    [Fact]
    public async Task TieWithinToleranceHoldsSelectionAndAllowsUserSelection()
    {
        using var project = new TestProject();
        var service = CreateService();
        var record = await service.EvaluateAsync(
            project.Workspace, "job-105-tie", DefaultKey(),
            [
                Candidate("ckpt-1", 0.800),
                Candidate("ckpt-2", 0.805)
            ], Token);

        Assert.Equal("held_tie", record.Decision);
        Assert.Null(record.Selected);

        var selected = service.SelectByUser(project.Workspace, "job-105-tie", "ckpt-2", "試聴で自然");
        Assert.Null(selected.Selected);
        Assert.Equal("ckpt-2", selected.UserSelection?.Name);
        Assert.Equal("試聴で自然", selected.UserSelection?.Reason);
    }

    [Fact]
    public async Task DifferentTargetOrMetricVersionMarksIncomparable()
    {
        using var project = new TestProject();
        var record = await CreateService().EvaluateAsync(
            project.Workspace, "job-105-mismatch", DefaultKey(),
            [
                Candidate("ckpt-ok", 0.70),
                Candidate("ckpt-other-target", 0.50, target: "other-speaker"),
                Candidate("ckpt-old-metric", 0.40, metricVersion: "checkpoint-compare-v0")
            ], Token);

        Assert.Equal("ckpt-ok", record.Selected);
        Assert.Equal("incomparable", record.Candidates.Single(x => x.Name == "ckpt-other-target").Status);
        Assert.Equal("incomparable", record.Candidates.Single(x => x.Name == "ckpt-old-metric").Status);
    }
}

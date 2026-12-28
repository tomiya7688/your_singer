using YourSinger.Data.Models;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Singing;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// ワーカーはテスト用スクリプトで代替し、要求契約・WAV検査・内部/外部状態の独立性を確認する。
public sealed class SingingInferenceVerifierTests
{
    private static CancellationToken Token => TestProject.Token;

    private const string FakeWorker = """
        import json, math, os, struct, sys, wave
        sys.stdin.reconfigure(encoding="utf-8")
        mode = sys.argv[1]
        request = json.loads(sys.stdin.readline())
        payload = request["payload"]
        def respond(result):
            print(json.dumps(dict(request_id=request["request_id"], status="ok", result=result, error=None)))
            sys.exit(0)
        if mode == "runtime_missing":
            respond(dict(status="runtime_unavailable", reason="no runtime"))
        if mode == "failed":
            respond(dict(status="inference_failed", reason="load error"))
        if mode == "swap":
            open(os.path.join(payload["export_dir"], "acoustic.onnx"), "ab").write(b"changed")
        output = payload["output_dir"]
        os.makedirs(output, exist_ok=True)
        phrases = []
        for index, item in enumerate(payload["phrases"]):
            path = os.path.join(output, item["id"] + ".wav")
            if mode == "broken":
                open(path, "wb").write(b"RIFFdummy")
            elif mode != "missing":
                level = 0 if mode == "silent" else 8000
                pitch = 220 if mode == "same" else 220 + 40 * index
                count = 44100 * 2
                frames = b"".join(struct.pack("<h", int(level * math.sin(2 * math.pi * pitch * n / 44100))) for n in range(count))
                with wave.open(path, "wb") as stream:
                    stream.setnchannels(1); stream.setsampwidth(2); stream.setframerate(44100)
                    stream.writeframes(frames)
            err = "f0_tracking_failed" if mode == "f0_fail" else None
            phrases.append(dict(id=item["id"], error=err))
        respond(dict(status="completed", device="cpu", target_revision="rev-ds", phrases=phrases))
        """;

    private static SingingInferenceVerifier Verifier(TestProject project, string mode)
    {
        var script = Path.Combine(project.Workspace.RootPath, "fake_singing_worker.py");
        File.WriteAllText(script, FakeWorker);
        var python = Environment.GetEnvironmentVariable("YOURSINGER_TEST_PYTHON") ?? "python";
        return new SingingInferenceVerifier(new MlWorkerClient(python, [script, mode]));
    }

    private static TrainingJobRecord Job() => new()
    {
        JobId = "job-singing",
        SpeakerId = "spk_a",
        Target = TrainingTarget.Singing,
        DatasetFingerprint = "fp-singing"
    };

    private static string SeedExport(TestProject project, bool includeDuration = true)
    {
        var root = Path.Combine(project.Workspace.RootPath, "exports", "spk_a", "singing", "singer_a");
        Directory.CreateDirectory(Path.Combine(root, "dsdur"));
        Directory.CreateDirectory(Path.Combine(root, "dsvocoder"));
        File.WriteAllBytes(Path.Combine(root, "acoustic.onnx"), [1, 2, 3, 4]);
        if (includeDuration)
            File.WriteAllBytes(Path.Combine(root, "dsdur", "dur.onnx"), [1, 2, 3, 4]);
        File.WriteAllBytes(Path.Combine(root, "dsdur", "linguistic.onnx"), [1, 2, 3, 4]);
        File.WriteAllText(Path.Combine(root, "dsdur", "dsdict.yaml"), "phonemes: {}\n");
        File.WriteAllText(Path.Combine(root, "dsdur", "phonemes.txt"), "a\n");
        File.WriteAllText(Path.Combine(root, "dsdur", "dsconfig.yaml"), "phonemes: phonemes.txt\nlinguistic: linguistic.onnx\ndur: dur.onnx\n");
        File.WriteAllText(Path.Combine(root, "dsvocoder", "vocoder.yaml"), "model: nsf_hifigan\n");
        File.WriteAllBytes(Path.Combine(root, "dsvocoder", "vocoder.onnx"), [1, 2, 3, 4]);
        File.WriteAllText(Path.Combine(root, "phonemes.txt"), "a\n");
        File.WriteAllText(Path.Combine(root, "character.txt"), "name=singer_a\n");
        File.WriteAllText(Path.Combine(root, "character.yaml"), "name: singer_a\nsinger_type: diffsinger\ntext_file_encoding: utf-8\n");
        File.WriteAllText(Path.Combine(root, "dsconfig.yaml"), "phonemes: phonemes.txt\nacoustic: acoustic.onnx\nvocoder: dsvocoder\n");
        return root;
    }

    [Fact]
    public async Task PassedInferenceKeepsExternalCompatibilityIndependentNotRun()
    {
        using var project = new TestProject();
        var exportDir = SeedExport(project);
        var record = await Verifier(project, "ok").VerifyAsync(project.Workspace, Job(), exportDir, project.Workspace.RootPath, cancellationToken: Token);

        Assert.Equal("passed", record.Stages["checkpoint"].State);
        Assert.Equal("passed", record.Stages["export"].State);
        Assert.Equal("passed", record.Stages["inference"].State);
        Assert.Equal("not_run", record.Stages["external_compatibility"].State);
        Assert.Equal("OpenUtau 0.1.565", record.CompatibilityTarget);

        var load = TrainingVerificationStore.Load(project.Workspace, "job-singing");
        var lines = TrainingVerificationPresenter.Describe(TrainingJobState.Succeeded, load, TrainingVerificationStore.Samples(load));
        Assert.Contains(lines, x => x.Contains("外部互換: 未実施", StringComparison.Ordinal));
    }

    [Fact]
    public async Task MissingDurationMarksCheckpointFailedAndSkipsInference()
    {
        using var project = new TestProject();
        var exportDir = SeedExport(project, includeDuration: false);
        var record = await Verifier(project, "ok").VerifyAsync(project.Workspace, Job(), exportDir, project.Workspace.RootPath, cancellationToken: Token);

        Assert.Equal("failed", record.Stages["checkpoint"].State);
        Assert.Contains("duration_missing", record.Stages["checkpoint"].Reasons);
        Assert.Equal("not_run", record.Stages["inference"].State);
    }

    [Fact]
    public async Task RuntimeUnavailableMarksInferenceUnavailable()
    {
        using var project = new TestProject();
        var exportDir = SeedExport(project);
        var record = await Verifier(project, "runtime_missing").VerifyAsync(project.Workspace, Job(), exportDir, project.Workspace.RootPath, cancellationToken: Token);

        Assert.Equal("unavailable", record.Stages["inference"].State);
        var load = TrainingVerificationStore.Load(project.Workspace, "job-singing");
        Assert.NotEqual("利用可能", TrainingVerificationPresenter.Overall(TrainingJobState.Succeeded, load));
    }

    [Fact]
    public async Task SilentOrF0FailedOrBrokenAudioMarksInferenceFailed()
    {
        foreach (var mode in new[] { "silent", "f0_fail", "broken", "same" })
        {
            using var project = new TestProject();
            var exportDir = SeedExport(project);
            var record = await Verifier(project, mode).VerifyAsync(project.Workspace, Job(), exportDir, project.Workspace.RootPath, cancellationToken: Token);
            Assert.Equal("failed", record.Stages["inference"].State);
        }
    }

    [Fact]
    public void ValidatePhraseRejectsOutOfRangeMidiNote()
    {
        var bad = new SingingTestPhrase("bad", "あ", [new SingingTestNote("あ", 200, 0.5)], 0.3);
        Assert.Equal("note_out_of_range", SingingVerificationPlan.ValidatePhrase(bad));
    }

    [Fact]
    public async Task SeenLyricsAreExcludedAndAllSeenSkipsInference()
    {
        using var project = new TestProject();
        var exportDir = SeedExport(project);
        var record = await Verifier(project, "ok").VerifyAsync(
            project.Workspace, Job(), exportDir, project.Workspace.RootPath,
            trainingLyrics: ["らららら", "あいうえ"], cancellationToken: Token);

        Assert.Equal("not_run", record.Stages["inference"].State);
        Assert.Contains("no_unseen_phrases", record.Stages["inference"].Reasons);
        Assert.All(record.TestInputs, x => Assert.False(x.Used));
    }
}

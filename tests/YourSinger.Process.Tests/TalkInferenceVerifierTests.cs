using System.Buffers.Binary;
using System.Text;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Talk;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// ワーカーは差し替えの偽物で、要求と応答の契約と、保存されたWAVの検査だけを確認する。
// 実モデルの読み上げと音声の品質は、このテストでは検証しない。
public sealed class TalkInferenceVerifierTests
{
    private const string ModelName = "speaker-model";
    private static CancellationToken Token => TestProject.Token;

    // 偽ワーカー。mode に応じてWAVを書き、固定版runtimeの応答を模す。
    private const string FakeWorker = """
        import json, math, os, struct, sys, wave
        sys.stdin.reconfigure(encoding="utf-8")
        mode = sys.argv[1]
        request = json.loads(sys.stdin.readline())
        payload = request["payload"]
        def respond(result):
            print(json.dumps(dict(request_id=request["request_id"], status="ok", result=result, error=None)))
            sys.exit(0)
        if mode == "crash":
            sys.exit(3)
        if mode == "runtime_missing":
            respond(dict(status="runtime_unavailable", reason="no runtime"))
        if mode == "failed":
            respond(dict(status="inference_failed", reason="load error"))
        if mode == "swap":
            open(payload["weights_path"], "ab").write(b"changed")
        output = payload["output_dir"]
        os.makedirs(output)
        sentences = []
        for index, item in enumerate(payload["sentences"]):
            path = os.path.join(output, item["id"] + ".wav")
            if mode == "broken":
                open(path, "wb").write(b"RIFFdummy")
            elif mode == "empty":
                open(path, "wb").close()
            elif mode != "missing":
                level = 0 if mode == "silent" else 8000
                pitch = 220 if mode == "same" else 220 + 20 * index
                count = 22050 * (1 if mode == "same" else 4)
                frames = b"".join(struct.pack("<h", int(level * math.sin(2 * math.pi * pitch * n / 22050))) for n in range(count))
                with wave.open(path, "wb") as stream:
                    stream.setnchannels(1); stream.setsampwidth(2); stream.setframerate(22050)
                    stream.writeframes(frames)
            sentences.append(dict(id=item["id"], file=item["id"] + ".wav", error=None))
        respond(dict(status="completed", device="cpu", target_revision="rev", sentences=sentences))
        """;

    private static TalkInferenceVerifier Verifier(TestProject project, string mode)
    {
        var script = Path.Combine(project.Workspace.RootPath, "fake_worker.py");
        File.WriteAllText(script, FakeWorker);
        var python = Environment.GetEnvironmentVariable("YOURSINGER_TEST_PYTHON") ?? "python";
        return new TalkInferenceVerifier(new MlWorkerClient(python, [script, mode]));
    }

    private static TrainingJobRecord Job() => new()
    {
        JobId = "job-talk",
        SpeakerId = "spk_a",
        Target = TrainingTarget.Talk,
        DatasetFingerprint = "fingerprint"
    };

    // 検査対象の形だけを持つ最小の出力物を置く。重みは整合したsafetensorsの形で、学習結果ではない。
    private static string SeedModel(TestProject project, byte[]? weights = null, params string[] transcripts)
    {
        var dataset = Path.Combine(project.Workspace.RootPath, "training", "style-bert-vits2", "job-talk");
        var model = Path.Combine(dataset, "trainer", "model_assets", ModelName);
        Directory.CreateDirectory(model);
        File.WriteAllText(Path.Combine(model, "config.json"),
            """{"model_name":"speaker-model","version":"2.7.0","data":{"n_speakers":1,"num_styles":1,"spk2id":{"a":0},"style2id":{"Neutral":0}}}""");
        File.WriteAllBytes(Path.Combine(model, "style_vectors.npy"), [1, 2, 3]);
        File.WriteAllBytes(Path.Combine(model, "speaker-model_e1_s2.safetensors"), weights ?? Safetensors());
        File.WriteAllLines(Path.Combine(dataset, "esd.list"),
            (transcripts.Length == 0 ? ["学習に使った文です。"] : transcripts).Select(x => $"a.wav|a|JP|{x}"), new UTF8Encoding(false));
        return model;
    }

    private static byte[] Safetensors(string json = """{"w":{"dtype":"F32","shape":[1],"data_offsets":[0,4]}}""")
    {
        var header = Encoding.UTF8.GetBytes(json);
        var bytes = new byte[8 + header.Length + 4];
        BinaryPrimitives.WriteUInt64LittleEndian(bytes, (ulong)header.Length);
        header.CopyTo(bytes, 8);
        return bytes;
    }

    private static async Task<TrainingVerificationRecord> Run(TestProject project, string mode) =>
        await Verifier(project, mode).VerifyAsync(project.Workspace, Job(), ModelName, "trainer", Token);

    [Fact]
    public async Task ReadableSamplesPassInferenceAndCanBePlayedBack()
    {
        using var project = new TestProject();
        SeedModel(project);

        var record = await Run(project, "ok");

        Assert.Equal("passed", record.Stages["checkpoint"].State);
        Assert.Equal("passed", record.Stages["export"].State);
        Assert.Equal("passed", record.Stages["inference"].State);
        Assert.Equal("not_run", record.Stages["external_compatibility"].State);
        Assert.Equal("not_run", record.Stages["quality"].State);
        Assert.Equal("pending", record.CheckpointSelection!.State);
        Assert.Equal(64, record.CandidateCheckpointSha256!.Length);
        var load = TrainingVerificationStore.Load(project.Workspace, "job-talk");
        Assert.Equal(VerificationLoadStatus.Loaded, load.Status);
        var samples = TrainingVerificationStore.Samples(load);
        Assert.Equal(TalkVerificationPlan.Sentences.Count, samples.Count);
        Assert.All(samples, x => Assert.Equal(SampleStatus.Playable, x.Status));
        Assert.Equal("利用可能", TrainingVerificationPresenter.Overall(TrainingJobState.Succeeded, load));
    }

    [Theory]
    [InlineData("broken", "decode_failed")]
    [InlineData("empty", "decode_failed")]
    [InlineData("silent", "silent_output")]
    [InlineData("missing", "missing_audio")]
    [InlineData("same", "duplicate_audio")]
    public async Task UnusableAudioNeverPasses(string mode, string reason)
    {
        using var project = new TestProject();
        SeedModel(project);

        var record = await Run(project, mode);

        Assert.Equal("failed", record.Stages["inference"].State);
        Assert.Contains(record.Stages["inference"].Reasons, x => x.EndsWith(":" + reason, StringComparison.Ordinal));
        Assert.False(record.CheckpointSelection!.Candidates.Single().Eligible);
    }

    [Theory]
    [InlineData("runtime_missing", "unavailable", "runtime_unavailable")]
    [InlineData("crash", "unavailable", "worker_error")]
    [InlineData("failed", "failed", "inference_failed")]
    public async Task WorkerThatCannotSynthesizeIsNotPassed(string mode, string state, string reason)
    {
        using var project = new TestProject();
        SeedModel(project);

        var record = await Run(project, mode);

        Assert.Equal(state, record.Stages["inference"].State);
        Assert.Equal(reason, record.Stages["inference"].Reasons[0]);
        Assert.Empty(record.Artifacts);
    }

    [Fact]
    public async Task WeightsChangedDuringInferenceNeverPass()
    {
        using var project = new TestProject();
        SeedModel(project);

        var record = await Run(project, "swap");

        Assert.Equal("failed", record.Stages["inference"].State);
        Assert.Equal("weights_changed", record.Stages["inference"].Reasons.Single());
        Assert.False(record.CheckpointSelection!.Candidates.Single().Eligible);
    }

    [Fact]
    public async Task EmptyCheckpointFailsBeforeAnyInference()
    {
        using var project = new TestProject();
        SeedModel(project, weights: []);

        var record = await Run(project, "ok");

        Assert.Equal("failed", record.Stages["checkpoint"].State);
        Assert.Equal("not_run", record.Stages["inference"].State);
        Assert.Empty(record.Artifacts);
    }

    [Theory]
    [InlineData("""{"w":{"dtype":"F32","shape":[2],"data_offsets":[0,4]}}""")]
    [InlineData("""{"w":{"dtype":"X9","shape":[1],"data_offsets":[0,4]}}""")]
    [InlineData("""{"w":{"dtype":"F32","shape":[4611686018427387904,4],"data_offsets":[0,4]}}""")]
    public void WeightsWhoseTensorSizesDoNotMatchAreInvalid(string header)
    {
        using var project = new TestProject();
        var model = SeedModel(project, weights: Safetensors(header));

        Assert.False(TalkSampleInspector.IsSafetensors(Path.Combine(model, "speaker-model_e1_s2.safetensors")));
    }

    [Fact]
    public async Task RecordsWithNullReasonsAreReportedAsInvalid()
    {
        using var project = new TestProject();
        SeedModel(project);
        await Run(project, "ok");
        var directory = TrainingVerificationStore.DirectoryOf(project.Workspace, "job-talk")!;
        var file = Path.Combine(directory, "verification.json");
        var text = await File.ReadAllTextAsync(file, Token);
        await File.WriteAllTextAsync(file, text.Replace("\"runner_unavailable\"", "null"), Token);

        Assert.Equal(VerificationLoadStatus.Invalid, TrainingVerificationStore.Load(project.Workspace, "job-talk").Status);
    }

    [Fact]
    public async Task SentencesUsedInTrainingAreNotUsedForVerification()
    {
        using var project = new TestProject();
        var used = TalkVerificationPlan.Sentences.Single(x => x.Id == "long").Text;
        SeedModel(project, transcripts: used);

        var record = await Run(project, "ok");

        var input = record.TestInputs.Single(x => x.Id == "long");
        Assert.False(input.Used);
        Assert.Equal("used_in_training", input.Reason);
        Assert.DoesNotContain(record.Artifacts, x => x.Path.EndsWith("/long.wav", StringComparison.Ordinal));
    }

    [Fact]
    public async Task CancellationIsRecordedAsNotRun()
    {
        using var project = new TestProject();
        SeedModel(project);
        using var cancelled = new CancellationTokenSource();
        cancelled.Cancel();

        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => Verifier(project, "ok")
            .VerifyAsync(project.Workspace, Job(), ModelName, "trainer", cancelled.Token));

        var load = TrainingVerificationStore.Load(project.Workspace, "job-talk");
        Assert.Equal("not_run", load.Record!.Stages["inference"].State);
        Assert.Equal("cancelled", load.Record.Stages["inference"].Reasons[0]);
        Assert.All(load.Record.TestInputs, x => Assert.False(x.Used));
        Assert.All(load.Record.TestInputs, x => Assert.Equal("cancelled", x.Reason));
    }
}

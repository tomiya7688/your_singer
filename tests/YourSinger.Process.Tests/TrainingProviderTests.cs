using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// 第三者学習Worker Providerの宣言検証・登録・有効化・実行の検証を確認する。実際の学習アルゴリズムは対象外(偽worker)。
public sealed class TrainingProviderTests : IDisposable
{
    private readonly string _root = Path.Combine(Path.GetTempPath(), "YourSinger.Tests", Guid.NewGuid().ToString("N"));
    private static readonly string Python = Environment.GetEnvironmentVariable("YOURSINGER_TEST_PYTHON") ?? "python";

    public void Dispose()
    {
        if (Directory.Exists(_root)) Directory.Delete(_root, true);
    }

    private static string Sha(string text) => Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(text)));

    private static string Manifest(string id = "acme.provider", string version = "1.0.0", string permissions = """["write_job_artifacts"]""",
        string protocol = "1", string entry = "worker.py", string extra = "", string resources = "",
        string operations = """[{"operation_id":"acme.train","version":"1.0.0"}]""") => $$"""
        {"schema_version":"1","provider_id":"{{id}}","version":"{{version}}","protocol_version":"{{protocol}}",
         "display_name_ja":"テストProvider","runtime":{"kind":"external_process","entry":"{{entry}}"},
         "operations":{{operations}},"permissions_requested":{{permissions}},
         "license_file":"LICENSE.txt"{{resources}}{{extra}}}
        """;

    // 偽worker: 標準入力の要求を読み、mode に応じた応答を返す。
    private const string WorkerCode = """
        import json, sys, hashlib, os, time
        request = json.loads(sys.stdin.readline())
        payload = request['payload']; mode = payload['input'].get('mode', 'ok')
        out = payload['job_output_dir']
        def write(name, text):
            path = os.path.join(out, name); open(path, 'w', encoding='utf-8').write(text)
            return dict(path=name, sha256=hashlib.sha256(text.encode('utf-8')).hexdigest())
        def reply(result): print(json.dumps(dict(request_id=request['request_id'], status='ok', result=result)))
        base = dict(protocol_version='1', operation_id=payload['operation_id'], job_id=payload['job_id'], plan_hash=payload['plan_hash'])
        if mode == 'hang': time.sleep(60)
        elif mode == 'wrongjob': reply(dict(base, job_id='other-job', artifacts=[]))
        elif mode == 'malformed': print('not json')
        elif mode == 'protocol': reply(dict(base, protocol_version='2', artifacts=[]))
        elif mode == 'badhash':
            artifact = write('a.txt', 'x'); artifact['sha256'] = '0' * 64; reply(dict(base, artifacts=[artifact]))
        elif mode == 'unexpected': a = write('a.txt', 'x'); write('extra.txt', 'y'); reply(dict(base, artifacts=[a]))
        elif mode == 'escape': reply(dict(base, artifacts=[dict(path='../outside.txt', sha256='0' * 64)]))
        elif mode == 'crash': sys.exit(3)
        elif mode == 'empty': reply(dict(base, artifacts=[]))
        else: reply(dict(base, artifacts=[write('a.txt', 'x')]))
        """;

    private string MakeProvider(string name, string? manifest = null, bool license = true, string? resourcesJson = null,
        string? resourceFileText = "weights")
    {
        var dir = Path.Combine(_root, name);
        Directory.CreateDirectory(dir);
        File.WriteAllText(Path.Combine(dir, "worker.py"), WorkerCode);
        if (license) File.WriteAllText(Path.Combine(dir, "LICENSE.txt"), "MIT");
        if (resourceFileText is not null) File.WriteAllText(Path.Combine(dir, "model.bin"), resourceFileText);
        if (resourcesJson is not null) File.WriteAllText(Path.Combine(dir, "resources.json"), resourcesJson);
        File.WriteAllText(Path.Combine(dir, "provider.json"), manifest ?? Manifest());
        return dir;
    }

    private static PluginWorkerAdapter Adapter(TrainingProviderRegistry registry, double seconds = 20) =>
        new(registry, TimeSpan.FromSeconds(seconds), path => new MlWorkerClient(Python, ["-u", path]));

    private static TrainingStrategyReference Ref(TrainingProviderEntry entry) => new()
    {
        StrategyId = "acme.strategy",
        Version = "1.0.0",
        Hash = "h",
        ProviderId = entry.Provider.ProviderId,
        ProviderVersion = entry.Provider.Version,
        ProviderHash = entry.Hash
    };

    // {
    //   責務: [Ctx: テスト用の既定の要求文脈(job_id・plan_hash・入力基準ディレクトリ)を作る]
    //   引数: [inputs: 照合する入力artifact(省略可)]
    //   戻り値: [context: 要求文脈]
    // }
    private PluginRequestContext Ctx(params PluginArtifact[] inputs) => new("job-1", "plan-1", _root, inputs);

    private (TrainingProviderRegistry Registry, TrainingProviderEntry Entry) Enabled(string name = "p")
    {
        var registry = new TrainingProviderRegistry();
        var result = registry.Register(MakeProvider(name));
        Assert.True(result.Accepted, result.Failure);
        registry.Enable("acme.provider", "1.0.0", result.Entry!.Origin);
        return (registry, result.Entry);
    }

    [Theory]
    [InlineData("protocol")]
    [InlineData("permission")]
    [InlineData("entry_parent")]
    [InlineData("entry_absolute")]
    [InlineData("unknown_field")]
    [InlineData("builtin_id")]
    [InlineData("unknown_verb")]
    [InlineData("unknown_api_version")]
    public void InvalidManifests_AreRejectedIndividually(string kind)
    {
        var manifest = kind switch
        {
            "protocol" => Manifest(protocol: "2"),
            "permission" => Manifest(permissions: """["read_everything"]"""),
            "entry_parent" => Manifest(entry: "../outside.exe"),
            "entry_absolute" => Manifest(entry: "C:/Windows/x.exe"),
            "unknown_field" => Manifest(extra: ",\"unknown\":1"),
            // 未対応の段階を黙って無視せず、宣言ごと拒否する。
            "unknown_verb" => Manifest(operations: """[{"operation_id":"acme.train","version":"1.0.0","verbs":["train_forever"]}]"""),
            // operation単位の未知の項目(API版の取り違えを含む)も拒否する。
            "unknown_api_version" => Manifest(operations: """[{"operation_id":"acme.train","version":"1.0.0","api_version":"9"}]"""),
            _ => Manifest(id: "builtin.evil")
        };
        var registry = new TrainingProviderRegistry();
        Assert.False(registry.Register(MakeProvider("bad", manifest)).Accepted);
        Assert.True(registry.Register(MakeProvider("good")).Accepted);
        Assert.Single(registry.Failures);
        Assert.Single(registry.Entries);
    }

    [Fact]
    public void MissingLicense_MissingResource_AndChecksumMismatch_AreRejected()
    {
        var registry = new TrainingProviderRegistry();
        Assert.False(registry.Register(MakeProvider("nolicense", license: false)).Accepted);
        const string resources = ",\"resource_manifest\":\"resources.json\"";
        var good = $$"""{"files":[{"path":"model.bin","sha256":"{{Sha("weights")}}"}]}""";
        Assert.True(registry.Register(MakeProvider("res-ok", Manifest(resources: resources), resourcesJson: good)).Accepted);
        Assert.False(registry.Register(MakeProvider("res-missing", Manifest(resources: resources), resourcesJson: good, resourceFileText: null)).Accepted);
        Assert.False(registry.Register(MakeProvider("res-bad", Manifest(resources: resources), resourcesJson: good, resourceFileText: "tampered")).Accepted);
    }

    [Fact]
    public void Provider_IsNotRunnableUntilExplicitlyEnabledWithItsOrigin()
    {
        var registry = new TrainingProviderRegistry();
        var entry = registry.Register(MakeProvider("p")).Entry!;
        Assert.False(entry.Enabled);
        Assert.Throws<InvalidOperationException>(() => registry.Enable("acme.provider", "1.0.0", Path.Combine(_root, "elsewhere")));
        Assert.False(entry.Enabled);
        registry.Enable("acme.provider", "1.0.0", entry.Origin);
        Assert.True(entry.Enabled);
        registry.Disable("acme.provider", "1.0.0");
        Assert.False(entry.Enabled);
    }

    [Fact]
    public async Task Execute_Succeeds_AndReturnsVerifiedArtifacts()
    {
        var (registry, entry) = Enabled();
        var result = await Adapter(registry).ExecuteAsync(Ref(entry), Ctx(), "acme.train", Path.Combine(_root, "job"), new { mode = "ok" }, TestProject.Token);
        Assert.Equal("a.txt", Assert.Single(result.Artifacts).Path);
    }

    [Fact]
    public async Task Execute_RefusesDisabledUndeclaredAndChangedProviders()
    {
        var registry = new TrainingProviderRegistry();
        var entry = registry.Register(MakeProvider("p")).Entry!;
        var adapter = Adapter(registry);
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            adapter.ExecuteAsync(Ref(entry), Ctx(), "acme.train", Path.Combine(_root, "job"), new { }, TestProject.Token));
        registry.Enable("acme.provider", "1.0.0", entry.Origin);
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            adapter.ExecuteAsync(Ref(entry), Ctx(), "acme.other", Path.Combine(_root, "job"), new { }, TestProject.Token));
        File.AppendAllText(Path.Combine(entry.Root, "worker.py"), "\n# tampered\n");
        await Assert.ThrowsAsync<InvalidOperationException>(() =>
            adapter.ExecuteAsync(Ref(entry), Ctx(), "acme.train", Path.Combine(_root, "job"), new { }, TestProject.Token));
    }

    [Theory]
    [InlineData("malformed")]
    [InlineData("protocol")]
    [InlineData("badhash")]
    [InlineData("unexpected")]
    [InlineData("escape")]
    [InlineData("wrongjob")]
    public async Task Execute_NeverTreatsBrokenResponsesAsSuccess(string mode)
    {
        var (registry, entry) = Enabled();
        await Assert.ThrowsAnyAsync<Exception>(() => Adapter(registry)
            .ExecuteAsync(Ref(entry), Ctx(), "acme.train", Path.Combine(_root, "job-" + mode), new { mode }, TestProject.Token));
    }

    [Fact]
    public async Task InputArtifactHashMatch_RunsWithTheJobAndPlanIds()
    {
        var (registry, entry) = Enabled();
        var input = Path.Combine(_root, "input-ok");
        Directory.CreateDirectory(input);
        File.WriteAllText(Path.Combine(input, "in.txt"), "data");
        var context = new PluginRequestContext("job-1", "plan-1", input, [new PluginArtifact("in.txt", Sha("data"))]);
        // 入力のsha256が一致し、応答の job_id・plan_hash も一致するので成功として受け入れる。
        var result = await Adapter(registry).ExecuteAsync(Ref(entry), context, "acme.train", Path.Combine(_root, "job-input-ok"), new { mode = "ok" }, TestProject.Token);
        Assert.Equal("a.txt", Assert.Single(result.Artifacts).Path);
    }

    [Fact]
    public async Task InputArtifactHashMismatch_IsRefusedBeforeTheWorkerStarts()
    {
        var (registry, entry) = Enabled();
        var input = Path.Combine(_root, "input-ng");
        Directory.CreateDirectory(input);
        File.WriteAllText(Path.Combine(input, "in.txt"), "data");
        var context = new PluginRequestContext("job-1", "plan-1", input, [new PluginArtifact("in.txt", Sha("other"))]);
        var jobDir = Path.Combine(_root, "job-input-ng");
        // sha256 が一致しない入力は失敗(InvalidDataException)になり、Workerを起動しないので出力先も作られない。
        await Assert.ThrowsAsync<InvalidDataException>(() => Adapter(registry).ExecuteAsync(
            Ref(entry), context, "acme.train", jobDir, new { mode = "ok" }, TestProject.Token));
        Assert.False(Directory.Exists(jobDir));
    }

    // {
    //   責務: [InputHashMismatch_ThroughTrainingJobRunner_IsSavedAsFailed: TrainingJobRunner経由でProviderを呼び、入力sha256不一致が既存の Failed として保存されることを確認する]
    //   処理: [1: 有効なProviderと不一致の入力artifactを用意する 2: 保存済みjobをTrainingJobRunnerで実行し、学習処理内でPluginWorkerAdapterを呼ぶ 3: Failedと理由の保存、Workerを起動せず出力先が作られないことを確認する]
    //   補足: [偽workerは使わない(入力確認で起動前に失敗する)。CPUだけで動く]
    // }
    [Fact]
    public async Task InputHashMismatch_ThroughTrainingJobRunner_IsSavedAsFailed()
    {
        var (registry, entry) = Enabled();
        var input = Path.Combine(_root, "runner-input");
        Directory.CreateDirectory(input);
        File.WriteAllText(Path.Combine(input, "in.txt"), "data");
        var context = new PluginRequestContext("job-1", "plan-1", input, [new PluginArtifact("in.txt", Sha("other"))]);
        var jobDir = Path.Combine(_root, "runner-job");

        using var project = new TestProject();
        await project.SeedAsync(project.Segment("a", type: SegmentContentType.Singing));
        var planner = project.Planner();
        var batch = await planner.CreateBatchAsync(project.Workspace,
            [new SpeakerTrainingSelection { SpeakerId = "spk_a", Target = TrainingTarget.Singing, AutoCorrectionEnabled = false }], TestProject.Token);
        var jobId = Assert.Single(batch.Jobs).JobId;

        var state = await new TrainingJobRunner(planner).RunAsync(project.Workspace, batch.BatchId, jobId, async token =>
        {
            await Adapter(registry).ExecuteAsync(Ref(entry), context, "acme.train", jobDir, new { mode = "ok" }, token);
            return "log";
        }, TestProject.Token);

        Assert.Equal(TrainingJobState.Failed, state);
        var loaded = await project.Jobs.LoadBatchAsync(project.Workspace, batch.BatchId, TestProject.Token);
        var job = Assert.Single(loaded!.Jobs);
        Assert.Equal(TrainingJobState.Failed, job.State);
        Assert.Contains("入力artifactのhashが一致しません", job.ErrorMessage);
        Assert.False(Directory.Exists(jobDir));
    }

    // {
    //   責務: [SaveJobWithPlan: 学習ジョブを作り、保存済みのPlanHashを持つ解決済み計画を書き込む]
    //   引数: [project: テスト用プロジェクト, planHash: 保存するplan_hash(null は計画なしの旧データ)]
    //   戻り値: [batchId・jobId: 対象ジョブ]
    //   副作用: [ジョブのバッチを保存する]
    // }
    private static async Task<(string BatchId, string JobId)> SaveJobWithPlan(TestProject project, string? planHash)
    {
        await project.SeedAsync(project.Segment("a", type: SegmentContentType.Singing));
        var batch = await project.Planner().CreateBatchAsync(project.Workspace,
            [new SpeakerTrainingSelection { SpeakerId = "spk_a", Target = TrainingTarget.Singing, AutoCorrectionEnabled = false }], TestProject.Token);
        var job = Assert.Single(batch.Jobs);
        if (planHash is not null)
        {
            job.ResolvedPlan = new TrainingResolvedPlanRecord
            {
                ManifestHash = "m",
                InventoryRevision = "r",
                Executable = true,
                ProviderId = "acme.provider",
                PlanHash = planHash
            };
            await project.Jobs.SaveBatchAsync(project.Workspace, batch, TestProject.Token);
        }
        return (batch.BatchId, job.JobId);
    }

    // {
    //   責務: [SavedPlanHash_IsPassedToTheRequest_AndTheWorkerEchoesIt: 保存済みPlanHashが実行経路の要求に入り、Workerの応答と一致して成功することを確認する]
    //   処理: [1: 保存済みPlanHashのジョブを用意する 2: 実行経路で要求を作りAdapterで実行する 3: 成功と出力の保存を確認する]
    // }
    [Fact]
    public async Task SavedPlanHash_IsPassedToTheRequest_AndTheWorkerEchoesIt()
    {
        var (registry, entry) = Enabled();
        using var project = new TestProject();
        var (batchId, jobId) = await SaveJobWithPlan(project, "plan-saved");
        var jobDir = Path.Combine(_root, "wired-job");

        var state = await new TrainingJobRunner(project.Planner()).RunAsync(project.Workspace, batchId, jobId, async token =>
        {
            var job = (await project.Jobs.LoadBatchAsync(project.Workspace, batchId, token))!.Jobs.Single();
            var context = TrainingExecutionService.CreatePluginRequest(job, _root, []);
            await Adapter(registry).ExecuteAsync(Ref(entry), context, "acme.train", jobDir, new { mode = "ok" }, token);
            return "log";
        }, TestProject.Token);

        Assert.Equal(TrainingJobState.Succeeded, state);
        Assert.True(File.Exists(Path.Combine(jobDir, "a.txt")));
    }

    // {
    //   責務: [SavedPlanHashMismatch_RefusesBeforeWorkerStarts: 要求のplan_hashが保存済みと違うとき、Workerを起動せずFailedとして保存されることを確認する]
    //   処理: [1: 保存済みPlanHashのジョブを用意する 2: 要求のplan_hashだけ別の値にして実行する 3: Failed・理由の保存と出力先が作られないことを確認する]
    // }
    [Fact]
    public async Task SavedPlanHashMismatch_RefusesBeforeWorkerStarts_AndIsSavedAsFailed()
    {
        var (registry, entry) = Enabled();
        using var project = new TestProject();
        var (batchId, jobId) = await SaveJobWithPlan(project, "plan-saved");
        var jobDir = Path.Combine(_root, "mismatch-job");

        var state = await new TrainingJobRunner(project.Planner()).RunAsync(project.Workspace, batchId, jobId, async token =>
        {
            var job = (await project.Jobs.LoadBatchAsync(project.Workspace, batchId, token))!.Jobs.Single();
            var context = TrainingExecutionService.CreatePluginRequest(job, _root, []) with { PlanHash = "plan-other" };
            await Adapter(registry).ExecuteAsync(Ref(entry), context, "acme.train", jobDir, new { mode = "ok" }, token);
            return "log";
        }, TestProject.Token);

        Assert.Equal(TrainingJobState.Failed, state);
        var saved = Assert.Single((await project.Jobs.LoadBatchAsync(project.Workspace, batchId, TestProject.Token))!.Jobs);
        Assert.Contains("保存済みの計画と一致しません", saved.ErrorMessage);
        Assert.False(Directory.Exists(jobDir));
    }

    // {
    //   責務: [LegacyJobWithoutPlanHash_KeepsTheExistingBehavior: 旧データ(PlanHashなし)は要求のplan_hashが空のままになり、従来どおりWorkerを起動せず拒否されることを確認する]
    //   処理: [1: 計画なしのジョブを用意する 2: 実行経路で要求を作る 3: 要求が空の照合値を持ち、Workerを起動せずFailedになることを確認する]
    // }
    [Fact]
    public async Task LegacyJobWithoutPlanHash_KeepsTheExistingBehavior()
    {
        var (registry, entry) = Enabled();
        using var project = new TestProject();
        var (batchId, jobId) = await SaveJobWithPlan(project, null);
        var jobDir = Path.Combine(_root, "legacy-job");

        var state = await new TrainingJobRunner(project.Planner()).RunAsync(project.Workspace, batchId, jobId, async token =>
        {
            var job = (await project.Jobs.LoadBatchAsync(project.Workspace, batchId, token))!.Jobs.Single();
            var context = TrainingExecutionService.CreatePluginRequest(job, _root, []);
            Assert.Equal(string.Empty, context.PlanHash);
            Assert.Null(context.StoredPlanHash);
            await Adapter(registry).ExecuteAsync(Ref(entry), context, "acme.train", jobDir, new { mode = "ok" }, token);
            return "log";
        }, TestProject.Token);

        Assert.Equal(TrainingJobState.Failed, state);
        var saved = Assert.Single((await project.Jobs.LoadBatchAsync(project.Workspace, batchId, TestProject.Token))!.Jobs);
        Assert.Contains("plan_hashがありません", saved.ErrorMessage);
        Assert.False(Directory.Exists(jobDir));
    }

    [Fact]
    public async Task Execute_TimesOut_AndKillsTheWorker()
    {
        var (registry, entry) = Enabled();
        var started = DateTime.UtcNow;
        await Assert.ThrowsAsync<TimeoutException>(() => Adapter(registry, 2)
            .ExecuteAsync(Ref(entry), Ctx(), "acme.train", Path.Combine(_root, "job-hang"), new { mode = "hang" }, TestProject.Token));
        Assert.True(DateTime.UtcNow - started < TimeSpan.FromSeconds(30));
    }

    [Fact]
    public async Task WorkerCrash_IsAFailure_AndOtherProvidersStillRun()
    {
        var registry = new TrainingProviderRegistry();
        var crashing = registry.Register(MakeProvider("crash")).Entry!;
        var healthy = registry.Register(MakeProvider("healthy", Manifest(id: "acme.second"))).Entry!;
        registry.Enable("acme.provider", "1.0.0", crashing.Origin);
        registry.Enable("acme.second", "1.0.0", healthy.Origin);
        var adapter = Adapter(registry);

        // 異常終了は成功扱いにせず、登録と有効化の状態も変えない。
        await Assert.ThrowsAsync<InvalidOperationException>(() => adapter.ExecuteAsync(
            Ref(crashing), Ctx(), "acme.train", Path.Combine(_root, "job-crash"), new { mode = "crash" }, TestProject.Token));
        var ok = await adapter.ExecuteAsync(Ref(healthy), Ctx(), "acme.train", Path.Combine(_root, "job-healthy"), new { mode = "ok" }, TestProject.Token);
        Assert.Single(ok.Artifacts);
        Assert.Equal(2, registry.Entries.Count(x => x.Enabled));
    }

    [Fact]
    public async Task Cancellation_StopsTheWorker_AndIsNotReportedAsTimeout()
    {
        var (registry, entry) = Enabled("cancel");
        using var cancel = CancellationTokenSource.CreateLinkedTokenSource(TestProject.Token);
        cancel.CancelAfter(TimeSpan.FromSeconds(1));
        var started = DateTime.UtcNow;
        // 呼出し元の取消は、タイムアウト(TimeoutException)ではなく取消として返す。
        await Assert.ThrowsAnyAsync<OperationCanceledException>(() => Adapter(registry, 20)
            .ExecuteAsync(Ref(entry), Ctx(), "acme.train", Path.Combine(_root, "job-cancel"), new { mode = "hang" }, cancel.Token));
        Assert.True(DateTime.UtcNow - started < TimeSpan.FromSeconds(30));
    }

    [Fact]
    public async Task DisablingAProvider_StopsItsExecution()
    {
        var (registry, entry) = Enabled("disable");
        var adapter = Adapter(registry);
        await adapter.ExecuteAsync(Ref(entry), Ctx(), "acme.train", Path.Combine(_root, "job-disable-1"), new { mode = "ok" }, TestProject.Token);
        registry.Disable("acme.provider", "1.0.0");
        await Assert.ThrowsAsync<InvalidOperationException>(() => adapter.ExecuteAsync(
            Ref(entry), Ctx(), "acme.train", Path.Combine(_root, "job-disable-2"), new { mode = "ok" }, TestProject.Token));
    }

    [Fact]
    public async Task ResourceOrWorkerRemovedAfterEnable_IsRefusedNotSkipped()
    {
        const string resources = ",\"resource_manifest\":\"resources.json\"";
        var good = $$"""{"files":[{"path":"model.bin","sha256":"{{Sha("weights")}}"}]}""";
        var registry = new TrainingProviderRegistry();
        var resourceDir = MakeProvider("resource-gone", Manifest(resources: resources), resourcesJson: good);
        var withResource = registry.Register(resourceDir).Entry!;
        // 同じ(id, version)を避けるため、実行ファイルの欠損は別のProviderで確認する。
        var entryDir = MakeProvider("entry-gone", Manifest(id: "acme.second"));
        var withoutWorker = registry.Register(entryDir).Entry!;
        registry.Enable("acme.provider", "1.0.0", withResource.Origin);
        var adapter = Adapter(registry);

        // 資源の欠損は、資源なしで続行せず実行を拒否する。
        File.Delete(Path.Combine(resourceDir, "model.bin"));
        await Assert.ThrowsAsync<InvalidOperationException>(() => adapter.ExecuteAsync(
            Ref(withResource), Ctx(), "acme.train", Path.Combine(_root, "job-res"), new { mode = "ok" }, TestProject.Token));

        // 実行ファイルの欠損も同様に拒否する。
        registry.Enable("acme.second", "1.0.0", withoutWorker.Origin);
        File.Delete(Path.Combine(entryDir, "worker.py"));
        await Assert.ThrowsAsync<InvalidOperationException>(() => adapter.ExecuteAsync(
            Ref(withoutWorker), Ctx(), "acme.train", Path.Combine(_root, "job-entry"), new { mode = "ok" }, TestProject.Token));
    }

    [Fact]
    public async Task VerbsAreLimitedToTheDeclaredOnes()
    {
        var registry = new TrainingProviderRegistry();
        var entry = registry.Register(MakeProvider("verbs", Manifest(permissions: "[]",
            operations: """[{"operation_id":"acme.train","version":"1.0.0","verbs":["probe"]}]"""))).Entry!;
        registry.Enable("acme.provider", "1.0.0", entry.Origin);
        var adapter = Adapter(registry);

        // 宣言された probe は、書込みなしの空の応答として受け入れる。
        var probe = await adapter.InvokeAsync(Ref(entry), Ctx(), "acme.train", "probe", Path.Combine(_root, "job-probe"), new { mode = "empty" }, TestProject.Token);
        Assert.Empty(probe.Artifacts);
        // 宣言していない段階は、Workerを起動せずに拒否する。
        await Assert.ThrowsAsync<InvalidOperationException>(() => adapter.InvokeAsync(
            Ref(entry), Ctx(), "acme.train", "execute", Path.Combine(_root, "job-exec"), new { mode = "empty" }, TestProject.Token));
        await Assert.ThrowsAsync<InvalidOperationException>(() => adapter.InvokeAsync(
            Ref(entry), Ctx(), "acme.train", "train_forever", Path.Combine(_root, "job-x"), new { mode = "empty" }, TestProject.Token));
    }

    [Fact]
    public async Task OutputWithoutWritePermission_IsRefused()
    {
        var registry = new TrainingProviderRegistry();
        var entry = registry.Register(MakeProvider("readonly", Manifest(permissions: "[]"))).Entry!;
        registry.Enable("acme.provider", "1.0.0", entry.Origin);
        // 書込みを宣言していないProviderが出力を返しても、成功として受け入れない。
        await Assert.ThrowsAsync<InvalidDataException>(() => Adapter(registry).ExecuteAsync(
            Ref(entry), Ctx(), "acme.train", Path.Combine(_root, "job-readonly"), new { mode = "ok" }, TestProject.Token));
    }

    [Fact]
    public void OldJobs_CannotBeRebuiltWithAChangedOrRemovedProvider()
    {
        var (registry, entry) = Enabled();
        var reference = Ref(entry);
        Assert.Same(entry, registry.Resolve(reference.ProviderId!, reference.ProviderVersion!, reference.ProviderHash!));
        Assert.Throws<InvalidOperationException>(() => registry.Resolve(reference.ProviderId!, reference.ProviderVersion!, "other-hash"));
        Assert.Throws<InvalidOperationException>(() =>
            new TrainingProviderRegistry().Resolve(reference.ProviderId!, reference.ProviderVersion!, reference.ProviderHash!));
    }

    // {
    //   責務: [SymlinkEscapingTheProviderRoot_IsRefused: Providerルート内のリンクが外を指すと、ファイル・ディレクトリのどちらでもパス解決で拒否されることを確認する]
    //   処理: [1: 外部のファイルへのファイルリンクを拒否 2: 外部のディレクトリへのディレクトリリンク経由のパスを拒否 3: 通常の相対パスは従来どおり受け入れる]
    //   エラー: [リンクを辿る解決は InvalidDataException(成功扱いにしない)]
    // }
    [Fact]
    public void SymlinkEscapingTheProviderRoot_IsRefused()
    {
        var outsideFile = Path.Combine(_root, "outside.txt");
        var outsideDir = Path.Combine(_root, "outside-dir");
        Directory.CreateDirectory(outsideDir);
        File.WriteAllText(outsideFile, "secret");
        File.WriteAllText(Path.Combine(outsideDir, "data.bin"), "secret");
        var providerRoot = Path.Combine(_root, "provider");
        Directory.CreateDirectory(providerRoot);
        File.CreateSymbolicLink(Path.Combine(providerRoot, "link.txt"), outsideFile);
        File.CreateSymbolicLink(Path.Combine(providerRoot, "linkdir"), outsideDir);

        Assert.Throws<InvalidDataException>(() => TrainingProviderValidator.Contain(providerRoot, "link.txt"));
        Assert.Throws<InvalidDataException>(() => TrainingProviderValidator.Contain(providerRoot, "linkdir/data.bin"));
        // 通常の相対パス(存在しないファイルを含む)は従来どおり受け入れる。
        File.WriteAllText(Path.Combine(providerRoot, "ok.txt"), "x");
        Assert.Equal(Path.GetFullPath(Path.Combine(providerRoot, "ok.txt")), TrainingProviderValidator.Contain(providerRoot, "ok.txt"));
        Assert.Equal(Path.GetFullPath(Path.Combine(providerRoot, "missing.txt")), TrainingProviderValidator.Contain(providerRoot, "missing.txt"));
    }

    [Fact]
    public void ParseRejectsMalformedJson()
    {
        Assert.Throws<InvalidDataException>(() => TrainingProviderValidator.Parse("{not json"));
        Assert.Throws<InvalidDataException>(() => TrainingProviderValidator.Parse("[]"));
        _ = JsonDocument.Parse(Manifest());
    }

    // 実行直前の照合: 登録簿の無効化・登録後の改変を、別のレシピへ戻さず止めることを確認する。
    private static TrainingJobRecord PlanJob(TrainingProviderEntry entry) => new()
    {
        JobId = "job-1",
        SpeakerId = "spk_a",
        Target = TrainingTarget.Talk,
        DatasetFingerprint = "fp",
        ResolvedPlan = new TrainingResolvedPlanRecord
        {
            ManifestHash = "m",
            InventoryRevision = "rev",
            Executable = true,
            ProviderId = "acme.provider",
            ProviderVersion = "1.0.0",
            ProviderHash = entry.Hash
        }
    };

    [Fact]
    public void ProviderPlan_IsRefused_WhileTheProviderIsDisabled_AndAcceptedWhenEnabled()
    {
        var registry = new TrainingProviderRegistry();
        var entry = registry.Register(MakeProvider("gate-disabled")).Entry!;
        var job = PlanJob(entry);
        var error = Assert.Throws<InvalidOperationException>(() => TrainingPreflightService.RequireProviderIntact(job, registry));
        Assert.Contains("有効化されていません", error.Message);

        registry.Enable("acme.provider", "1.0.0", entry.Origin);
        TrainingPreflightService.RequireProviderIntact(job, registry);
    }

    [Fact]
    public void ProviderPlan_IsRefused_WhenTheProviderFilesChangedAfterRegistration()
    {
        var (registry, entry) = Enabled("gate-tamper");
        var job = PlanJob(entry);
        TrainingPreflightService.RequireProviderIntact(job, registry);

        File.WriteAllText(entry.EntryPath, "# 改変されたworker");
        var error = Assert.Throws<InvalidOperationException>(() => TrainingPreflightService.RequireProviderIntact(job, registry));
        Assert.Contains("登録後に変更", error.Message);
    }

    // {
    //   責務: [UnregisteredProviderPlan_IsRefusedBeforeAnyStart: 登録簿にないProviderを使う計画が、Workerを起動する前に拒否されることを確認する(D-35)]
    //   処理: [1: 空の登録簿に対し、Providerを使う計画の照合を行う 2: 例外になり、Providerが登録されていないことが理由に含まれることを確認する]
    //   補足: [Preflight は計画を作り直すため、実行直前の照合(RequireProviderIntact)で判定する。偽workerは使わない]
    // }
    [Fact]
    public void UnregisteredProviderPlan_IsRefusedBeforeAnyStart()
    {
        var source = new TrainingProviderRegistry();
        var entry = source.Register(MakeProvider("gate-unregistered")).Entry!;
        var job = PlanJob(entry);
        var empty = new TrainingProviderRegistry();
        var error = Assert.Throws<InvalidOperationException>(() => TrainingPreflightService.RequireProviderIntact(job, empty));
        Assert.Contains("登録されていない", error.Message);
    }
}

using System.IO.Compression;
using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// 学習Modの配置・再読込・有効化・無効化・日本語表示・zip取込を確認する。学習アルゴリズムと実Workerは対象外(CPUだけで動く範囲)。
public sealed class TrainingModPackLoaderTests : IDisposable
{
    private readonly string _root = Path.Combine(Path.GetTempPath(), "YourSinger.Tests", "mods-" + Guid.NewGuid().ToString("N"));
    private string ZipSourceDir => _root + "-src";
    private string StateDir => _root + "-state";
    private string StateFile => Path.Combine(StateDir, "mod-state.json");

    public void Dispose()
    {
        if (Directory.Exists(_root)) Directory.Delete(_root, true);
        if (Directory.Exists(ZipSourceDir)) Directory.Delete(ZipSourceDir, true);
        if (Directory.Exists(StateDir)) Directory.Delete(StateDir, true);
    }

    private static OperationRegistry Operations()
    {
        var registry = new OperationRegistry();
        registry.Register("test.prepare", ["speech_teacher", "identity_reference"], ["speaker_features"]);
        registry.Register("test.train", ["speech_teacher"], ["talk_model", "model_artifact"]);
        return registry;
    }

    private static string PresetJson(string id = "community.warm", string version = "1.0.0", string traits = """{"breathiness":0.6,"tension":0.2}""") => $$"""
        {
          "schema_version": "1", "preset_id": "{{id}}", "version": "{{version}}",
          "display_name_ja": "あたたかい", "description_ja": "テスト用の質感",
          "supported_targets": ["talk","singing"], "traits": {{traits}},
          "required_capability_tags": ["breath_control"], "preferred_strategy_tags": []
        }
        """;

    private static string StrategyJson(string id = "community.talk", string version = "1.0.0") => $$"""
        {
          "schema_version": "1", "strategy_id": "{{id}}", "version": "{{version}}",
          "display_name_ja": "テスト戦略", "description_ja": "テスト用の戦略",
          "supported_targets": ["talk"], "supported_preset_ids": [],
          "requirements": [{"role":"speech_teacher","metric":"eligible_seconds","op":"gte","value":60}],
          "required_capabilities": [],
          "stages": [
            {"id":"prepare","operation_id":"test.prepare","depends_on":[],"input_roles":["speech_teacher"],"output_types":["speaker_features"]},
            {"id":"train","operation_id":"test.train","depends_on":["prepare"],"input_roles":["speech_teacher"],"output_types":["talk_model","model_artifact"]}
          ],
          "expected_output_types": ["talk_model"]
        }
        """;

    private static string ProviderJson(string id = "acme.provider", string version = "1.0.0") => $$"""
        {"schema_version":"1","provider_id":"{{id}}","version":"{{version}}","protocol_version":"1",
         "display_name_ja":"テストProvider","runtime":{"kind":"external_process","entry":"worker.py"},
         "operations":[{"operation_id":"acme.train","version":"1.0.0"}],
         "permissions_requested":["read_provided_artifacts","write_job_artifacts"],
         "license_file":"LICENSE.txt"}
        """;

    // フォルダを作り、与えた宣言ファイルを書く。null の項目は書かない。
    private string MakePack(string name, string? preset = null, string? strategy = null, string? provider = null)
    {
        var dir = Path.Combine(_root, name);
        Directory.CreateDirectory(dir);
        if (preset is not null) File.WriteAllText(Path.Combine(dir, "preset.json"), preset);
        if (strategy is not null) File.WriteAllText(Path.Combine(dir, "strategy.json"), strategy);
        if (provider is not null)
        {
            File.WriteAllText(Path.Combine(dir, "provider.json"), provider);
            File.WriteAllText(Path.Combine(dir, "worker.py"), "# 偽worker: 実行しない");
            File.WriteAllText(Path.Combine(dir, "LICENSE.txt"), "MIT");
        }
        return dir;
    }

    private static (TexturePresetRegistry Presets, TrainingStrategyRegistry Strategies, TrainingProviderRegistry Providers) Registries() =>
        (new TexturePresetRegistry(), new TrainingStrategyRegistry(Operations()), new TrainingProviderRegistry());

    private TrainingModPackLoader Loader(out TexturePresetRegistry presets, out TrainingStrategyRegistry strategies, out TrainingProviderRegistry providers)
    {
        (presets, strategies, providers) = Registries();
        return new TrainingModPackLoader(_root, presets, strategies, providers);
    }

    private static TrainingModItemReport Item(TrainingModPackReport pack, string kind) => pack.Items.Single(x => x.Kind == kind);

    [Fact]
    public void DeclarativePack_AppearsOnReload_WithoutRebuild()
    {
        var loader = Loader(out var presets, out var strategies, out _);
        Assert.Empty(loader.Reload());

        MakePack("community.warm", PresetJson(), StrategyJson());
        var packs = loader.Reload();

        var pack = Assert.Single(packs);
        Assert.Equal("community.warm", pack.PackId);
        Assert.False(pack.IsCode);
        Assert.True(pack.Enabled);
        Assert.NotNull(presets.Find("community.warm", "1.0.0"));
        Assert.NotNull(strategies.Find("community.talk", "1.0.0"));
        Assert.Equal("非対応", TrainingModStatusLabels.Label(Item(pack, "preset").Status));
        Assert.Equal("利用可能", TrainingModStatusLabels.Label(Item(pack, "strategy").Status));
    }

    [Fact]
    public void Reload_PicksUpNewPackAndDropsRemovedPack()
    {
        var loader = Loader(out var presets, out _, out _);
        var dir = MakePack("community.warm", PresetJson());
        Assert.Single(loader.Reload());
        Assert.NotNull(presets.Find("community.warm"));

        Directory.Delete(dir, true);
        Assert.Empty(loader.Reload());
        Assert.Null(presets.Find("community.warm"));
    }

    [Fact]
    public void DisabledDeclarativePack_IsNotRegistered_AndCanBeEnabledAgain()
    {
        var loader = Loader(out var presets, out var strategies, out _);
        MakePack("community.warm", PresetJson(), StrategyJson());
        loader.Reload();

        var disabled = Assert.Single(loader.SetEnabled("community.warm", false));
        Assert.False(disabled.Enabled);
        Assert.Equal("無効", TrainingModStatusLabels.Label(Item(disabled, "preset").Status));
        Assert.Null(presets.Find("community.warm"));
        Assert.Null(strategies.Find("community.talk"));

        var enabled = Assert.Single(loader.SetEnabled("community.warm", true));
        Assert.True(enabled.Enabled);
        Assert.NotNull(presets.Find("community.warm"));
        Assert.NotNull(strategies.Find("community.talk"));
    }

    [Fact]
    public void BrokenItem_IsLocalizedToItsPack()
    {
        var loader = Loader(out var presets, out _, out _);
        MakePack("community.broken", preset: "{ not json");
        MakePack("community.good", PresetJson("community.good"));

        var packs = loader.Reload();
        var broken = packs.Single(x => x.PackId == "community.broken");
        var good = packs.Single(x => x.PackId == "community.good");

        Assert.Equal("不正", TrainingModStatusLabels.Label(Item(broken, "preset").Status));
        Assert.False(string.IsNullOrEmpty(Item(broken, "preset").Reason));
        Assert.Equal("非対応", TrainingModStatusLabels.Label(Item(good, "preset").Status));
        Assert.NotNull(presets.Find("community.good"));
        Assert.Null(presets.Find("community.broken"));
    }

    [Fact]
    public void FolderName_OutsideIdFormat_IsRejectedAsWholePack()
    {
        var loader = Loader(out var presets, out _, out _);
        MakePack("Bad Name", PresetJson("community.bad"));

        var pack = Assert.Single(loader.Reload());
        Assert.NotNull(pack.PackFailure);
        Assert.Empty(pack.Items);
        Assert.Null(presets.Find("community.bad"));
    }

    [Fact]
    public void EmptyFolder_IsReportedAsMissingDeclarations()
    {
        var loader = Loader(out _, out _, out _);
        Directory.CreateDirectory(Path.Combine(_root, "community.empty"));

        var pack = Assert.Single(loader.Reload());
        Assert.NotNull(pack.PackFailure);
    }

    [Fact]
    public void IdCollision_KeepsFirstPack_AndRejectsSecondPack()
    {
        var loader = Loader(out var presets, out _, out _);
        MakePack("community.a", PresetJson("community.same", traits: """{"breathiness":0.1}"""));
        MakePack("community.b", PresetJson("community.same", traits: """{"breathiness":0.9}"""));

        var packs = loader.Reload();
        Assert.Equal("非対応", TrainingModStatusLabels.Label(Item(packs.Single(x => x.PackId == "community.a"), "preset").Status));
        var second = Item(packs.Single(x => x.PackId == "community.b"), "preset");
        Assert.Equal("不正", TrainingModStatusLabels.Label(second.Status));
        Assert.Contains("別のModが", second.Reason);
        Assert.NotNull(presets.Find("community.same"));
    }

    [Fact]
    public void BuiltInId_CannotBeTakenOverByMod()
    {
        var loader = Loader(out _, out _, out _);
        MakePack("community.hijack", PresetJson("builtin.natural"));

        var item = Item(Assert.Single(loader.Reload()), "preset");
        Assert.Equal("不正", TrainingModStatusLabels.Label(item.Status));
        Assert.Contains("組み込み", item.Reason);
    }

    [Fact]
    public void CodeProvider_IsDisabledByDefault_AndNotActivatedByFilePresence()
    {
        var loader = Loader(out _, out _, out var providers);
        MakePack("acme.train", provider: ProviderJson());

        var pack = Assert.Single(loader.Reload());
        Assert.True(pack.IsCode);
        Assert.False(pack.Enabled);
        Assert.Equal("無効", TrainingModStatusLabels.Label(Item(pack, "provider").Status));
        Assert.False(providers.Find("acme.provider", "1.0.0")!.Enabled);
        Assert.Equal(["read_provided_artifacts", "write_job_artifacts"], pack.PermissionsRequested);
    }

    [Fact]
    public void CodeProvider_EnableRequiresOriginAcknowledgement()
    {
        var loader = Loader(out _, out _, out var providers);
        var dir = MakePack("acme.train", provider: ProviderJson());
        loader.Reload();

        Assert.Throws<InvalidOperationException>(() => loader.SetEnabled("acme.train", true, null));
        Assert.Throws<InvalidOperationException>(() => loader.SetEnabled("acme.train", true, Path.Combine(_root, "elsewhere")));
        Assert.False(providers.Find("acme.provider", "1.0.0")!.Enabled);

        var pack = Assert.Single(loader.SetEnabled("acme.train", true, dir));
        Assert.True(pack.Enabled);
        Assert.Equal("利用可能", TrainingModStatusLabels.Label(Item(pack, "provider").Status));
        Assert.True(providers.Find("acme.provider", "1.0.0")!.Enabled);
    }

    [Fact]
    public void CodeProvider_Disable_KeepsJobReferenceUnresolvedOnlyWhenRemoved()
    {
        var loader = Loader(out _, out _, out var providers);
        var dir = MakePack("acme.train", provider: ProviderJson());
        loader.Reload();
        var hash = providers.Find("acme.provider", "1.0.0")!.Hash;
        loader.SetEnabled("acme.train", true, dir);

        var disabled = Item(Assert.Single(loader.SetEnabled("acme.train", false)), "provider");
        Assert.Equal("無効", TrainingModStatusLabels.Label(disabled.Status));
        // 無効化しただけでは登録は残り、旧Jobは同じ内容で再解決できる。
        Assert.Equal(hash, providers.Resolve("acme.provider", "1.0.0", hash).Hash);

        Directory.Delete(dir, true);
        loader.Reload();
        Assert.Null(providers.Find("acme.provider", "1.0.0"));
        Assert.Throws<InvalidOperationException>(() => providers.Resolve("acme.provider", "1.0.0", hash));
    }

    [Fact]
    public void ModifiedProviderFile_IsRejectedAtEnableTime_NotSilentlyReused()
    {
        var loader = Loader(out _, out _, out var providers);
        var dir = MakePack("acme.train", provider: ProviderJson());
        loader.Reload();
        loader.SetEnabled("acme.train", true, dir);

        // 有効化の後に実行ファイルが変わったら、実行前の検査で拒否される。
        File.AppendAllText(Path.Combine(dir, "worker.py"), "\n# changed\n");
        Assert.Throws<InvalidOperationException>(() => TrainingProviderRegistry.EnsureUnchanged(providers.Find("acme.provider", "1.0.0")!));
    }

    [Fact]
    public void UnsupportedTexture_IsNeverReportedAsAvailable()
    {
        var loader = Loader(out var presets, out _, out _);
        MakePack("community.warm", PresetJson());
        loader.Reload();

        var entry = presets.Find("community.warm");
        Assert.NotNull(entry);
        Assert.NotEqual(TexturePresetStatus.Available, entry!.Status);
    }

    // 取込テスト用のzipを作る。stem がzipのファイル名、entries が (エントリ名, 内容) の並び。
    private string MakeZip(string stem, params (string Name, string Content)[] entries)
    {
        Directory.CreateDirectory(ZipSourceDir);
        var path = Path.Combine(ZipSourceDir, stem + ".zip");
        using var zip = ZipFile.Open(path, ZipArchiveMode.Create);
        foreach (var (name, content) in entries)
        {
            var entry = zip.CreateEntry(name);
            using var writer = new StreamWriter(entry.Open());
            writer.Write(content);
        }
        return path;
    }

    // zipの中央ディレクトリの最初のエントリの外部属性を、Unixのシンボリックリンクに書き換える。
    private static void MarkFirstEntryAsSymlink(string zipPath)
    {
        var bytes = File.ReadAllBytes(zipPath);
        var index = bytes.AsSpan().IndexOf(new byte[] { 0x50, 0x4B, 0x01, 0x02 });
        Assert.True(index >= 0);
        BitConverter.TryWriteBytes(bytes.AsSpan(index + 38), 0xA1FF0000u);
        File.WriteAllBytes(zipPath, bytes);
    }

    [Fact]
    public void ZipImport_InnerFolderPack_IsPlacedAndShownLikeManualPack()
    {
        var loader = Loader(out var presets, out _, out _);
        var zip = MakeZip("community.zipped", ("community.zipped/preset.json", PresetJson("community.zipped")), ("community.zipped/LICENSE", "MIT"));

        var result = loader.ImportZip(zip);

        Assert.True(result.Accepted);
        Assert.Equal("community.zipped", result.PackId);
        Assert.Equal(string.Empty, result.Reason);
        Assert.Equal("非対応", TrainingModStatusLabels.Label(Item(result.Report!, "preset").Status));
        Assert.NotNull(presets.Find("community.zipped"));
        Assert.True(File.Exists(Path.Combine(_root, "community.zipped", "preset.json")));
        Assert.False(Directory.Exists(Path.Combine(_root, ".import-tmp")));
    }

    [Fact]
    public void ZipImport_RootLevelFiles_UseZipFileNameAsId()
    {
        var loader = Loader(out var presets, out _, out _);
        var zip = MakeZip("community.rootzip", ("preset.json", PresetJson("community.rootzip")));

        var result = loader.ImportZip(zip);

        Assert.True(result.Accepted);
        Assert.Equal("community.rootzip", result.PackId);
        Assert.NotNull(presets.Find("community.rootzip"));
    }

    [Fact]
    public void ZipImport_CodePack_IsPlacedButStaysDisabled()
    {
        var loader = Loader(out _, out _, out var providers);
        var zip = MakeZip("acme.zipped",
            ("acme.zipped/provider.json", ProviderJson()), ("acme.zipped/worker.py", "# 偽worker"), ("acme.zipped/LICENSE.txt", "MIT"));

        var result = loader.ImportZip(zip);

        Assert.True(result.Accepted);
        Assert.True(result.Report!.IsCode);
        Assert.False(result.Report.Enabled);
        Assert.False(providers.Find("acme.provider", "1.0.0")!.Enabled);
    }

    [Theory]
    [InlineData("../escape.txt")]
    [InlineData("community.x/../../escape.txt")]
    [InlineData("/abs/escape.txt")]
    [InlineData("C:/escape.txt")]
    [InlineData("C:\\escape.txt")]
    [InlineData("community.x\\..\\escape.txt")]
    public void ZipImport_UnsafeEntryPath_IsRejected_AndLeavesNothing(string unsafeName)
    {
        var loader = Loader(out _, out _, out _);
        var zip = MakeZip("community.unsafe", ("community.unsafe/preset.json", PresetJson("community.unsafe")), (unsafeName, "escape"));

        var result = loader.ImportZip(zip);

        Assert.False(result.Accepted);
        Assert.Null(result.PackId);
        Assert.False(string.IsNullOrEmpty(result.Reason));
        Assert.Empty(Directory.GetFileSystemEntries(_root));
        Assert.False(File.Exists(Path.Combine(Path.GetDirectoryName(_root)!, "escape.txt")));
    }

    [Fact]
    public void ZipImport_SymlinkEntry_IsRejected()
    {
        var loader = Loader(out _, out _, out _);
        var zip = MakeZip("community.linkpack", ("link", "../../outside"));
        MarkFirstEntryAsSymlink(zip);

        var result = loader.ImportZip(zip);

        Assert.False(result.Accepted);
        Assert.Contains("シンボリックリンク", result.Reason);
        Assert.Empty(Directory.GetFileSystemEntries(_root));
    }

    [Fact]
    public void ZipImport_IdCollision_IsRejected_AndExistingPackIsKept()
    {
        var loader = Loader(out var presets, out _, out _);
        MakePack("community.dup", PresetJson("community.dup"));
        loader.Reload();
        var zip = MakeZip("community.dup", ("community.dup/preset.json", PresetJson("community.dup2", traits: """{"breathiness":0.9}""")));

        var result = loader.ImportZip(zip);

        Assert.False(result.Accepted);
        Assert.Contains("既に配置", result.Reason);
        Assert.Equal(PresetJson("community.dup"), File.ReadAllText(Path.Combine(_root, "community.dup", "preset.json")));
        Assert.NotNull(presets.Find("community.dup"));
        Assert.Null(presets.Find("community.dup2"));
        Assert.False(Directory.Exists(Path.Combine(_root, ".import-tmp")));
    }

    [Fact]
    public void ZipImport_ExtractionFailsMidway_LeavesNothingInModsRoot()
    {
        var loader = Loader(out var presets, out _, out _);
        // 2つ目のエントリは、1つ目で書いたファイルの下にフォルダを作ろうとするため展開が途中で失敗する。
        var zip = MakeZip("community.half",
            ("community.half/preset.json", PresetJson("community.half")),
            ("community.half/preset.json/inner.txt", "x"));

        var result = loader.ImportZip(zip);

        Assert.False(result.Accepted);
        Assert.False(string.IsNullOrEmpty(result.Reason));
        Assert.Empty(Directory.GetFileSystemEntries(_root));
        Assert.Null(presets.Find("community.half"));
    }

    [Fact]
    public void ZipImport_DoesNotChangeManuallyPlacedPacks_OnReload()
    {
        var loader = Loader(out var presets, out _, out _);
        MakePack("community.manual", PresetJson("community.manual"));
        loader.Reload();

        var result = loader.ImportZip(MakeZip("community.zipped", ("community.zipped/preset.json", PresetJson("community.zipped"))));
        Assert.True(result.Accepted);

        var packs = loader.Reload();
        Assert.Equal(["community.manual", "community.zipped"], packs.Select(x => x.PackId).ToArray());
        Assert.NotNull(presets.Find("community.manual"));
        Assert.NotNull(presets.Find("community.zipped"));
    }

    [Fact]
    public void ZipImport_InvalidDeclaration_IsAcceptedAndShownAsInvalid()
    {
        var loader = Loader(out _, out _, out _);
        var result = loader.ImportZip(MakeZip("community.broken", ("community.broken/preset.json", "{ not json")));

        Assert.True(result.Accepted);
        Assert.Equal("不正", TrainingModStatusLabels.Label(Item(result.Report!, "preset").Status));
    }

    private static ModImportLimits Limits(int maxEntries = 10000, long maxTotal = 4L << 30, long maxEntry = 2L << 30) =>
        new(maxEntries, maxTotal, maxEntry);

    // zipの中央ディレクトリの宣言サイズ(展開後)の合計を返す。
    private static long ZipDeclaredTotal(string zipPath)
    {
        using var zip = ZipFile.OpenRead(zipPath);
        return zip.Entries.Sum(x => x.Length);
    }

    // zipの中央ディレクトリの宣言サイズ(展開後)の最大値を返す。
    private static long ZipDeclaredMaxEntry(string zipPath)
    {
        using var zip = ZipFile.OpenRead(zipPath);
        return zip.Entries.Max(x => x.Length);
    }

    [Fact]
    public void ZipImport_DefaultLimits_AreTheDocumentedValues()
    {
        Assert.Equal(10000, ModImportLimits.Default.MaxEntries);
        Assert.Equal(4L * 1024 * 1024 * 1024, ModImportLimits.Default.MaxTotalBytes);
        Assert.Equal(2L * 1024 * 1024 * 1024, ModImportLimits.Default.MaxEntryBytes);
    }

    [Fact]
    public void ZipImport_EntryCountOverLimit_IsRejected_AndLeavesNothing()
    {
        var loader = Loader(out var presets, out _, out _);
        var zip = MakeZip("community.many",
            ("community.many/preset.json", PresetJson("community.many")), ("community.many/a.txt", "a"), ("community.many/b.txt", "b"));

        var result = loader.ImportZip(zip, Limits(maxEntries: 2));

        Assert.False(result.Accepted);
        Assert.Null(result.PackId);
        Assert.Contains("エントリ数", result.Reason);
        Assert.Empty(Directory.GetFileSystemEntries(_root));
        Assert.Null(presets.Find("community.many"));
    }

    [Fact]
    public void ZipImport_EntryCountAtLimit_IsAccepted()
    {
        var loader = Loader(out var presets, out _, out _);
        var zip = MakeZip("community.two", ("community.two/preset.json", PresetJson("community.two")), ("community.two/LICENSE", "MIT"));

        var result = loader.ImportZip(zip, Limits(maxEntries: 2));

        Assert.True(result.Accepted);
        Assert.NotNull(presets.Find("community.two"));
    }

    [Fact]
    public void ZipImport_TotalSizeOverLimit_IsRejectedBeforeExtraction_AndLeavesNothing()
    {
        var loader = Loader(out var presets, out _, out _);
        var zip = MakeZip("community.big",
            ("community.big/preset.json", PresetJson("community.big")), ("community.big/data.txt", new string('a', 100)));
        // 宣言サイズの合計より1バイト小さい上限にする。
        var total = ZipDeclaredTotal(zip);

        var result = loader.ImportZip(zip, Limits(maxTotal: total - 1));

        Assert.False(result.Accepted);
        Assert.Contains("合計サイズ", result.Reason);
        Assert.Empty(Directory.GetFileSystemEntries(_root));
        Assert.Null(presets.Find("community.big"));
    }

    [Fact]
    public void ZipImport_TotalSizeAtLimit_IsAccepted()
    {
        var loader = Loader(out var presets, out _, out _);
        var zip = MakeZip("community.exact",
            ("community.exact/preset.json", PresetJson("community.exact")), ("community.exact/data.txt", new string('a', 100)));
        var total = ZipDeclaredTotal(zip);

        var result = loader.ImportZip(zip, Limits(maxTotal: total));

        Assert.True(result.Accepted);
        Assert.NotNull(presets.Find("community.exact"));
    }

    [Fact]
    public void ZipImport_SingleEntryOverLimit_IsRejected_AndAtLimitIsAccepted()
    {
        var loader = Loader(out var presets, out _, out _);
        var over = MakeZip("community.over", ("community.over/preset.json", PresetJson("community.over")));
        var atLimit = MakeZip("community.edge", ("community.edge/preset.json", PresetJson("community.edge")));
        var largest = ZipDeclaredMaxEntry(atLimit);

        var rejected = loader.ImportZip(over, Limits(maxEntry: largest - 1));
        Assert.False(rejected.Accepted);
        Assert.Contains("1つのファイル", rejected.Reason);
        Assert.Empty(Directory.GetFileSystemEntries(_root));

        // 上限ちょうど(最大エントリの宣言サイズ)は通る。
        var accepted = loader.ImportZip(atLimit, Limits(maxEntry: largest));
        Assert.True(accepted.Accepted);
        Assert.NotNull(presets.Find("community.edge"));
    }

    [Fact]
    public void ZipImport_CopyWithinLimit_StopsWhenWrittenBytesExceedTotalLimit()
    {
        // 展開中の書込量の数え上げを直接確かめる(ZipArchive は宣言サイズを超えて読ませないため、zip からは再現しにくい)。
        using var source = new MemoryStream(new byte[100]);
        using var destination = new MemoryStream();
        long totalBytes = 0;

        var exception = Assert.ThrowsAny<Exception>(() =>
            TrainingModPackLoader.CopyWithinLimit(source, destination, "community.x/data.txt", Limits(maxTotal: 50), ref totalBytes));

        Assert.Contains("合計サイズ", exception.Message);
        Assert.Equal(0, destination.Length);
    }

    [Fact]
    public void ZipImport_CaseOnlyDifferentId_IsRejectedAsDuplicate_EvenOnCaseSensitiveFileSystem()
    {
        var loader = Loader(out var presets, out _, out _);
        // 大文字を含むフォルダは形式不正として読み込まれるが、ディスク上の同名判定は大文字小文字を区別しない。
        MakePack("Community.Dup", PresetJson("community.dup"));
        loader.Reload();
        var zip = MakeZip("community.dup", ("community.dup/preset.json", PresetJson("community.dup", traits: """{"breathiness":0.9}""")));

        var result = loader.ImportZip(zip);

        Assert.False(result.Accepted);
        Assert.Contains("既に配置", result.Reason);
        Assert.Equal(["Community.Dup"], Directory.GetDirectories(_root).Select(x => Path.GetFileName(x)).ToArray());
        Assert.False(Directory.Exists(Path.Combine(_root, ".import-tmp")));
    }

    [Theory]
    [InlineData(TexturePresetStatus.Available, "利用可能")]
    [InlineData(TexturePresetStatus.Partial, "一部対応")]
    [InlineData(TexturePresetStatus.Unavailable, "不足")]
    [InlineData(TexturePresetStatus.Unsupported, "非対応")]
    [InlineData(TexturePresetStatus.Disabled, "無効")]
    [InlineData(TexturePresetStatus.Invalid, "不正")]
    [InlineData("unknown_value", "不正")]
    public void StatusLabels_AreJapaneseDesignTerms(string status, string expected) =>
        Assert.Equal(expected, TrainingModStatusLabels.Label(status));

    [Theory]
    [InlineData("read_provided_artifacts", "提供された資料の読込")]
    [InlineData("write_job_artifacts", "ジョブ成果物の書込")]
    [InlineData("network", "未知の権限")]
    public void PermissionLabels_ShowRequestedRights(string permission, string expected) =>
        Assert.Equal(expected, TrainingModStatusLabels.PermissionLabel(permission));

    // {
    //   責務: [RestartedLoader: 同じ保存ファイルを使う新しい読込を作る(アプリの再起動に相当)]
    //   引数: [presets・strategies・providers: 新しく作った登録簿(out)]
    //   戻り値: [保存状態を読み直す TrainingModPackLoader]
    // }
    private TrainingModPackLoader RestartedLoader(out TexturePresetRegistry presets, out TrainingStrategyRegistry strategies, out TrainingProviderRegistry providers)
    {
        (presets, strategies, providers) = Registries();
        return new TrainingModPackLoader(_root, presets, strategies, providers, StateFile);
    }

    // {
    //   責務: [WriteState: 保存状態ファイルを与えた項目で書く(古い・改変された状態を再現する)]
    //   引数: [mods: Mod1件ずつの項目, schemaVersion: 書く版]
    //   副作用: [StateFile を上書きする]
    // }
    private void WriteState(IEnumerable<Dictionary<string, object>> mods, string schemaVersion = "1") =>
        File.WriteAllText(StateFile, JsonSerializer.Serialize(new Dictionary<string, object> { ["schema_version"] = schemaVersion, ["mods"] = mods }));

    [Fact]
    public void CodeProvider_EnableChoice_IsPersistedAndRestoredOnNextLoad()
    {
        var first = RestartedLoader(out _, out _, out _);
        var dir = MakePack("acme.train", provider: ProviderJson());
        first.Reload();
        first.SetEnabled("acme.train", true, dir);
        Assert.True(File.Exists(StateFile));

        var next = RestartedLoader(out _, out _, out var providers);
        var pack = Assert.Single(next.Reload());
        Assert.True(pack.Enabled);
        Assert.Equal("利用可能", TrainingModStatusLabels.Label(Item(pack, "provider").Status));
        Assert.True(providers.Find("acme.provider", "1.0.0")!.Enabled);
    }

    [Fact]
    public void CodeProvider_WithoutSavedChoice_StaysDisabledOnLoad()
    {
        MakePack("acme.train", provider: ProviderJson());
        var pack = Assert.Single(RestartedLoader(out _, out _, out var providers).Reload());
        Assert.False(pack.Enabled);
        Assert.False(providers.Find("acme.provider", "1.0.0")!.Enabled);
    }

    [Fact]
    public void CodeProvider_SavedChoice_IgnoredWhenOriginChanged()
    {
        var dir = MakePack("acme.train", provider: ProviderJson());
        var first = RestartedLoader(out _, out _, out _);
        first.Reload();
        first.SetEnabled("acme.train", true, dir);

        WriteState([new Dictionary<string, object>
        {
            ["pack_id"] = "acme.train", ["enabled"] = true,
            ["origin"] = Path.Combine(_root, "elsewhere"), ["permissions_requested"] = new[] { "read_provided_artifacts", "write_job_artifacts" }
        }]);
        var pack = Assert.Single(RestartedLoader(out _, out _, out var providers).Reload());
        Assert.False(pack.Enabled);
        Assert.False(providers.Find("acme.provider", "1.0.0")!.Enabled);
    }

    [Fact]
    public void CodeProvider_SavedChoice_IgnoredWhenRequestedPermissionsChanged()
    {
        var dir = MakePack("acme.train", provider: ProviderJson());
        var first = RestartedLoader(out _, out _, out _);
        first.Reload();
        first.SetEnabled("acme.train", true, dir);

        WriteState([new Dictionary<string, object>
        {
            ["pack_id"] = "acme.train", ["enabled"] = true,
            ["origin"] = dir, ["permissions_requested"] = new[] { "read_provided_artifacts" }
        }]);
        var pack = Assert.Single(RestartedLoader(out _, out _, out var providers).Reload());
        Assert.False(pack.Enabled);
        Assert.False(providers.Find("acme.provider", "1.0.0")!.Enabled);
    }

    [Fact]
    public void CodeProvider_DisableChoice_IsPersisted()
    {
        var dir = MakePack("acme.train", provider: ProviderJson());
        var first = RestartedLoader(out _, out _, out _);
        first.Reload();
        first.SetEnabled("acme.train", true, dir);
        first.SetEnabled("acme.train", false);

        var pack = Assert.Single(RestartedLoader(out _, out _, out var providers).Reload());
        Assert.False(pack.Enabled);
        Assert.False(providers.Find("acme.provider", "1.0.0")!.Enabled);
    }

    [Fact]
    public void DeclarativeDisableChoice_IsPersisted()
    {
        var first = RestartedLoader(out _, out _, out _);
        MakePack("community.warm", PresetJson(), StrategyJson());
        first.Reload();
        first.SetEnabled("community.warm", false);

        var next = RestartedLoader(out var presets, out var strategies, out _);
        var pack = Assert.Single(next.Reload());
        Assert.False(pack.Enabled);
        Assert.Null(presets.Find("community.warm"));
        Assert.Null(strategies.Find("community.talk"));
    }

    [Fact]
    public void UnreadableOrFutureStateFile_IsIgnoredOnLoad_AndNotOverwritten()
    {
        Directory.CreateDirectory(StateDir);
        File.WriteAllText(StateFile, "{ broken");
        MakePack("community.warm", PresetJson(), StrategyJson());
        var loader = RestartedLoader(out var presets, out _, out _);
        var pack = Assert.Single(loader.Reload());
        Assert.True(pack.Enabled);
        Assert.NotNull(presets.Find("community.warm"));

        Assert.Throws<InvalidOperationException>(() => loader.SetEnabled("community.warm", false));
        Assert.Equal("{ broken", File.ReadAllText(StateFile));

        File.WriteAllText(StateFile, """{"schema_version":"2","mods":[]}""");
        Assert.Throws<InvalidOperationException>(() => loader.SetEnabled("community.warm", false));
        Assert.Equal("""{"schema_version":"2","mods":[]}""", File.ReadAllText(StateFile));
    }

    [Fact]
    public void StateFile_IsWrittenWithSchemaVersion_AndLeavesNoTempFile()
    {
        MakePack("community.warm", PresetJson(), StrategyJson());
        var loader = RestartedLoader(out _, out _, out _);
        loader.Reload();
        loader.SetEnabled("community.warm", false);

        using var document = JsonDocument.Parse(File.ReadAllText(StateFile));
        Assert.Equal("1", document.RootElement.GetProperty("schema_version").GetString());
        Assert.Single(document.RootElement.GetProperty("mods").EnumerateArray());
        Assert.Equal(["mod-state.json"], Directory.GetFiles(StateDir).Select(x => Path.GetFileName(x) ?? string.Empty).ToArray());
    }
}

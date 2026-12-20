using YourSinger.Data.Models;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// 学習Modの配置・再読込・有効化・無効化・日本語表示を確認する。学習アルゴリズムと実Workerは対象外(CPUだけで動く範囲)。
public sealed class TrainingModPackLoaderTests : IDisposable
{
    private readonly string _root = Path.Combine(Path.GetTempPath(), "YourSinger.Tests", "mods-" + Guid.NewGuid().ToString("N"));

    public void Dispose()
    {
        if (Directory.Exists(_root)) Directory.Delete(_root, true);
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
}

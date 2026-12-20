using System.Text.RegularExpressions;
using YourSinger.Data.Models;

namespace YourSinger.Process.Processing.Training;

// {
//   責務: [TrainingModPackReport: 1つのModフォルダの読込結果。宣言ごとの状態と、コード付きModの出所・要求権限を持つ]
//   フィールド: [
//     PackId: フォルダ名(publisher.name 形式)。Origin: 絶対パス(出所として利用者へ示す)。
//     IsCode: provider.json を含むか。Enabled: 利用者が有効にしているか。
//     PermissionsRequested: provider.json が要求する権限。PackFailure: フォルダ全体の不正理由(無ければ null)。
//     Items: preset・strategy・provider ごとの状態
//   ]
//   補足: [1つのModの不正は、そのModの項目だけに局所化する。他のModには影響しない]
// }
public sealed record TrainingModPackReport(
    string PackId, string Origin, bool IsCode, bool Enabled, IReadOnlyList<string> PermissionsRequested,
    string? PackFailure, IReadOnlyList<TrainingModItemReport> Items);

// {
//   責務: [TrainingModItemReport: Mod内の宣言1件(preset・strategy・provider)の状態]
//   フィールド: [
//     Kind: "preset"・"strategy"・"provider" のいずれか。Id・Version: 宣言のID・版(読めなければファイル名と空)。
//     Status: TexturePresetStatus の値(日本語表示は TrainingModStatusLabels)。Reason: 状態の理由(無ければ空)
//   ]
// }
public sealed record TrainingModItemReport(string Kind, string Id, string Version, string Status, string Reason);

// {
//   責務: [TrainingModImportResult: zip取込の結果。受理されたModの読込結果、または拒否の日本語理由を持つ]
//   フィールド: [
//     Accepted: Modフォルダへ配置できたか。PackId: 配置したModのID(拒否時は null)。
//     Reason: 拒否理由(受理時は空)。Report: 再読込後のそのModの状態(拒否時は null)
//   ]
// }
public sealed record TrainingModImportResult(bool Accepted, string? PackId, string Reason, TrainingModPackReport? Report);

// {
//   責務: [TrainingModPackLoader: %LOCALAPPDATA%/YourSinger/mods/<pack-id>/ を読み、Modの宣言を既存の登録簿へ登録・外す]
//   処理: [
//     1: 再読込のたびに、前回登録した宣言を全て外してから、フォルダを順に読み直す(処理中Jobの版を切り替えない)
//     2: 宣言型(preset.json・strategy.json)は既定で有効、コード付き(provider.json)は既定で無効
//     3: 利用者が有効化したコード付きProviderだけ、出所の確認済みとして有効にする
//     4: 同じID・versionを別のModが宣言していれば後から読んだ側だけを不正にする
//   ]
//   補足: [
//     登録簿(TexturePresetRegistry・TrainingStrategyRegistry・TrainingProviderRegistry)の検証規則は既存のまま使う。
//     有効化の選択はメモリ上だけに保持する(永続化の場所は設計に無い。要決定)。
//     zip の取込は ImportZip(TrainingModPackLoader.ZipImport.cs)で、安全性を検査してから配置する。
//   ]
// }
public sealed partial class TrainingModPackLoader(
    string modsRoot, TexturePresetRegistry presets, TrainingStrategyRegistry strategies, TrainingProviderRegistry providers)
{
    public const string KindPreset = "preset";
    public const string KindStrategy = "strategy";
    public const string KindProvider = "provider";
    public const string PresetFile = "preset.json";
    public const string StrategyFile = "strategy.json";
    public const string ProviderFile = "provider.json";

    private readonly string _root = Path.GetFullPath(modsRoot);
    private readonly Dictionary<string, bool> _choices = new(StringComparer.Ordinal);
    private readonly Dictionary<string, LoadedPack> _loaded = new(StringComparer.Ordinal);
    private readonly Dictionary<(string Kind, string Id, string Version), string> _claims = new();

    [GeneratedRegex(@"^[a-z][a-z0-9_-]*\.[a-z][a-z0-9_.-]*$")]
    private static partial Regex PackIdPattern();

    private sealed record Registration(string Kind, string Id, string Version);

    private sealed record LoadedPack(string Dir, bool IsCode, List<Registration> Registrations, TrainingModPackReport Report);

    public string ModsRoot => _root;

    // {
    //   責務: [DefaultRoot: 既定のModフォルダを返す]
    //   戻り値: [%LOCALAPPDATA%/YourSinger/mods の絶対パス]
    // }
    public static string DefaultRoot() =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "YourSinger", "mods");

    // {
    //   責務: [Reload: Modフォルダを読み直し、宣言を既存の登録簿へ反映する]
    //   処理: [
    //     1: 前回の宣言を全て外す
    //     2: サブフォルダを名前順に読む。失敗はそのModだけを不正にする
    //     3: フォルダが無ければ Mod は無いものとして空を返す(例外にしない)
    //   ]
    //   戻り値: [Modごとの読込結果(PackId の順)]
    // }
    public IReadOnlyList<TrainingModPackReport> Reload()
    {
        UnloadAll();
        if (Directory.Exists(_root))
        {
            foreach (var dir in Directory.GetDirectories(_root).OrderBy(x => Path.GetFileName(x), StringComparer.Ordinal))
            {
                var fullDir = Path.GetFullPath(dir);
                LoadPack(Path.GetFileName(fullDir), fullDir);
            }
        }
        return [.. _loaded.Values.Select(x => x.Report).OrderBy(x => x.PackId, StringComparer.Ordinal)];
    }

    // {
    //   責務: [SetEnabled: Modを有効または無効にして、宣言を登録し直す]
    //   引数: [
    //     packId: Modのフォルダ名。enabled: 有効にするか。
    //     acknowledgedOrigin: コード付きModを有効にするとき、利用者が確認した出所(フォルダの絶対パス)
    //   ]
    //   処理: [
    //     1: コード付きModを有効にするときは、出所と要求権限を利用者が確認した値と照合する
    //     2: 選択を保存し、Reload で宣言を登録し直す
    //   ]
    //   戻り値: [再読込後のModごとの読込結果]
    //   エラー: [
    //     未読込のModは InvalidOperationException。出所が無い・一致しない・登録されていないProviderは拒否し、選択を変えない
    //   ]
    // }
    public IReadOnlyList<TrainingModPackReport> SetEnabled(string packId, bool enabled, string? acknowledgedOrigin = null)
    {
        if (!_loaded.TryGetValue(packId, out var pack))
            throw new InvalidOperationException($"読み込まれていないModです: {packId}");
        if (enabled && pack.IsCode)
        {
            if (string.IsNullOrWhiteSpace(acknowledgedOrigin))
                throw new InvalidOperationException("コード付きModを有効にするには、出所と要求権限の確認が必要です。");
            var provider = pack.Registrations.FirstOrDefault(x => x.Kind == KindProvider)
                ?? throw new InvalidOperationException($"Providerとして登録されていないため有効にできません: {packId}");
            providers.Enable(provider.Id, provider.Version, acknowledgedOrigin);
        }
        _choices[packId] = enabled;
        return Reload();
    }

    // {
    //   責務: [UnloadAll: 登録簿からこのローダーが登録した宣言を全て外す]
    //   処理: [1: 宣言の種類ごとに対応する登録簿の削除を呼ぶ 2: 読込結果と権限の重複検査用の記録を消す]
    //   副作用: [登録簿の内容が変わる。組み込みの宣言は対象外]
    // }
    private void UnloadAll()
    {
        foreach (var pack in _loaded.Values)
        {
            foreach (var registration in pack.Registrations)
            {
                switch (registration.Kind)
                {
                    case KindPreset: presets.RemoveMod(registration.Id, registration.Version); break;
                    case KindStrategy: strategies.Remove(registration.Id, registration.Version); break;
                    case KindProvider: providers.Remove(registration.Id, registration.Version); break;
                }
            }
        }
        _loaded.Clear();
        _claims.Clear();
    }

    // {
    //   責務: [LoadPack: 1つのModフォルダを読み、宣言を登録する]
    //   引数: [packId: フォルダ名, dir: フォルダの絶対パス]
    //   処理: [
    //     1: フォルダ名がIDの形式でなければ、フォルダ全体を不正にして中身を読まない
    //     2: preset.json・strategy.json・provider.json を順に登録する
    //     3: 有効状態に応じて登録を残すか外すかを決める
    //   ]
    //   副作用: [登録簿へ登録し、_loaded と _claims を更新する]
    // }
    private void LoadPack(string packId, string dir)
    {
        var registrations = new List<Registration>();
        var items = new List<TrainingModItemReport>();
        var permissions = new List<string>();
        var isCode = File.Exists(Path.Combine(dir, ProviderFile));
        var enabled = _choices.TryGetValue(packId, out var chosen) ? chosen : !isCode;
        string? packFailure = null;
        if (!PackIdPattern().IsMatch(packId))
            packFailure = $"フォルダ名がModのID形式(publisher.name)ではありません: {packId}";
        else if (!isCode && !File.Exists(Path.Combine(dir, PresetFile)) && !File.Exists(Path.Combine(dir, StrategyFile)))
            packFailure = "preset.json・strategy.json・provider.json のいずれもありません。";
        else
        {
            if (File.Exists(Path.Combine(dir, PresetFile)))
                items.Add(LoadPreset(packId, dir, enabled, registrations));
            if (File.Exists(Path.Combine(dir, StrategyFile)))
                items.Add(LoadStrategy(packId, dir, enabled, registrations));
            if (isCode)
                items.Add(LoadProvider(packId, dir, enabled, registrations, permissions));
        }
        var report = new TrainingModPackReport(packId, dir, isCode, enabled, permissions, packFailure, items);
        _loaded[packId] = new LoadedPack(dir, isCode, registrations, report);
    }

    // {
    //   責務: [LoadPreset: preset.json を質感の登録簿へ登録する]
    //   引数: [packId: Mod ID, dir: フォルダ, enabled: 有効か, registrations: 登録した宣言の記録]
    //   戻り値: [宣言1件の状態]
    //   処理: [1: 形式とIDを読む 2: 他のModと衝突しないか確認する 3: 登録し、無効なら外す]
    // }
    private TrainingModItemReport LoadPreset(string packId, string dir, bool enabled, List<Registration> registrations)
    {
        var file = Path.Combine(dir, PresetFile);
        try
        {
            var json = File.ReadAllText(file);
            var parsed = TexturePresetValidator.Parse(json);
            if (IsClaimed(packId, KindPreset, parsed.PresetId, parsed.Version))
                return Invalid(KindPreset, parsed.PresetId, parsed.Version, "別のModが同じID・versionを宣言しています。");
            var result = presets.RegisterMod(json, dir);
            if (!result.Accepted || result.Entry is null)
                return Invalid(KindPreset, parsed.PresetId, parsed.Version, result.Failure ?? "登録できません。");
            Claim(packId, KindPreset, parsed.PresetId, parsed.Version, registrations);
            if (enabled) return new TrainingModItemReport(KindPreset, parsed.PresetId, parsed.Version, result.Entry.Status, result.Entry.Reason);
            presets.RemoveMod(parsed.PresetId, parsed.Version);
            return new TrainingModItemReport(KindPreset, parsed.PresetId, parsed.Version, TexturePresetStatus.Disabled, string.Empty);
        }
        catch (Exception exception) when (exception is InvalidDataException or IOException or UnauthorizedAccessException)
        {
            return Invalid(KindPreset, PresetFile, string.Empty, exception.Message);
        }
    }

    // {
    //   責務: [LoadStrategy: strategy.json を学習戦略の登録簿へ登録する]
    //   引数: [packId: Mod ID, dir: フォルダ, enabled: 有効か, registrations: 登録した宣言の記録]
    //   戻り値: [宣言1件の状態]
    //   処理: [1: 形式とStage DAGを読む 2: 他のModと衝突しないか確認する 3: 登録し、無効なら外す]
    // }
    private TrainingModItemReport LoadStrategy(string packId, string dir, bool enabled, List<Registration> registrations)
    {
        var file = Path.Combine(dir, StrategyFile);
        try
        {
            var json = File.ReadAllText(file);
            var parsed = TrainingStrategyValidator.Parse(json);
            if (IsClaimed(packId, KindStrategy, parsed.StrategyId, parsed.Version))
                return Invalid(KindStrategy, parsed.StrategyId, parsed.Version, "別のModが同じID・versionを宣言しています。");
            var result = strategies.RegisterMod(json, dir);
            if (!result.Accepted || result.Entry is null)
                return Invalid(KindStrategy, parsed.StrategyId, parsed.Version, result.Failure ?? "登録できません。");
            Claim(packId, KindStrategy, parsed.StrategyId, parsed.Version, registrations);
            if (enabled) return new TrainingModItemReport(KindStrategy, parsed.StrategyId, parsed.Version, result.Entry.Status, result.Entry.Reason);
            strategies.Remove(parsed.StrategyId, parsed.Version);
            return new TrainingModItemReport(KindStrategy, parsed.StrategyId, parsed.Version, TexturePresetStatus.Disabled, string.Empty);
        }
        catch (Exception exception) when (exception is InvalidDataException or IOException or UnauthorizedAccessException)
        {
            return Invalid(KindStrategy, StrategyFile, string.Empty, exception.Message);
        }
    }

    // {
    //   責務: [LoadProvider: provider.json のコード付きProviderを登録し、有効化されていれば実行前の改変検査を通す]
    //   引数: [packId: Mod ID, dir: フォルダ, enabled: 有効か, registrations: 登録した宣言の記録, permissions: 要求権限の記録先]
    //   戻り値: [宣言1件の状態]
    //   処理: [
    //     1: 宣言を検証し、他のModと衝突しないか確認する
    //     2: 登録する(無効のまま。コードは起動しない)
    //     3: 有効なら、実行ファイル・資源の hash を確認してから有効にする。無効なら無効のままにする
    //   ]
    //   副作用: [有効化の選択が残っていれば、同じ出所で Provider を有効にする(利用者が確認済みの値)]
    // }
    private TrainingModItemReport LoadProvider(
        string packId, string dir, bool enabled, List<Registration> registrations, List<string> permissions)
    {
        var file = Path.Combine(dir, ProviderFile);
        try
        {
            var parsed = TrainingProviderValidator.Parse(File.ReadAllText(file));
            permissions.AddRange(parsed.PermissionsRequested);
            if (IsClaimed(packId, KindProvider, parsed.ProviderId, parsed.Version))
                return Invalid(KindProvider, parsed.ProviderId, parsed.Version, "別のModが同じID・versionを宣言しています。");
            var registration = providers.Register(dir);
            if (!registration.Accepted || registration.Entry is null)
                return Invalid(KindProvider, parsed.ProviderId, parsed.Version, registration.Failure ?? "登録できません。");
            Claim(packId, KindProvider, parsed.ProviderId, parsed.Version, registrations);
            if (!enabled)
            {
                providers.Disable(parsed.ProviderId, parsed.Version);
                return new TrainingModItemReport(KindProvider, parsed.ProviderId, parsed.Version, TexturePresetStatus.Disabled, string.Empty);
            }
            try
            {
                TrainingProviderRegistry.EnsureUnchanged(registration.Entry);
            }
            catch (InvalidOperationException exception)
            {
                providers.Disable(parsed.ProviderId, parsed.Version);
                return Invalid(KindProvider, parsed.ProviderId, parsed.Version, exception.Message);
            }
            providers.Enable(parsed.ProviderId, parsed.Version, dir);
            return new TrainingModItemReport(KindProvider, parsed.ProviderId, parsed.Version, TexturePresetStatus.Available, string.Empty);
        }
        catch (Exception exception) when (exception is InvalidDataException or IOException or UnauthorizedAccessException)
        {
            return Invalid(KindProvider, ProviderFile, string.Empty, exception.Message);
        }
    }

    // {
    //   責務: [IsClaimed: 同じ宣言を別のModがこの読込で先に登録しているかを確認する]
    //   引数: [packId: 確認元のMod, kind・id・version: 宣言の種類とID・版]
    //   戻り値: [別のModが宣言済みなら true]
    // }
    private bool IsClaimed(string packId, string kind, string id, string version) =>
        _claims.TryGetValue((kind, id, version), out var owner) && owner != packId;

    // {
    //   責務: [Claim: 宣言を、このModの登録として記録する]
    //   引数: [packId・kind・id・version: 宣言, registrations: 記録先]
    //   副作用: [_claims と registrations に追加する。再読込時に登録簿から外すため]
    // }
    private void Claim(string packId, string kind, string id, string version, List<Registration> registrations)
    {
        _claims[(kind, id, version)] = packId;
        registrations.Add(new Registration(kind, id, version));
    }

    // {
    //   責務: [Invalid: 宣言1件を不正として返す]
    //   引数: [kind・id・version: 宣言, reason: 不正の理由(利用者に示す日本語)]
    //   戻り値: [Status が不正の宣言状態]
    // }
    private static TrainingModItemReport Invalid(string kind, string id, string version, string reason) =>
        new(kind, id, version, TexturePresetStatus.Invalid, reason);
}

using System.Security.Cryptography;
using System.Text;
using YourSinger.Data.Models;

namespace YourSinger.Process.Processing.Training;

// {
//   "責務": {"DiffSingerConfigRecipe": "質感から決まる、固定DiffSinger v2.5.1のAcoustic設定差分と、その正規化hashを表す"},
//   "フィールド": {
//     "Overrides": "設定キー(昇順)と値。公式acoustic.yamlに存在するキーだけを持つ",
//     "ConfigHash": "正規化した Overrides 全体のSHA-256。Recipe IDではなく実設定の内容から決まる",
//     "BlockingReasons": "設定を作れない理由(日本語)。空なら作成済み"
//   }
// }
public sealed record DiffSingerConfigRecipe(
    IReadOnlyDictionary<string, bool> Overrides, string ConfigHash, IReadOnlyList<string> BlockingReasons)
{
    public bool Ready => BlockingReasons.Count == 0;
}

// {
//   "責務": {"DiffSingerConfigRecipeCompiler": "質感と実測教師の有無から、実際のTrainer設定差分を作る"},
//   "補足": ["未登録のMod質感は natural へ暗黙に置き換えず、registeredModOverrides での明示登録を要求する",
//            "表現教師が無いのに use_*_embed=true にせず、不足を具体的に返す"]
// }
public static class DiffSingerConfigRecipeCompiler
{
    // 固定DiffSinger v2.5.1の configs/acoustic.yaml にある表現埋め込みキー(推測で増やさない)。
    public static readonly IReadOnlyList<string> KnownKeys =
        ["use_breathiness_embed", "use_energy_embed", "use_tension_embed", "use_voicing_embed"];

    private static readonly IReadOnlyDictionary<string, string> TeacherByKey = new Dictionary<string, string>
    {
        ["use_breathiness_embed"] = "breathiness",
        ["use_energy_embed"] = "energy",
        ["use_tension_embed"] = "tension",
        ["use_voicing_embed"] = "voicing"
    };

    // {
    //   "責務": {"Compile": "質感から設定差分とhashを作る"},
    //   "引数": {
    //     "preset": "採用した質感",
    //     "availableTeachers": "実測教師の種類(breathiness/energy/tension/voicing)。null は教師の有無を検査しない",
    //     "registeredModOverrides": "明示登録されたMod質感の設定差分(presetId→値)。無ければ null"
    //   },
    //   "戻り値": {"recipe": "設定差分。教師不足・未登録質感は BlockingReasons に理由を入れ、hash は空文字"}
    // }
    public static DiffSingerConfigRecipe Compile(
        TexturePresetRecord preset, IReadOnlySet<string>? availableTeachers = null,
        IReadOnlyDictionary<string, IReadOnlyDictionary<string, bool>>? registeredModOverrides = null)
    {
        ArgumentNullException.ThrowIfNull(preset);
        var overrides = KnownKeys.ToDictionary(x => x, _ => false, StringComparer.Ordinal);
        if (preset.PresetId.StartsWith("builtin.", StringComparison.Ordinal))
        {
            var expressive = preset.PresetId switch
            {
                "builtin.expressive_complex" or "builtin.characterized" => KnownKeys,
                "builtin.soft_breathy" => ["use_breathiness_embed"],
                "builtin.powerful" => ["use_voicing_embed", "use_tension_embed"],
                _ => (IReadOnlyList<string>)[]
            };
            foreach (var key in expressive) overrides[key] = true;
        }
        else if (registeredModOverrides is not null && registeredModOverrides.TryGetValue(preset.PresetId, out var registered))
        {
            var unknown = registered.Keys.Where(x => !KnownKeys.Contains(x)).ToList();
            if (unknown.Count > 0)
                return Blocked($"未登録の設定キーです: {string.Join(", ", unknown)}");
            foreach (var (key, value) in registered) overrides[key] = value;
        }
        else
        {
            return Blocked($"Mod質感「{preset.PresetId}」のRecipeが未登録です。明示的に登録してください(naturalへは置き換えません)。");
        }

        var reasons = new List<string>();
        if (availableTeachers is not null)
            foreach (var key in overrides.Where(x => x.Value).Select(x => x.Key))
                if (!availableTeachers.Contains(TeacherByKey[key]))
                    reasons.Add($"{key}=true には実測の{TeacherByKey[key]}教師が必要ですが、ありません。");
        if (reasons.Count > 0)
            return new DiffSingerConfigRecipe(overrides, "", reasons);
        return new DiffSingerConfigRecipe(overrides, HashOf(overrides), []);
    }

    // {
    //   "責務": {"HashOf": "設定差分をキー昇順に正規化してSHA-256を返す"},
    //   "引数": {"overrides": "設定キーと値"},
    //   "戻り値": {"hash": "16進小文字のSHA-256"}
    // }
    public static string HashOf(IReadOnlyDictionary<string, bool> overrides)
    {
        var text = string.Join('\n', overrides.OrderBy(x => x.Key, StringComparer.Ordinal)
            .Select(x => $"{x.Key}={(x.Value ? "true" : "false")}"));
        return Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(text)));
    }

    // {
    //   "責務": {"ToYaml": "設定差分を、Trainerへ渡すoverlay YAML(キー昇順)にする"},
    //   "引数": {"overrides": "設定キーと値"},
    //   "戻り値": {"yaml": "末尾改行つきYAML"}
    // }
    public static string ToYaml(IReadOnlyDictionary<string, bool> overrides) =>
        string.Concat(overrides.OrderBy(x => x.Key, StringComparer.Ordinal)
            .Select(x => $"{x.Key}: {(x.Value ? "true" : "false")}\n"));

    // {
    //   "責務": {"ToOverlayYaml": "作成済み(Ready)のRecipeの設定差分を、Trainerへ渡すoverlay YAMLにする。作れないRecipeは渡さない"},
    //   "引数": {"recipe": "Compile の戻り値"},
    //   "戻り値": {"yaml": "ToYaml と同じ内容(キー昇順・末尾改行つき)"},
    //   "エラー": {"InvalidOperationException": "BlockingReasons が残っている(教師不足・未登録質感)場合"},
    //   "補足": ["未決: 教師の種類を検査しない(availableTeachers が null)呼出しの true キーをそのまま出すかは、設計で決まるまで変えない"]
    // }
    public static string ToOverlayYaml(DiffSingerConfigRecipe recipe)
    {
        ArgumentNullException.ThrowIfNull(recipe);
        if (!recipe.Ready)
            throw new InvalidOperationException($"設定を作れないRecipeはoverlayにできません: {string.Join(" ", recipe.BlockingReasons)}");
        return ToYaml(recipe.Overrides);
    }

    private static DiffSingerConfigRecipe Blocked(string reason) =>
        new(new Dictionary<string, bool>(), "", [reason]);
}

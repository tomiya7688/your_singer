using System.Security.Cryptography;
using System.Text;
using YourSinger.Data.Models;

namespace YourSinger.Process.Processing.Training;

// 学習Recipeの1工程。OptionsHash は手法・入力役割・質感の版から決まり、同じ入力なら同じ値になる。
public sealed record SingingRecipeStage(string StageId, string OperationId, string OptionsHash);

// {
//   "責務": {"SingingRecipe": "候補(戦略)と質感から、Run前に固定する学習Recipeを表す"},
//   "フィールド": {
//     "RecipeId / RecipeVersion": "戦略と質感の組から決まるID・版",
//     "StrategyId / StrategyVersion / StrategyHash": "採用した戦略の参照",
//     "PresetId / PresetVersion / PresetHash": "採用した質感の参照",
//     "Stages": "工程ごとの手法とオプションhash",
//     "RequiredResources": "必要な入力役割と戦略の能力",
//     "UnmetTraits": "質感が必要とするが戦略が提供しない能力",
//     "BlockingReasons": "学習を始められない理由（日本語）",
//     "Supported": "完全に対応し、学習を始めてよいか",
//     "Hash": "Recipe全体の hash（質感・戦略・工程のいずれかが変われば変わる）"
//   },
//   "補足": "UnmetTraits や未提供の submodel がある Recipe は、利用者に隠さず Supported=false で返す。"
// }
public sealed record SingingRecipe(
    string RecipeId, string RecipeVersion,
    string StrategyId, string StrategyVersion, string StrategyHash,
    string PresetId, string PresetVersion, string PresetHash,
    IReadOnlyList<SingingRecipeStage> Stages,
    IReadOnlyList<string> RequiredResources,
    IReadOnlyList<string> UnmetTraits,
    IReadOnlyList<string> BlockingReasons,
    bool Supported,
    string Hash);

// {
//   "責務": {"SingingRecipeResolver": "歌唱の学習候補を、Run前に固定する Recipe へ変換する"},
//   "処理": [
//     "工程ごとのオプションhashを作る",
//     "質感が必要とする能力のうち戦略が提供しないものを集める",
//     "未提供の submodel と未対応の能力を、学習を止める理由として並べる",
//     "全体の hash を作る"
//   ]
// }
public static class SingingRecipeResolver
{
    // {
    //   "責務": {"Resolve": "候補1件と質感・戦略の能力から Recipe を作る"},
    //   "引数": {
    //     "candidate": "歌唱の学習候補",
    //     "preset": "採用した質感の登録内容",
    //     "strategyCapabilities": "戦略が提供する能力（RequiredCapabilities）",
    //     "availableTeachers": "実測の表現教師の種類。null は検査しない。不足は BlockingReasons になる"
    //   },
    //   "戻り値": {"recipe": "固定された Recipe。Supported が false なら学習を始めない"}
    // }
    public static SingingRecipe Resolve(
        SingingPlanCandidate candidate, TexturePresetEntry preset, IReadOnlyList<string> strategyCapabilities,
        IReadOnlySet<string>? availableTeachers = null)
    {
        ArgumentNullException.ThrowIfNull(candidate);
        ArgumentNullException.ThrowIfNull(preset);
        ArgumentNullException.ThrowIfNull(strategyCapabilities);

        var presetId = preset.Preset.PresetId;
        var presetVersion = preset.Preset.Version;
        // OptionsHash は実Trainer設定の正規化内容から作る(Recipe IDや質感hashだけの差では変えない)。
        var config = DiffSingerConfigRecipeCompiler.Compile(preset.Preset, availableTeachers);
        var stages = candidate.Stages.Select(stage => new SingingRecipeStage(
            stage.StageId, stage.OperationId,
            Sha256($"{stage.StageId}|{stage.OperationId}|{string.Join(',', stage.InputRoles)}|{config.ConfigHash}"))).ToList();
        var resources = candidate.Stages.SelectMany(x => x.InputRoles)
            .Distinct(StringComparer.Ordinal).Order(StringComparer.Ordinal)
            .Concat(strategyCapabilities.Select(x => $"capability:{x}"))
            .ToList();
        var unmet = StrategyFitEvaluator.MissingRequiredTags(preset.Preset, strategyCapabilities);
        var reasons = new List<string>();
        reasons.AddRange(config.BlockingReasons);
        if (candidate.FitOutcome != StrategyOutcome.Met)
            reasons.Add("戦略の要件が満たされていません。");
        if (unmet.Count > 0)
            reasons.Add($"質感「{preset.Preset.DisplayNameJa}」の必要な能力を、この戦略は提供しません: {string.Join(", ", unmet)}");
        if (candidate.MissingSubmodels.Count > 0)
            reasons.Add($"必須の submodel が未提供です: {string.Join(", ", candidate.MissingSubmodels)}");
        var recipeId = $"{candidate.Reference.StrategyId}@{presetId}";
        var recipeVersion = $"{candidate.Reference.Version}+{presetVersion}";
        var hash = Sha256(string.Join('\n', recipeId, recipeVersion, candidate.Reference.Hash, preset.Hash,
            string.Join(';', stages.Select(x => $"{x.StageId}|{x.OperationId}|{x.OptionsHash}")),
            string.Join(',', resources), string.Join(',', unmet), string.Join(',', candidate.MissingSubmodels)));
        return new SingingRecipe(
            recipeId, recipeVersion,
            candidate.Reference.StrategyId, candidate.Reference.Version, candidate.Reference.Hash,
            presetId, presetVersion, preset.Hash,
            stages, resources, unmet, reasons, reasons.Count == 0, hash);
    }

    // {
    //   "責務": {"ResolvePlan": "計画の全候補を、登録済みの質感・戦略から Recipe にする"},
    //   "引数": {"plan": "歌唱の学習計画", "presets": "質感の登録簿", "strategies": "戦略の登録簿"},
    //   "戻り値": {"recipes": "候補ごとの Recipe"},
    //   "エラー": {"InvalidOperationException": "計画の質感・戦略が登録簿に無い場合（計画と登録簿が一致していない）"}
    // }
    public static IReadOnlyList<SingingRecipe> ResolvePlan(
        SingingTrainingPlan plan, TexturePresetRegistry presets, TrainingStrategyRegistry strategies)
    {
        var preset = presets.Find(plan.PresetId, plan.PresetVersion)
            ?? throw new InvalidOperationException($"計画の質感が登録簿にありません: {plan.PresetId} {plan.PresetVersion}");
        return [.. plan.Candidates.Select(candidate =>
        {
            var entry = strategies.Find(candidate.Reference.StrategyId, candidate.Reference.Version)
                ?? throw new InvalidOperationException($"計画の戦略が登録簿にありません: {candidate.Reference.StrategyId}");
            return Resolve(candidate, preset, entry.Strategy.RequiredCapabilities);
        })];
    }

    private static string Sha256(string text) =>
        Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(text)));
}

// {
//   "責務": {"SingingRecipeGate": "学習を開始する前に、Recipeが対応済みかを確認して未対応なら止める"}
// }
public static class SingingRecipeGate
{
    // {
    //   "責務": {"RequireSupported": "対応済みのRecipeだけを学習開始へ通す"},
    //   "引数": {"recipe": "確認する学習Recipe"},
    //   "副作用": ["なし"],
    //   "エラー": {"InvalidOperationException": "Supported が false。停止理由を日本語で含む"},
    //   "補足": ["未対応を警告だけで通さない。設定のスイッチだけでは対応済みにならない(Resolverの判定を使う)"]
    // }
    public static void RequireSupported(SingingRecipe recipe)
    {
        ArgumentNullException.ThrowIfNull(recipe);
        if (recipe.Supported) return;
        throw new InvalidOperationException(
            $"この学習Recipe（{recipe.RecipeId}）は未対応のため学習を開始しません: {string.Join(" / ", recipe.BlockingReasons)}");
    }
}

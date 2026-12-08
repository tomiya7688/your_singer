using YourSinger.Data.Models;

namespace YourSinger.Process.Processing.Training;

// 歌唱の計画候補を、対応済みのRecipeだけ学習工程の解決器へ渡す。未対応の候補は理由つきで残す。
public sealed record SingingBridgeResult(
    ModeResolutionRequest Request, IReadOnlyList<SingingRecipe> UnsupportedRecipes);

// {
//   "責務": {"SingingResolverBridge": "計画候補のうち対応済みのRecipeだけを、学習モード解決の入力にする"},
//   "処理": [
//     "候補ごとに学習Recipeを作り、対応済みかを確認する",
//     "未対応の候補は解決器へ渡さず、停止理由つきで返す",
//     "対応済みの候補だけを解決器の候補にする"
//   ],
//   "補足": ["未対応を解決器の中で黙って別の候補へ切り替えないため、先に除外する"]
// }
public static class SingingResolverBridge
{
    // {
    //   "責務": {"Prepare": "計画から学習モード解決の入力を作り、未対応の候補を分けて返す"},
    //   "引数": {
    //     "plan": "歌唱の学習計画",
    //     "presets": "質感の登録簿",
    //     "strategies": "戦略の登録簿",
    //     "mode": "利用者が選んだ学習モード",
    //     "inventory": "素材の在庫",
    //     "texture": "利用者が指定した質感",
    //     "hardware": "実行環境の情報",
    //     "checkpoints": "利用可能な初期重み",
    //     "seed": "乱数の種(無ければnull)"
    //   },
    //   "戻り値": {"request": "対応済みの候補だけを持つ解決入力", "unsupportedRecipes": "未対応の学習Recipe(停止理由つき)"},
    //   "副作用": ["なし"],
    //   "エラー": {"InvalidOperationException": "計画の質感・戦略が登録簿に無い場合(SingingResolverBridgeの前提違反)"}
    // }
    public static SingingBridgeResult Prepare(
        SingingTrainingPlan plan, TexturePresetRegistry presets, TrainingStrategyRegistry strategies, TrainingMode mode,
        SpeakerDataInventory inventory, TrainingTextureRequest texture, HardwareInfo hardware,
        IReadOnlyList<ResolverCheckpoint> checkpoints, int? seed)
    {
        ArgumentNullException.ThrowIfNull(plan);
        var recipes = SingingRecipeResolver.ResolvePlan(plan, presets, strategies);
        var supported = new List<ResolverCandidate>();
        var unsupported = new List<SingingRecipe>();
        for (var i = 0; i < plan.Candidates.Count; i++)
        {
            var candidate = plan.Candidates[i];
            if (!recipes[i].Supported)
            {
                unsupported.Add(recipes[i]);
                continue;
            }
            supported.Add(new ResolverCandidate(
                "singing", candidate.Variant, candidate.Reference,
                [.. candidate.Stages.Select(stage => new ResolverStage(stage.StageId, stage.OperationId, stage.InputRoles))],
                candidate.Warnings));
        }
        var request = new ModeResolutionRequest(
            "singing", plan.SpeakerId, texture, inventory, mode, supported, hardware, checkpoints, seed);
        return new SingingBridgeResult(request, unsupported);
    }
}

using YourSinger.Data.Models;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// D-35 の plan_hash(解決済み学習計画の正規JSONのsha256)が、内容だけで決まることを確認する。
public sealed class TrainingPlanHashTests
{
    // {
    //   責務: [Plan: テスト用の解決済み計画を作る]
    //   引数: [strategy: 選んだ戦略ID, resolvedAt: 解決時刻, warnings: 警告, reason: 選択の理由]
    //   戻り値: [plan: 実行可能な計画]
    // }
    private static TrainingResolvedPlanRecord Plan(string strategy = "builtin.talk", DateTimeOffset? resolvedAt = null,
        string[]? warnings = null, string reason = "候補の順に検証しました。") => new()
        {
            ManifestHash = "m",
            InventoryRevision = "rev",
            Executable = true,
            StrategyId = strategy,
            StrategyVersion = "1",
            StrategyHash = "h",
            SelectionReason = reason,
            Warnings = [.. warnings ?? []],
            Stages = [new TrainingResolvedStageRecord { StageId = "s1", OperationId = "op", Mode = "fine_tune" }],
            ResolvedAt = resolvedAt ?? DateTimeOffset.UtcNow
        };

    // {
    //   責務: [PlanHash_IsLowerHex64_AndSameContentGivesSameHash: 同じ内容の計画は、小文字64桁hashになり、同じ値になることを確認する]
    // }
    [Fact]
    public void PlanHash_IsLowerHex64_AndSameContentGivesSameHash()
    {
        var hash = TrainingPlanHash.Compute(Plan());
        Assert.Matches("^[0-9a-f]{64}$", hash);
        Assert.Equal(hash, TrainingPlanHash.Compute(Plan()));
    }

    // {
    //   責務: [PlanHash_IgnoresResolvedAtAndTheStoredHashItself: 解決時刻と保存済みPlanHashが計算結果に影響しないことを確認する]
    // }
    [Fact]
    public void PlanHash_IgnoresResolvedAtAndTheStoredHashItself()
    {
        var first = Plan(resolvedAt: new DateTimeOffset(2026, 1, 1, 0, 0, 0, TimeSpan.Zero));
        var later = Plan(resolvedAt: new DateTimeOffset(2026, 6, 1, 0, 0, 0, TimeSpan.Zero));
        var hash = TrainingPlanHash.Compute(first);
        Assert.Equal(hash, TrainingPlanHash.Compute(later));
        // 保存済みの PlanHash を入れても結果は変わらない(自己参照にならない)。
        first.PlanHash = "stored";
        Assert.Equal(hash, TrainingPlanHash.Compute(first));
    }

    // {
    //   責務: [PlanHash_ChangesWhenThePlanContentChanges: 戦略・段階など計画の内容が変わると、hashも変わることを確認する]
    // }
    [Fact]
    public void PlanHash_ChangesWhenThePlanContentChanges()
    {
        var hash = TrainingPlanHash.Compute(Plan());
        Assert.NotEqual(hash, TrainingPlanHash.Compute(Plan("builtin.other")));

        var stageChanged = Plan();
        stageChanged.Stages[0] = new TrainingResolvedStageRecord { StageId = "s1", OperationId = "op", Mode = "from_scratch" };
        Assert.NotEqual(hash, TrainingPlanHash.Compute(stageChanged));
    }

    // {
    //   責務: [PlanHash_KeepsArrayOrder: 配列の順序が違うと別hashになることを確認する]
    // }
    [Fact]
    public void PlanHash_KeepsArrayOrder()
    {
        // 配列の順序は計画の意味を持つため、順序を入れ替えると別のhashになる。
        var a = Plan(warnings: ["first", "second"]);
        var b = Plan(warnings: ["second", "first"]);
        Assert.NotEqual(TrainingPlanHash.Compute(a), TrainingPlanHash.Compute(b));
    }

    // {
    //   責務: [PlanHash_IsStableForJapaneseText: 日本語を含む計画でも同じ内容は同じhashになることを確認する]
    // }
    [Fact]
    public void PlanHash_IsStableForJapaneseText()
    {
        var plan = Plan(reason: "日本語の理由");
        var first = TrainingPlanHash.Compute(plan);
        Assert.Equal(first, TrainingPlanHash.Compute(plan));
        Assert.NotEqual(first, TrainingPlanHash.Compute(Plan()));
    }
}

using YourSinger.Process.Processing.Talk;

namespace YourSinger.Process.Tests;

// 感情別スタイルの作成見込みの説明文を確認する。画面での表示は別(未確認)。
public sealed class EmotionStylePlanSummaryTests
{
    [Fact]
    public void Describe_ListsMakeableSkippedAndUnlabeled()
    {
        var plan = new EmotionStylePlan(
            [new("嬉しい", ["a", "b"], ["a.wav", "b.wav"])], [new("怒り", 1, "感情「怒り」の区間が1件で、必要な2件に足りません。")], 3);
        var text = EmotionStylePlanSummary.Describe(plan);
        Assert.Contains("作れる: 「嬉しい」(2区間)", text);
        Assert.Contains("作れない: 感情「怒り」", text);
        Assert.Contains("ラベルの無い発話区間: 3件(平常とは見なしません)", text);
    }

    [Fact]
    public void Describe_WithNothingLabeled_SaysSo()
    {
        var text = EmotionStylePlanSummary.Describe(new EmotionStylePlan([], [], 0));
        Assert.Contains("感情別スタイルは作れません", text);
    }
}

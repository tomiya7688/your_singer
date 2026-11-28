namespace YourSinger.Process.Processing.Talk;

// {
//   責務: [EmotionStylePlanSummary: 感情別スタイルの作成計画を、利用者向けの日本語の説明にする]
//   補足: [画面から切り離してテストできるようにした。ラベル無しは平常と見なさない旨を必ず添える。]
// }
public static class EmotionStylePlanSummary
{
    // {
    //   責務: [Describe: 作れる感情・作れない感情と理由・ラベル無しの件数を文章にする]
    //   引数: [plan: 感情別スタイルの作成計画]
    //   戻り値: [複数行の説明文]
    // }
    public static string Describe(EmotionStylePlan plan)
    {
        ArgumentNullException.ThrowIfNull(plan);
        var lines = new List<string>();
        if (plan.Styles.Count == 0 && plan.Skipped.Count == 0)
            lines.Add("感情ラベルの付いた発話区間がありません。感情別スタイルは作れません。");
        foreach (var style in plan.Styles)
            lines.Add($"作れる: 「{style.Emotion}」({style.SegmentIds.Count}区間)");
        foreach (var skip in plan.Skipped)
            lines.Add($"作れない: {skip.Reason}");
        lines.Add($"ラベルの無い発話区間: {plan.UnlabeledSegmentCount}件(平常とは見なしません)");
        return string.Join(Environment.NewLine, lines);
    }
}

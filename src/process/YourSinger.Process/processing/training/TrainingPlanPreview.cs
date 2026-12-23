using YourSinger.Data.Models;

namespace YourSinger.Process.Processing.Training;

// {
//   責務: [TrainingPlanPreview: 用途・質感・素材量・初期化モードから、推奨学習計画を日本語の行にする]
//   処理: [1: 素材量を MaterialAmountPresenter で3軸に分けて示す 2: 既存のトーク/歌唱プランナーに質感を渡して候補・不成立理由・警告を得る 3: 指定した初期化モードを添える]
//   補足: [判断はプランナーの結果をそのまま日本語にするだけで、新しい足りる/足りない判定や別方式への置換はしない。工程ごとの初期化方式は学習開始時の確認で確定する]
// }
public static class TrainingPlanPreview
{
    // {
    //   責務: [Describe: 1話者・1用途の推奨計画を日本語の行にする]
    //   引数: [planner: 計画の元になる登録簿一式, target: 用途, presetId/presetVersion: 選んだ質感(null は既定の自然), inventory: 素材量, mode: 手動の初期化モード]
    //   戻り値: [lines: 素材量・用途・質感・候補の工程・不成立の理由・警告・初期化モードの行]
    //   エラー: [質感が用途に未対応でも例外にせず、理由を行にする]
    // }
    public static IReadOnlyList<string> Describe(
        TrainingPlanContext context, TrainingTarget target, string? presetId, string? presetVersion,
        SpeakerDataInventory inventory, TrainingMode mode)
    {
        var lines = new List<string>(MaterialAmountPresenter.Describe(inventory));
        var preset = presetId ?? TrainingJobVocabulary.DefaultTexturePreset;
        // Preflight と同じく、短い名前は組み込みIDへ正規化する。
        if (!preset.Contains('.')) preset = "builtin." + preset;
        var label = target == TrainingTarget.Singing ? "歌唱" : "トーク";
        var entry = context.Presets.Find(preset, presetVersion);
        lines.Add($"{label}の質感: {entry?.Preset.DisplayNameJa ?? "登録にない質感"}" + (presetId is null ? "(指定なし・既定)" : ""));
        lines.Add($"初期化モード: {TrainingPlanSelection.ModeLabel(mode)}(工程ごとの初期化方式は学習開始時の確認で確定します)");
        try
        {
            if (target == TrainingTarget.Singing)
                AddSinging(lines, context.Singing.Plan(new SingingPlanRequest(inventory.SpeakerId, preset, presetVersion, inventory, [])));
            else
                AddTalk(lines, context.Talk.Plan(new TalkPlanRequest(inventory.SpeakerId, preset, presetVersion, inventory, [])));
        }
        catch (ArgumentException ex)
        {
            lines.Add("推奨計画を作れません: " + ex.Message);
        }
        return lines;
    }

    // {
    //   責務: [DescribeReferenceAudio: 任意の参考音声の選択状況を、計画表示の1行にする]
    //   引数: [path: 選んだ参考音声のパス(未選択は null か空)]
    //   戻り値: [line: 同じ話者の参考音声で、目標の表現の手本として使うこと、およびジョブへの保存が未接続であることを含む行]
    // }
    public static string DescribeReferenceAudio(string? path) =>
        string.IsNullOrWhiteSpace(path)
            ? "参考音声: 未選択(任意)"
            : $"参考音声: {Path.GetFileName(path)}(同じ話者の参考音声。目標の表現の手本として使う予定です。学習ジョブへの保存は未接続で、今回の学習には反映されません)";

    private static void AddTalk(List<string> lines, TalkTrainingPlan plan)
    {
        lines.Add(plan.HasCandidates ? "推奨する学習の流れ(先頭が第一候補)" : "成立する学習計画がありません。");
        foreach (var c in plan.Candidates)
            lines.Add($"  候補 {c.DisplayNameJa}: 工程 {string.Join(" → ", c.Stages.Select(x => x.StageId))}" + Warn(c.Warnings));
        AddRest(lines, plan.Rejected.Select(x => (x.StrategyId, x.Reasons)), plan.Warnings);
    }

    private static void AddSinging(List<string> lines, SingingTrainingPlan plan)
    {
        lines.Add(plan.HasCandidates ? "推奨する学習の流れ(先頭が第一候補)" : "成立する学習計画がありません。");
        foreach (var c in plan.Candidates)
        {
            var missing = c.MissingSubmodels.Count > 0 ? $" / 未提供の部品: {string.Join("、", c.MissingSubmodels)}" : "";
            lines.Add($"  候補 {c.DisplayNameJa}: 工程 {string.Join(" → ", c.Stages.Select(x => x.StageId))}{missing}" + Warn(c.Warnings));
        }
        AddRest(lines, plan.Rejected.Select(x => (x.StrategyId, x.Reasons)), plan.Warnings);
    }

    private static string Warn(IReadOnlyList<string> warnings) => warnings.Count == 0 ? "" : " / 注意: " + string.Join("、", warnings);

    private static void AddRest(List<string> lines, IEnumerable<(string Id, IReadOnlyList<string> Reasons)> rejected, IReadOnlyList<string> warnings)
    {
        lines.AddRange(rejected.Select(x => $"  不成立 {x.Id}: {string.Join("、", x.Reasons)}"));
        lines.AddRange(warnings.Select(x => "注意: " + x));
    }
}

using YourSinger.Data.Models;

namespace YourSinger.Process.Processing.Speaker;

// {
//   責務: [SpeakerManualOverridePolicy: 再解析の結果に、前回の手動の話者統合と区間除外を戻す]
//   処理: [除外区間を和集合で残す, 統合の対象区間を再解析後の割当で同じ話者にまとめる, 統合履歴を新しい話者IDへ写す]
//   副作用: [なし(引数の fresh を書き換えて返す。保存はしない)]
// }
public static class SpeakerManualOverridePolicy
{
    // {
    //   責務: [Apply: 前回の手動修正を新しい解析結果へ適用する]
    //   処理: [前回が無ければ fresh をそのまま返す, 除外区間を和集合で残す, 統合履歴を順に再適用する, 合計時間を区間長から再計算する]
    //   引数: [previous: 前回保存された解析結果(無ければnull), fresh: 今回の再解析結果]
    //   戻り値: [手動修正を反映した fresh]
    //   エラー: [なし。対応する区間が無い統合は黙って飛ばす(区間が消えた場合の安全側)]
    //   副作用: [fresh を書き換える]
    // }
    public static SpeakerAnalysisRecord Apply(SpeakerAnalysisRecord? previous, SpeakerAnalysisRecord fresh)
    {
        if (previous is null) return fresh;

        foreach (var segmentId in previous.ExcludedSegmentIds)
            fresh.ExcludedSegmentIds.Add(segmentId);

        foreach (var merge in previous.MergeHistory)
        {
            var group = GroupOf(previous, merge);
            var applied = ApplyMerge(fresh, group, merge.MergedAt);
            if (applied is not null) fresh.MergeHistory.Add(applied);
        }

        RecalculateTotals(fresh);
        return fresh;
    }

    // {
    //   責務: [GroupOf: 統合記録が指す区間の集合を求める]
    //   処理: [区間IDが保存されていればそれを使う。旧記録では前回の割当で統合先だった区間を使う]
    //   引数: [previous: 前回の解析結果, merge: 統合記録]
    //   戻り値: [区間IDの集合]
    //   副作用: [なし]
    // }
    private static HashSet<string> GroupOf(SpeakerAnalysisRecord previous, SpeakerMergeRecord merge)
    {
        if (merge.MergedSegmentIds.Count > 0)
            return merge.MergedSegmentIds.ToHashSet(StringComparer.Ordinal);
        return previous.Assignments
            .Where(x => x.SpeakerId == merge.TargetSpeakerId)
            .Select(x => x.SegmentId)
            .ToHashSet(StringComparer.Ordinal);
    }

    // {
    //   責務: [ApplyMerge: 同じ区間の集まりを、新しい解析で最も多い話者へまとめる]
    //   処理: [集合に属する割当の話者を数える, 最多の話者(同数なら話者IDの順)を統合先にする, 集合の割当を統合先へ移す, 残った元の話者を削除する]
    //   引数: [fresh: 今回の解析結果, group: 統合対象の区間ID集合, mergedAt: 元の統合時刻]
    //   戻り値: [作った統合記録。統合できる区間が無ければnull]
    //   副作用: [fresh の割当・話者一覧を書き換える]
    // }
    private static SpeakerMergeRecord? ApplyMerge(SpeakerAnalysisRecord fresh, HashSet<string> group, DateTimeOffset mergedAt)
    {
        var members = fresh.Assignments.Where(x => group.Contains(x.SegmentId)).ToArray();
        if (members.Length == 0) return null;

        var target = members
            .GroupBy(x => x.SpeakerId, StringComparer.Ordinal)
            .OrderByDescending(x => x.Count())
            .ThenBy(x => x.Key, StringComparer.Ordinal)
            .First().Key;
        var absorbed = members
            .Select(x => x.SpeakerId)
            .Where(x => x != target)
            .Distinct(StringComparer.Ordinal)
            .Order(StringComparer.Ordinal)
            .ToList();

        foreach (var assignment in members)
            assignment.SpeakerId = target;
        foreach (var speakerId in absorbed)
            fresh.Speakers.RemoveAll(x => x.SpeakerId == speakerId && !fresh.Assignments.Any(a => a.SpeakerId == speakerId));

        var speaker = fresh.Speakers.FirstOrDefault(x => x.SpeakerId == target);
        if (speaker is not null)
        {
            speaker.MergedFrom.AddRange(absorbed.Where(x => !speaker.MergedFrom.Contains(x, StringComparer.Ordinal)));
            speaker.MergedFrom.Sort(StringComparer.Ordinal);
        }

        return new SpeakerMergeRecord
        {
            TargetSpeakerId = target,
            SourceSpeakerIds = absorbed,
            MergedAt = mergedAt,
            MergedSegmentIds = members.Select(x => x.SegmentId).Distinct(StringComparer.Ordinal).Order(StringComparer.Ordinal).ToList()
        };
    }

    // {
    //   責務: [RecalculateTotals: 話者ごとの合計時間と使用可能時間を、割当の区間長から求め直す]
    //   処理: [割当の区間長を話者ごとに合計する, 除外区間を除いた分を使用可能時間にする]
    //   引数: [record: 更新する解析結果]
    //   戻り値: [なし]
    //   副作用: [record の話者の時間を書き換える]
    // }
    private static void RecalculateTotals(SpeakerAnalysisRecord record)
    {
        foreach (var speaker in record.Speakers)
        {
            var rows = record.Assignments.Where(x => x.SpeakerId == speaker.SpeakerId)
                .DistinctBy(x => x.SegmentId).ToArray();
            speaker.TotalDurationSec = rows.Sum(x => x.DurationSec);
            speaker.UsableDurationSec = rows.Where(x => !record.ExcludedSegmentIds.Contains(x.SegmentId))
                .Sum(x => x.DurationSec);
        }
    }
}

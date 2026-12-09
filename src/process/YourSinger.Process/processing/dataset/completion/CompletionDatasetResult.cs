using System.Text.Json;

namespace YourSinger.Process.Processing.Dataset.Completion;

// {
//   "責務": {"CompletionDatasetResult": "補完エンジン(build_completion_dataset)の結果を、C#の学習入力で使う形に保持する"},
//   "フィールド": {
//     "Enabled": "補完のON/OFF",
//     "InputFingerprint": "入力の指紋(ON/OFFで変わる)",
//     "DatasetFingerprint": "学習候補の指紋",
//     "Segments": "区間ごとの判定(状態・重み係数・使用可否)",
//     "TrainingSegmentIds": "学習候補として使う区間ID(昇順)",
//     "Skipped": "エンジンへ渡さなかった区間と理由"
//   },
//   "補足": "重み係数は0〜1の低減係数で、後段の品質重みに掛ける。"
// }
public sealed class CompletionDatasetResult
{
    public required bool Enabled { get; init; }
    public required string InputFingerprint { get; init; }
    public required string DatasetFingerprint { get; init; }
    public required IReadOnlyList<CompletionSegmentDecision> Segments { get; init; }
    public required IReadOnlyList<string> TrainingSegmentIds { get; init; }
    public required IReadOnlyList<CompletionSkippedSegment> Skipped { get; init; }
}

// {
//   "責務": {"CompletionSegmentDecision": "区間1件の補完エンジンによる判定を保持する"},
//   "フィールド": {
//     "SegmentId": "区間ID",
//     "State": "observed / weak_observed / corrected / estimated / rejected のいずれか",
//     "Method": "判定に使った方法",
//     "WeightFactor": "0〜1の低減係数",
//     "Usable": "学習候補として使えるか"
//   }
// }
public sealed class CompletionSegmentDecision
{
    public required string SegmentId { get; init; }
    public required string State { get; init; }
    public required string Method { get; init; }
    public required double WeightFactor { get; init; }
    public required bool Usable { get; init; }
}

// {
//   "責務": {"CompletionSkippedSegment": "エンジンへ渡さなかった区間と理由を保持する"},
//   "フィールド": {"SegmentId": "区間ID", "Reason": "speaker_unassigned / content_ambiguous"}
// }
public sealed record CompletionSkippedSegment(string SegmentId, string Reason);

// {
//   "責務": {"CompletionDatasetResultReader": "worker の応答JSONを検証しつつ CompletionDatasetResult に変換する"},
//   "処理": [
//     "必須の指紋と配列を確認する",
//     "区間の状態・重み係数を検証する",
//     "学習候補が使用可能な区間だけか確認する"
//   ],
//   "引数": {"element": "worker の result 部分"},
//   "戻り値": {"result": "検証済みの CompletionDatasetResult"},
//   "エラー": {"InvalidDataException": "応答の形式・値が不正な場合"}
// }
public static class CompletionDatasetResultReader
{
    private static readonly HashSet<string> States = new(StringComparer.Ordinal)
    {
        "observed", "weak_observed", "corrected", "estimated", "rejected"
    };

    public static CompletionDatasetResult Read(JsonElement element, IReadOnlyList<CompletionSkippedSegment> skipped)
    {
        if (element.ValueKind != JsonValueKind.Object)
            throw new InvalidDataException("補完結果がobjectではありません。");
        var enabled = RequiredBool(element, "enabled");
        var inputFingerprint = RequiredText(element, "input_fingerprint");
        var datasetFingerprint = RequiredText(element, "dataset_fingerprint");
        var segments = new List<CompletionSegmentDecision>();
        foreach (var item in RequiredArray(element, "segments"))
        {
            var state = RequiredText(item, "state");
            if (!States.Contains(state)) throw new InvalidDataException($"未知の区間状態です: {state}");
            var weight = RequiredNumber(item, "weight_factor");
            if (weight < 0 || weight > 1) throw new InvalidDataException("重み係数は0から1の範囲で指定してください。");
            segments.Add(new CompletionSegmentDecision
            {
                SegmentId = RequiredText(item, "segment_id"),
                State = state,
                Method = RequiredText(item, "method"),
                WeightFactor = weight,
                Usable = RequiredBool(item, "usable")
            });
        }
        var usableIds = segments.Where(x => x.Usable).Select(x => x.SegmentId).ToHashSet(StringComparer.Ordinal);
        var training = new List<string>();
        foreach (var item in RequiredArray(element, "training_items"))
        {
            var id = RequiredText(item, "segment_id");
            if (!usableIds.Contains(id)) throw new InvalidDataException($"使用不可の区間が学習候補にあります: {id}");
            training.Add(id);
        }
        return new CompletionDatasetResult
        {
            Enabled = enabled,
            InputFingerprint = inputFingerprint,
            DatasetFingerprint = datasetFingerprint,
            Segments = segments.OrderBy(x => x.SegmentId, StringComparer.Ordinal).ToList(),
            TrainingSegmentIds = training.OrderBy(x => x, StringComparer.Ordinal).ToList(),
            Skipped = skipped
        };
    }

    private static string RequiredText(JsonElement element, string name)
    {
        if (!element.TryGetProperty(name, out var value) || value.ValueKind != JsonValueKind.String || value.GetString() is not { Length: > 0 } text)
            throw new InvalidDataException($"補完結果の {name} が不正です。");
        return text;
    }

    private static bool RequiredBool(JsonElement element, string name)
    {
        if (!element.TryGetProperty(name, out var value) || value.ValueKind is not (JsonValueKind.True or JsonValueKind.False))
            throw new InvalidDataException($"補完結果の {name} が不正です。");
        return value.GetBoolean();
    }

    private static double RequiredNumber(JsonElement element, string name)
    {
        if (!element.TryGetProperty(name, out var value) || value.ValueKind != JsonValueKind.Number || !value.TryGetDouble(out var number) || !double.IsFinite(number))
            throw new InvalidDataException($"補完結果の {name} が不正です。");
        return number;
    }

    private static IEnumerable<JsonElement> RequiredArray(JsonElement element, string name)
    {
        if (!element.TryGetProperty(name, out var value) || value.ValueKind != JsonValueKind.Array)
            throw new InvalidDataException($"補完結果の {name} が配列ではありません。");
        return value.EnumerateArray();
    }
}

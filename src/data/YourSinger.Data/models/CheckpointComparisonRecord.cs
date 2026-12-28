using System.Text.Json.Serialization;

namespace YourSinger.Data.Models;

// {
//   責務: [CheckpointComparisonKey: 複数checkpointを比較するための同一条件キー]
//   フィールド: [EvalSetId: 評価集合ID, MetricSetVersion: 指標版の識別子, Target: 比較対象の識別子]
// }
public sealed class CheckpointComparisonKey
{
    [JsonPropertyName("eval_set_id")] public string EvalSetId { get; init; } = "";
    [JsonPropertyName("metric_set_version")] public string MetricSetVersion { get; init; } = "";
    [JsonPropertyName("target")] public string Target { get; init; } = "";
}

// {
//   責務: [CheckpointMetadataRef: 評価対象checkpointのファイル情報と改ざん検証用SHA-256]
// }
public sealed class CheckpointMetadataRef
{
    [JsonPropertyName("path")] public string? Path { get; init; }
    [JsonPropertyName("sha256")] public string? Sha256 { get; init; }
}

// {
//   責務: [CheckpointUtteranceMeasures: 1発話の測定値（未計測は null のまま保持し0/満点にしない）]
// }
public sealed class CheckpointUtteranceMeasures
{
    [JsonPropertyName("decodable")] public bool? Decodable { get; init; }
    [JsonPropertyName("nonfinite_samples")] public int? NonfiniteSamples { get; init; }
    [JsonPropertyName("duration_s")] public double? DurationSeconds { get; init; }
    [JsonPropertyName("rms_dbfs")] public double? RmsDbfs { get; init; }
    [JsonPropertyName("clip_rate")] public double? ClipRate { get; init; }
    [JsonPropertyName("mel_dtw_distance")] public double? MelDtwDistance { get; init; }
    [JsonPropertyName("duration_ratio")] public double? DurationRatio { get; init; }
}

// {
//   責務: [CheckpointUtteranceInput: 比較に使う1発話の入力文と測定結果]
// }
public sealed class CheckpointUtteranceInput
{
    [JsonPropertyName("index")] public int Index { get; init; }
    [JsonPropertyName("text")] public string Text { get; init; } = "";
    [JsonPropertyName("error")] public string? Error { get; init; }
    [JsonPropertyName("measures")] public CheckpointUtteranceMeasures Measures { get; init; } = new();
}

// {
//   責務: [CheckpointCandidateInput: 評価対象checkpoint候補1件の入力]
// }
public sealed class CheckpointCandidateInput
{
    [JsonPropertyName("name")] public string Name { get; init; } = "";
    [JsonPropertyName("key")] public CheckpointComparisonKey Key { get; init; } = new();
    [JsonPropertyName("load_error")] public string? LoadError { get; init; }
    [JsonPropertyName("checkpoint")] public CheckpointMetadataRef? Checkpoint { get; init; }
    [JsonPropertyName("utterances")] public List<CheckpointUtteranceInput> Utterances { get; init; } = [];
}

// {
//   責務: [CheckpointCandidateEvaluation: Python比較器が返した候補1件の評価結果]
// }
public sealed class CheckpointCandidateEvaluation
{
    [JsonPropertyName("name")] public string Name { get; init; } = "";
    [JsonPropertyName("status")] public string Status { get; init; } = "";
    [JsonPropertyName("score")] public double? Score { get; init; }
    [JsonPropertyName("reasons")] public List<string> Reasons { get; init; } = [];
    [JsonPropertyName("utterance_count")] public int UtteranceCount { get; init; }
    [JsonPropertyName("checkpoint")] public CheckpointMetadataRef? Checkpoint { get; init; }
    [JsonPropertyName("utterance_texts")] public List<string> UtteranceTexts { get; init; } = [];
}

// {
//   責務: [CheckpointUserSelection: 自動推薦とは別に保存されるユーザー選択とその根拠]
// }
public sealed class CheckpointUserSelection
{
    [JsonPropertyName("name")] public string Name { get; init; } = "";
    [JsonPropertyName("reason")] public string Reason { get; init; } = "";
    [JsonPropertyName("auto_recommendation")] public string? AutoRecommendation { get; init; }
}

// {
//   責務: [CheckpointComparisonRecord: checkpoint比較の完全な評価結果と根拠の永続化レコード]
// }
public sealed class CheckpointComparisonRecord
{
    [JsonPropertyName("metric_set_version")] public string MetricSetVersion { get; init; } = "";
    [JsonPropertyName("rule_version")] public string RuleVersion { get; init; } = "";
    [JsonPropertyName("expected_key")] public CheckpointComparisonKey ExpectedKey { get; init; } = new();
    [JsonPropertyName("tie_tolerance")] public double TieTolerance { get; init; }
    [JsonPropertyName("candidates")] public List<CheckpointCandidateEvaluation> Candidates { get; init; } = [];
    [JsonPropertyName("ranking")] public List<string> Ranking { get; init; } = [];
    [JsonPropertyName("selected")] public string? Selected { get; init; }
    [JsonPropertyName("decision")] public string Decision { get; init; } = "";
    [JsonPropertyName("decision_reason")] public string DecisionReason { get; init; } = "";
    [JsonPropertyName("gap")] public double? Gap { get; init; }
    [JsonPropertyName("user_selection")] public CheckpointUserSelection? UserSelection { get; init; }
}

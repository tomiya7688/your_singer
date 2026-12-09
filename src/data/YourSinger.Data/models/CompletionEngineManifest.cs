namespace YourSinger.Data.Models;

// Python worker の completion_engine.build_completion_dataset の結果を読む受け口（snake_case のJSON）。
// 値の意味と状態の優先順位は worker 側の定義が正であり、ここは形と語彙だけを表す。
public sealed class CompletionEngineManifest
{
    public bool Enabled { get; init; }
    public string EngineVersion { get; init; } = string.Empty;
    public string InputFingerprint { get; init; } = string.Empty;
    public string DatasetFingerprint { get; init; } = string.Empty;
    public List<CompletionSegmentRecord> Segments { get; init; } = [];
    public List<CompletionTrainingItem> TrainingItems { get; init; } = [];
    public List<CompletionRecordEntry> Estimates { get; init; } = [];
    public CompletionSummary Summary { get; init; } = new();
}

// {
//   責務: [CompletionSegmentRecord: 1区間の状態・重み・除外理由と、記録の配列を表す]
//   フィールド: [State: observed/weak_observed/estimated/corrected/rejected, WeightFactor: 0以上1以下の学習候補の重み係数]
// }
public sealed class CompletionSegmentRecord
{
    public string SegmentId { get; init; } = string.Empty;
    public string SpeakerId { get; init; } = string.Empty;
    public string Domain { get; init; } = string.Empty;
    public bool Generated { get; init; }
    public string State { get; init; } = string.Empty;
    public string Method { get; init; } = string.Empty;
    public string ApplicationStatus { get; init; } = string.Empty;
    public double WeightFactor { get; init; }
    public bool Usable { get; init; }
    public string? ExclusionReason { get; init; }
    public List<string> ReasonCodes { get; init; } = [];
    public List<CompletionRecordEntry> Records { get; init; } = [];
    public Dictionary<string, double?> Projected { get; init; } = [];
    public List<double>? SpeakerEmbedding { get; init; }
}

// {
//   責務: [CompletionRecordEntry: 補正・推定・除外の1件を、理由と値の対応付きで表す]
//   フィールド: [OriginalValue/CorrectedValue/EstimatedValue: 補正前後・推定値（無ければ null）, Confidence: 校正されていない参考スコア]
// }
public sealed class CompletionRecordEntry
{
    public string? SegmentId { get; init; }
    public string? SpeakerId { get; init; }
    public string? Phoneme { get; init; }
    public string State { get; init; } = string.Empty;
    public string Method { get; init; } = string.Empty;
    public string ApplicationStatus { get; init; } = string.Empty;
    public string Reason { get; init; } = string.Empty;
    public double? WeightFactor { get; init; }
    public double? OriginalValue { get; init; }
    public double? CorrectedValue { get; init; }
    public double? EstimatedValue { get; init; }
    public List<double>? ResultValues { get; init; }
    public CompletionScore? Confidence { get; init; }
    public int? SupportCount { get; init; }
}

// {
//   責務: [CompletionScore: 校正されていないスコアを、確率と名乗らない形で表す]
//   フィールド: [CalibrationStatus: 常に uncalibrated として扱う語彙]
// }
public sealed class CompletionScore
{
    public double? Value { get; init; }
    public string ScoreKind { get; init; } = string.Empty;
    public string CalibrationStatus { get; init; } = string.Empty;
}

// {
//   責務: [CompletionTrainingItem: 重み付き学習の候補として使える区間の1件を表す]
// }
public sealed class CompletionTrainingItem
{
    public string SegmentId { get; init; } = string.Empty;
    public string SpeakerId { get; init; } = string.Empty;
    public string Domain { get; init; } = string.Empty;
    public string State { get; init; } = string.Empty;
    public double WeightFactor { get; init; }
    public Dictionary<string, double?> Projected { get; init; } = [];
    public List<double>? SpeakerEmbedding { get; init; }
}

// {
//   責務: [CompletionSummary: 状態・除外理由・話者ごとの件数を表す]
// }
public sealed class CompletionSummary
{
    public Dictionary<string, int> States { get; init; } = [];
    public Dictionary<string, int> Exclusions { get; init; } = [];
    public Dictionary<string, CompletionSpeakerSummary> Speakers { get; init; } = [];
    public int EstimateCount { get; init; }
}

// {
//   責務: [CompletionSpeakerSummary: 話者ごとの使える区間数と、少量データかどうかを表す]
// }
public sealed class CompletionSpeakerSummary
{
    public int UsableSegments { get; init; }
    public string SampleStatus { get; init; } = string.Empty;
}

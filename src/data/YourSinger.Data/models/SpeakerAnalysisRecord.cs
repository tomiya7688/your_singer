namespace YourSinger.Data.Models;

// {
//   責務: [SpeakerAnalysisRecord: 話者解析の確定結果・レビュー候補・手動修正の履歴を1ファイルに保存する]
//   処理: [話者一覧・区間割当・統合履歴・除外区間・レビュー候補を保持する]
//   副作用: [なし(データ保持のみ)]
// }
public sealed class SpeakerAnalysisRecord
{
    public required string StageVersion { get; init; }
    public List<SpeakerRecord> Speakers { get; init; } = [];
    public List<SpeakerSegmentAssignment> Assignments { get; init; } = [];
    public List<SpeakerMergeRecord> MergeHistory { get; init; } = [];
    public HashSet<string> ExcludedSegmentIds { get; init; } = [];
    // 話者へ確定しなかった区間。低情報・二人の重なり疑い・僅差などの理由を持つ。旧schemaでは空。
    public List<SpeakerReviewCandidate> ReviewCandidates { get; init; } = [];
}

// {
//   責務: [SpeakerRecord: 話者1人分の表示名・代表区間・中心ベクトル・使用時間を保持する]
//   処理: [保存された値をそのまま保持する]
//   副作用: [なし]
// }
public sealed class SpeakerRecord
{
    public required string SpeakerId { get; init; }
    public required string DisplayName { get; set; }
    public List<string> RepresentativeSegmentIds { get; init; } = [];
    public double TotalDurationSec { get; set; }
    public double UsableDurationSec { get; set; }
    public List<double> EmbeddingCentroid { get; init; } = [];
    public List<string> MergedFrom { get; init; } = [];
    public bool UserSelected { get; set; }
}

// {
//   責務: [SpeakerSegmentAssignment: 区間をどの話者へ割り当てたかと、その値のスコアの意味を保持する]
//   処理: [score_kind と calibration_status は旧schemaの既定値(cos類似度のclamp・未校正)で補う]
//   フィールド: [Confidenceはcosのclampでありpublicな正解確率ではない / ClusterMarginは最近傍他話者との距離差(単一話者ならnull) / DurationSecは区間長]
//   副作用: [なし]
// }
public sealed class SpeakerSegmentAssignment
{
    public required string SegmentId { get; init; }
    public required string SpeakerId { get; set; }
    public double Confidence { get; set; }
    public string ScoreKind { get; init; } = "cosine_similarity_clamped";
    public string CalibrationStatus { get; init; } = "uncalibrated";
    public double? ClusterMargin { get; set; }
    public double DurationSec { get; set; }
    // 手動の同一話者指定で寄せた割り当てか。旧schemaではfalse。
    public bool UserSelected { get; set; }
    // encoder名ごとのscore。平均せず別々に残す。第2encoderが無い・旧schemaでは空。
    public Dictionary<string, double> ModelScores { get; init; } = [];
    // encoder間でscoreが大きく食い違った場合にtrue。旧schemaではfalse。
    public bool EncoderDisagreement { get; set; }
}

// {
//   責務: [SpeakerReviewCandidate: 話者へ確定しなかった区間と、レビューが必要な理由を保持する]
//   処理: [理由コードをそのまま保持する]
//   副作用: [なし]
// }
public sealed class SpeakerReviewCandidate
{
    public required string SegmentId { get; init; }
    public List<string> Reasons { get; init; } = [];
}

// {
//   責務: [SpeakerMergeRecord: 手動の話者統合を、統合された区間の一覧とともに保持する]
//   処理: [統合先・統合元・統合された区間IDを保持する。旧記録では区間IDが空]
//   副作用: [なし]
// }
public sealed class SpeakerMergeRecord
{
    public required string TargetSpeakerId { get; init; }
    public required List<string> SourceSpeakerIds { get; init; }
    public DateTimeOffset MergedAt { get; init; } = DateTimeOffset.UtcNow;
    // 統合の対象になった区間。再解析後も手動統合を同じ区間の集まりとして再現するために使う。
    public List<string> MergedSegmentIds { get; init; } = [];
    // 統合の種別(例: user_same_speaker)。旧記録では空。
    public string? Kind { get; init; }
}

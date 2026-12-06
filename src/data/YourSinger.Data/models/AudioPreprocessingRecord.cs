namespace YourSinger.Data.Models;

public sealed class AudioPreprocessingRecord
{
    public required string SourceId { get; init; }
    public required string StageVersion { get; init; }
    public required string RawAudioPath { get; init; }
    public string? SeparatedAudioPath { get; set; }
    public string? CleanedAudioPath { get; set; }
    public List<AudioSegmentRecord> Segments { get; init; } = [];
    public AudioQualityMetrics Quality { get; set; } = new();
    public List<ProcessingStageRecord> History { get; init; } = [];
    public string? ErrorMessage { get; set; }
    // 旧記録には無いため null を既定にし、読み込みを壊さない。
    public AudioDiagnosis? Diagnosis { get; set; }
    public AudioCandidatePlan? CandidatePlan { get; set; }
    // 旧記録と音声サンプルを得られなかった実行には無いため null を既定にし、読み込みを壊さない。
    public AudioWindowSegments? WindowSegments { get; set; }
}

// {
//   "責務": "AudioWindowSegments: 1.0秒窓の歌唱・音声判定と連続区間を保持する。閾値は暫定で未校正",
//   "フィールド": ["SchemaVersion: 記録形式の版", "Status: computed または unavailable", "ThresholdStatus: 閾値の状態(provisional_uncalibrated)", "Reason: 未取得の理由(computedではnull)", "WindowSeconds: 窓の長さ(秒)", "HopSeconds: 窓の移動幅(秒)", "WindowCount: 窓の総数", "AmbiguousFraction: 全窓のうちambiguousの割合", "Segments: 同じlabelが連続する区間", "Windows: 窓ごとの時刻・label・信頼度"]
// }
public sealed class AudioWindowSegments
{
    public int SchemaVersion { get; init; }
    public string Status { get; init; } = string.Empty;
    public string ThresholdStatus { get; init; } = string.Empty;
    public string? Reason { get; init; }
    public double WindowSeconds { get; init; }
    public double HopSeconds { get; init; }
    public int WindowCount { get; init; }
    public double AmbiguousFraction { get; init; }
    public List<AudioWindowSegment> Segments { get; init; } = [];
    public List<AudioWindowLabel> Windows { get; init; } = [];
}

// {
//   "責務": "AudioWindowSegment: 同じlabelが連続する区間の時刻・窓数・平均信頼度を保持する",
//   "フィールド": ["StartSec: 開始(秒)", "EndSec: 終了(秒)", "Label: singing/speech/ambiguous/silence", "WindowCount: 区間内の窓数", "MeanConfidence: 区間内の平均信頼度"]
// }
public sealed class AudioWindowSegment
{
    public double StartSec { get; init; }
    public double EndSec { get; init; }
    public string Label { get; init; } = string.Empty;
    public int WindowCount { get; init; }
    public double MeanConfidence { get; init; }
}

// {
//   "責務": "AudioWindowLabel: 1つの窓の時刻・判定・信頼度を保持する",
//   "フィールド": ["StartSec: 開始(秒)", "EndSec: 終了(秒)", "Label: singing/speech/ambiguous/silence", "Confidence: 信頼度(0から0.85)"]
// }
public sealed class AudioWindowLabel
{
    public double StartSec { get; init; }
    public double EndSec { get; init; }
    public string Label { get; init; } = string.Empty;
    public double Confidence { get; init; }
}

// {
//   "責務": "AudioDiagnosis: 原音の診断結果(素材の種類と測定値・理由)を保持する",
//   "フィールド": ["Kind: 判定種別", "DurationSec: 長さ(秒)", "SilenceRatio: 無音の割合", "TonalFraction: 調性のある有声フレームの割合", "Reasons: 判定理由"]
// }
public sealed class AudioDiagnosis
{
    public string Kind { get; init; } = string.Empty;
    public double DurationSec { get; init; }
    public double SilenceRatio { get; init; }
    public double TonalFraction { get; init; }
    public List<string> Reasons { get; init; } = [];
}

// {
//   "責務": "AudioCandidatePlan: 診断から決めた生成する音声候補の種類と理由を保持する",
//   "フィールド": ["Candidates: 候補種別の一覧", "Reason: 計画の理由(診断種別)", "OriginalKept: 原音を残したか"]
// }
public sealed class AudioCandidatePlan
{
    public List<string> Candidates { get; init; } = [];
    public string Reason { get; init; } = string.Empty;
    public bool OriginalKept { get; init; }
}

public sealed class AudioSegmentRecord
{
    public required string SegmentId { get; init; }
    public required double StartSec { get; init; }
    public required double EndSec { get; init; }
    public required string AudioPath { get; init; }
    public double VoicedProbability { get; init; }
    public double SilenceRatio { get; init; }
}

public sealed class AudioQualityMetrics
{
    public double Overall { get; set; }
    public double Noise { get; set; }
    public double MusicLeak { get; set; }
    public double Reverb { get; set; }
    public double Clipping { get; set; }
    public double Silence { get; set; }
}

public sealed class ProcessingStageRecord
{
    public required string Stage { get; init; }
    public required string Version { get; init; }
    public required DateTimeOffset CompletedAt { get; init; }
    public required string OutputPath { get; init; }
}

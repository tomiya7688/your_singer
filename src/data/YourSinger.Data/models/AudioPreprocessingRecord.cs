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

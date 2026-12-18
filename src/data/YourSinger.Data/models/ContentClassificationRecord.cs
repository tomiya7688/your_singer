namespace YourSinger.Data.Models;

public enum SegmentContentType
{
    Speech,
    Singing,
    Ambiguous
}

public sealed class ContentClassificationRecord
{
    public required string StageVersion { get; init; }
    public List<SegmentContentClassification> Classifications { get; init; } = [];
    public List<ContentClassificationOverride> Overrides { get; init; } = [];
}

public sealed class SegmentContentClassification
{
    public required string SegmentId { get; init; }
    public SegmentContentType ContentType { get; set; }
    public double Confidence { get; set; }
    public double SpeechScore { get; set; }
    public double SingingScore { get; set; }
    public bool UserOverridden { get; set; }

    // 区間内の混在検出と多特徴候補の結果。旧JSONでは null。ContentType は書き換えない。
    public MixedContentDetection? MixedDetection { get; set; }
}

public sealed class MixedContentDetection
{
    public int SchemaVersion { get; init; } = 1;
    public string Status { get; init; } = "unavailable";
    // speech / singing / ambiguous / mixed。mixed は SegmentContentType に無いため文字列で保持する。
    public string ReconciledType { get; init; } = "ambiguous";
    public string ScoreKind { get; init; } = "";
    public List<string> Reasons { get; init; } = [];
    public List<MixedContentRegion> Regions { get; init; } = [];
    public List<MixedContentCandidate> Candidates { get; init; } = [];
}

public sealed class MixedContentRegion
{
    public double StartSec { get; init; }
    public double EndSec { get; init; }
    public string Kind { get; init; } = "";
    public List<string> Transitions { get; init; } = [];
}

public sealed class MixedContentCandidate
{
    public string Label { get; init; } = "";
    public double Score { get; init; }
    public string ScoreKind { get; init; } = "";
}

public sealed class ContentClassificationOverride
{
    public required string SegmentId { get; init; }
    public required SegmentContentType OriginalType { get; init; }
    public required SegmentContentType NewType { get; init; }
    public DateTimeOffset ChangedAt { get; init; } = DateTimeOffset.UtcNow;
}

public sealed class UsageDatasetSelection
{
    public List<string> TalkSegmentIds { get; init; } = [];
    public List<string> SingingSegmentIds { get; init; } = [];
    public List<string> AmbiguousSegmentIds { get; init; } = [];
}

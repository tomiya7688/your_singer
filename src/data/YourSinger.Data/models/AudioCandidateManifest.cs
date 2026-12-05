namespace YourSinger.Data.Models;

// {
//   "責務": "AudioCandidateManifest: 1つの元音声と、そこから作った候補音声の来歴と時間対応を保持する",
//   "フィールド": ["SchemaVersion: 保存形式の版", "SourceId: 元素材ID", "SourceSha256: 基準音声のhash", "CanonicalAudio: 時刻の基準になる音声", "Candidates: 候補の一覧"]
// }
public sealed class AudioCandidateManifest
{
    public const string CurrentSchemaVersion = "1";

    public required string SchemaVersion { get; init; }
    public required string SourceId { get; init; }
    public required string SourceSha256 { get; init; }
    public required CanonicalAudio CanonicalAudio { get; init; }
    public List<AudioCandidate> Candidates { get; init; } = [];
}

// {
//   "責務": "CanonicalAudio: 全候補の時刻を戻す先の音声を表す",
//   "フィールド": ["Path: 作業領域からの相対パス", "SampleRate: 標本化周波数", "Frames: 1チャンネルあたりの標本数"]
// }
public sealed record CanonicalAudio(string Path, int SampleRate, long Frames);

// {
//   "責務": "TimeTransform: 基準標本位置 = OffsetSamples + 候補標本位置 × ScaleNum ÷ ScaleDen の対応を表す",
//   "フィールド": ["OffsetSamples: 候補の先頭に当たる基準標本位置", "ScaleNum: 比の分子", "ScaleDen: 比の分母"]
// }
public sealed record TimeTransform(long OffsetSamples, int ScaleNum, int ScaleDen);

// { "責務": "CandidateCoverage: 候補が親の全区間を持つか、明示した一部だけを持つかを区別する" }
public enum CandidateCoverage { Full, Slice }

// { "責務": "ModelRevisionStatus: モデル版を記録済み・旧記録で不明・モデル不使用に区別する" }
public enum ModelRevisionStatus { Recorded, LegacyUnknown, NotApplicable }

// { "責務": "CandidateStatus: 候補を利用できるかを表す" }
public enum CandidateStatus { Valid, Invalid }

// {
//   "責務": "AudioCandidate: 候補音声1件の生成条件、音声の実体、時間対応、検証結果を保持する",
//   "フィールド": ["CandidateId: 生成条件から決まるID", "ParentCandidateId: 親候補", "ParentAudioSha256: 生成時の親音声hash", "Method: 生成方法", "ModelId: モデル名", "ModelRevision: モデル版", "RevisionStatus: 版の記録状態", "SettingsSha256: 設定のhash", "AudioPath: 相対パス", "AudioSha256: 音声hash", "SampleRate: 標本化周波数", "Channels: チャンネル数", "Frames: 標本数", "TimeTransform: 時間対応", "Coverage: 範囲の扱い", "Status: 検証状態", "InvalidReasons: 無効理由"]
// }
public sealed record AudioCandidate
{
    public required string CandidateId { get; init; }
    public string? ParentCandidateId { get; init; }
    public string? ParentAudioSha256 { get; init; }
    public required string Method { get; init; }
    public string? ModelId { get; init; }
    public string? ModelRevision { get; init; }
    public required ModelRevisionStatus RevisionStatus { get; init; }
    public required string SettingsSha256 { get; init; }
    public required string AudioPath { get; init; }
    public required string AudioSha256 { get; init; }
    public required int SampleRate { get; init; }
    public required int Channels { get; init; }
    public required long Frames { get; init; }
    public required TimeTransform TimeTransform { get; init; }
    public CandidateCoverage Coverage { get; init; } = CandidateCoverage.Full;
    public CandidateStatus Status { get; init; } = CandidateStatus.Valid;
    public IReadOnlyList<string> InvalidReasons { get; init; } = [];
}

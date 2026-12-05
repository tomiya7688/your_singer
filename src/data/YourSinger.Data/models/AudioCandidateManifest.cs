namespace YourSinger.Data.Models;

// {
//   責務: [AudioCandidateManifest: 元音声から作った音声候補の来歴・時間軸・タスク別の選択を1ソースぶん保存する]
//   フィールド: [SchemaVersion: 保存形式の版, SourceId: 元素材ID, SourceSha256: 元音声のhash, CanonicalAudio: 時刻基準の音声, Candidates: 候補一覧, TaskDecisions: タスク別の選択結果]
//   処理: [JSON(snake_case)で読み書きする。保存前後の検証はAudioCandidateManifestServiceが行う]
//   補足: [旧プロジェクトにはこのファイルが無いため、無い場合は既存のAudioPreprocessingRecordだけで扱う]
// }
public sealed class AudioCandidateManifest
{
    public string SchemaVersion { get; init; } = "1";
    public required string SourceId { get; init; }
    public required string SourceSha256 { get; init; }
    public required AudioCanonicalAudio CanonicalAudio { get; init; }
    public List<AudioCandidate> Candidates { get; init; } = [];
    public Dictionary<string, AudioTaskDecision> TaskDecisions { get; init; } = [];
}

// {
//   責務: [AudioCanonicalAudio: 時刻の基準となる音声(元音声の位置を表す)]
//   フィールド: [Path: ワークスペース相対パス, SampleRate: 基準サンプルレート, StartSample: 基準の開始サンプル]
// }
public sealed class AudioCanonicalAudio
{
    public required string Path { get; init; }
    public required int SampleRate { get; init; }
    public long StartSample { get; init; }
}

// {
//   責務: [AudioCandidate: 元音声または派生音声の1候補。来歴と時間軸を持つ]
//   フィールド: [CandidateId: プロジェクト内で一意な候補ID, ParentCandidateId: 親候補, Method: 生成方法, ModelId/ModelRevision: 使用モデル, AudioPath: 音声のパス, AudioSha256: 音声のhash, SampleRate/ChannelLayout: 形式, TimeTransform: 基準時刻への変換, Metrics: 指標(未計測はnull), Status: valid|invalid, InvalidReason: 無効の理由(無効な場合のみ)]
// }
public sealed class AudioCandidate
{
    public required string CandidateId { get; init; }
    public string? ParentCandidateId { get; init; }
    public required string Method { get; init; }
    public string? ModelId { get; init; }
    public string? ModelRevision { get; init; }
    public required string AudioPath { get; init; }
    public required string AudioSha256 { get; init; }
    public required int SampleRate { get; init; }
    public string ChannelLayout { get; init; } = "mono";
    public AudioTimeTransform TimeTransform { get; init; } = new();
    public Dictionary<string, double?> Metrics { get; init; } = [];
    public string Status { get; set; } = "valid";
    // 無効と判定した理由。旧記録には無いため null を既定にする。
    public string? InvalidReason { get; set; }
}

// {
//   責務: [AudioTimeTransform: 候補のサンプル位置を基準音声の位置へ戻す線形変換]
//   フィールド: [OffsetSamples: 加算するサンプル数, ScaleNum/ScaleDen: 倍率の分数(基準レート÷候補レート)]
//   補足: [基準 = 候補 × ScaleNum ÷ ScaleDen + OffsetSamples。分母・分子は正の値のみ許す]
// }
public sealed class AudioTimeTransform
{
    public long OffsetSamples { get; init; }
    public long ScaleNum { get; init; } = 1;
    public long ScaleDen { get; init; } = 1;
}

// {
//   責務: [AudioTaskDecision: 用途(ASR・話者・F0・学習など)ごとに選んだ候補と理由]
//   フィールド: [CandidateId: 選んだ候補, Decision: supported|needs_comparison|unknown, Reasons: 理由(識別子), SecondBestCandidateId: 次点の候補(無ければnull), AlternativeCandidateIds: 比べた他の候補, RuleVersion: 採用条件の版]
//   補足: [比較の結果を読み直しても同じ判断を再現できるよう、次点・代替・規則版を保存する。旧記録にはこれらが無いため既定値を持つ]
// }
public sealed class AudioTaskDecision
{
    public required string CandidateId { get; init; }
    public required string Decision { get; init; }
    public List<string> Reasons { get; init; } = [];
    public string? SecondBestCandidateId { get; init; }
    public List<string> AlternativeCandidateIds { get; init; } = [];
    public string? RuleVersion { get; init; }
}

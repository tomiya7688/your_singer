namespace YourSinger.Process.Processing.Singing;

public enum DiffSingerSubmodelRequirement
{
    Required,
    Optional
}

// {
//   責務: [DiffSingerSubmodelSpecEntry: OpenUtau 0.1.565 基準における1サブモデルの必須/任意と根拠]
// }
public sealed record DiffSingerSubmodelSpecEntry(
    string SubmodelId,
    DiffSingerSubmodelRequirement Requirement,
    string RelativePath,
    string Reason);

// {
//   責務: [DiffSingerExportValidationReport: 声庫の構造化検証結果（必須欠損・任意未提供・互換段階・Vocoder SHA-256）]
// }
public sealed record DiffSingerExportValidationReport(
    IReadOnlyList<string> Errors,
    IReadOnlyList<string> ProvidedSubmodels,
    IReadOnlyList<string> MissingOptionalSubmodels,
    bool IsMinimalCompatible,
    bool IsFullCompatible,
    string CompositionLabel,
    string? VocoderSha256);

// {
//   責務: [DiffSingerSubmodelSpec: OpenUtau 0.1.565 基準のサブモデル仕様表（#97 / D-06）]
// }
public static class DiffSingerSubmodelSpec
{
    public const string ExpectedCharacterYamlVersion = "your_singer-v1";

    public static IReadOnlyList<DiffSingerSubmodelSpecEntry> Entries { get; } =
    [
        new("acoustic", DiffSingerSubmodelRequirement.Required, "acoustic.onnx", "音響モデル本体（OpenUtau歌唱生成に必須）"),
        new("dsdur", DiffSingerSubmodelRequirement.Required, "dsdur/dur.onnx", "Durationモデル（音素長予測に必須）"),
        new("dsvocoder", DiffSingerSubmodelRequirement.Required, "dsvocoder/vocoder.yaml", "Vocoder設定と重み（波形合成に必須）"),
        new("dspitch", DiffSingerSubmodelRequirement.Optional, "dspitch/pitch.onnx", "Pitchモデル（標準声庫は任意。未生成時は互換性未完成として明示）"),
        new("dsvariance", DiffSingerSubmodelRequirement.Optional, "dsvariance/variance.onnx", "Varianceモデル（感情・表現カーブ利用時は必須。未生成時は互換性未完成として明示）")
    ];
}

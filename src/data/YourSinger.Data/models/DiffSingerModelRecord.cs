using System.Text.Json.Serialization;

namespace YourSinger.Data.Models;

// { 責務: [DiffSingerDatasetRecord: 歌唱jobと入力項目の対応を保存する] }
public sealed class DiffSingerDatasetRecord
{
    public required string StageVersion { get; init; }
    public required string JobId { get; init; }
    public required string SpeakerId { get; init; }
    public required string DatasetFingerprint { get; init; }
    [JsonRequired]
    public bool AutoCorrectionEnabled { get; init; }
    // 区間Weight manifest(train_weights.json)のファイル名とSHA-256。この項目が無い旧データには null。
    public string? WeightManifestFile { get; init; }
    public string? WeightManifestSha256 { get; init; }
    public List<DiffSingerTrainingItem> Items { get; init; } = [];
}

// {
//   責務: [DiffSingerTrainingItem: 元音声内の実測音素境界と共通特徴量への参照を保存する]
//   フィールド: [
//     PhonemeStartsSec: 元音声内の開始秒,
//     PhonemeEndsSec: 元音声内の終了秒,
//     Index: 公式binarizationへ渡す0始まりの入力順(区間Weight manifestのDatasetIndexと突き合わせる),
//     SourceAudioSha256: 測定時の元音声hash(区間Weight manifestのSourceAudioSha256と照合する)
//   ]
// }
public sealed class DiffSingerTrainingItem
{
    public required string SegmentId { get; init; }
    // 公式binarization後も segment_id と対応付けるための0始まりの入力順。dataset.jsonの配列位置と一致する。
    public int Index { get; init; }
    // 測定時点の元音声hash(AlignmentMeasurement.AudioSha256)。音声範囲の切り出し元を追跡する。
    public string SourceAudioSha256 { get; init; } = "";
    public required string AudioPath { get; init; }
    public required string Transcript { get; init; }
    public List<string> Phonemes { get; init; } = [];
    public List<double> DurationsSec { get; init; } = [];
    public string AlignmentMethod { get; init; } = "";
    public AlignmentMeasurementReference? AlignmentMeasurement { get; init; }
    public List<double> PhonemeStartsSec { get; init; } = [];
    public List<double> PhonemeEndsSec { get; init; } = [];
    public required string F0FeaturePath { get; init; }
    public required string EnergyFeaturePath { get; init; }
    public double MeanF0Hz { get; init; }
    public double PitchReliability { get; init; }
}

public sealed class DiffSingerExportRequest
{
    public required string SingerName { get; init; }
    public required string SpeakerId { get; init; }
    public required string AcousticModelPath { get; init; }
    public required string DurationModelPath { get; init; }
    public required string DurationLinguisticModelPath { get; init; }
    public required string DurationDictionaryPath { get; init; }
    public string? PitchDirectory { get; init; }
    public string? VarianceDirectory { get; init; }
    // 感情カーブに対応する感情名。指定するときは VarianceDirectory が必須(emotion_presets.json として書き出す)。
    public IReadOnlyList<string>? EmotionPresets { get; init; }
    public required string VocoderDirectory { get; init; }
    public required IReadOnlyList<string> Phonemes { get; init; }
}

public sealed class DiffSingerExportResult
{
    public required string OutputDirectory { get; init; }
    public required string OpenUtauVersion { get; init; }
    public List<string> GeneratedFiles { get; init; } = [];
}

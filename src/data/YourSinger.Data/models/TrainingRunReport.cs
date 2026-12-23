namespace YourSinger.Data.Models;

// worker が実際に行った学習の記録(run_manifest.json の内容)。大きなバイナリは載せず、成果物は相対パスとsha256で表す。
public sealed class TrainingRunReport
{
    // 版2で observed_mode を追加した。版1(旧形式)の記録は新仕様の成功として読み替えない。
    public const string CurrentSchemaVersion = "2";

    public string? SchemaVersion { get; init; }
    public string? JobId { get; init; }
    // 要求された解決済みモード(fine_tune / from_scratch)。worker が勝手に変えていないことの確認に使う。
    public string? ResolvedMode { get; init; }
    // Trainerが実際に使ったモード。保存設定や初期化の実物から確認した値で、要求値の写しではない。null は未観測。
    public string? ObservedMode { get; init; }
    public int? Seed { get; init; }
    public int? TrainerExitCode { get; init; }
    // 実際に読み込んだ(または初期化した)重み。null は未観測で、指定どおりに初期化したとは主張できない。
    public TrainingInitialization? InitializationObserved { get; init; }
    // 観測の根拠。staged_before_launch は起動前に置いた重みのhash確認、loaded は Trainer が読み込んだことの確認。
    public string? InitializationEvidence { get; init; }
    // 重み付きサンプラーが実際に使われた記録。null は無効(旧形式の入力を含む)で、重み付き学習の成功としては扱わない。
    public TrainingWeightSamplingRecord? WeightSampling { get; init; }
    // 使った資源lockのrevision(lockファイル名とsha256)。null は未記録で、資源を特定できないため成功としては扱わない。
    public TrainingResourceRevision? ResourceRevision { get; init; }
    public List<TrainingRunArtifact> Artifacts { get; init; } = [];
}

// {
//   責務: [TrainingResourceRevision: worker が使った固定資源のrevision(lockファイルの名前と sha256)を表す]
//   フィールド: [Lock: lockファイル名, Sha256: lockファイルの小文字16進sha256]
// }
public sealed class TrainingResourceRevision
{
    public required string Lock { get; init; }
    public required string Sha256 { get; init; }
}

public sealed class TrainingWeightSamplingRecord
{
    public bool Applied { get; init; }
    public string? SamplerVersion { get; init; }
    public int? Seed { get; init; }
    public int ItemCount { get; init; }
    public double MinWeight { get; init; }
    public double MaxWeight { get; init; }
    public string? ManifestSha256 { get; init; }
    // 学習中にサンプラーが反復された回数(0 なら使われていない)。
    public int Iterations { get; init; }
    public int? LastEpoch { get; init; }
}

public sealed class TrainingRunArtifact
{
    public required string Kind { get; init; }
    // 学習出力ディレクトリからの相対パス。
    public required string Path { get; init; }
    public required string Sha256 { get; init; }
}

public static class TrainingInitializationEvidence
{
    public const string StagedBeforeLaunch = "staged_before_launch";
    public const string Loaded = "loaded";
}

public static class TrainingRunVerificationStatus
{
    // 指定(モード・seed・初期重み)と実行の記録が一致し、成果物のhashも一致した。
    public const string Verified = "verified";
    // 矛盾がある、または記録が欠けている。成功として扱わない。
    public const string Failed = "failed";
    // 矛盾はないが、初期重みの実読込が観測できていない。学習効果・指定どおりの初期化を確認済みとは表示しない。
    public const string Unverified = "unverified";
}

// 学習ジョブに残す実行記録。版(SchemaVersion)・観測モード・成果物のsha256を、照合の結果にかかわらず残す。
// 版が無い(null)保存データは旧形式で、新仕様の成功としては扱わない。
public sealed class TrainingRunVerificationRecord
{
    public required string Status { get; init; }
    public List<string> Problems { get; init; } = [];
    public DateTimeOffset VerifiedAt { get; init; } = DateTimeOffset.UtcNow;
    // 照合したworker記録の版。旧形式の保存データは null。
    public string? SchemaVersion { get; init; }
    public string? ObservedMode { get; init; }
    // workerが報告した成果物(相対パスとsha256)。報告が無ければ空。
    public List<TrainingRunArtifact> Artifacts { get; init; } = [];
}

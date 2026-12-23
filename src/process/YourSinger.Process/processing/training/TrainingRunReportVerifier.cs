using System.Security.Cryptography;
using System.Text.Json;
using System.Text.Json.Serialization;
using YourSinger.Data.Models;

namespace YourSinger.Process.Processing.Training;

// {
//   責務: [TrainingRunReportVerifier: worker の実行記録を、ジョブの解決済み計画と実ファイルに照合する]
//   補足: [
//     checkpoint が出来ていても、指定したモード・seed・初期重みと記録が違えば失敗にする。
//     記録が無い・旧形式(schema_version なし)の応答は、新仕様の成功に読み替えず失敗にする。
//     初期重みの実読込が観測できていない(null)場合は、矛盾がなくても Unverified にとどめる。
//   ]
// }
public static class TrainingRunReportVerifier
{
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        Converters = { new JsonStringEnumConverter(JsonNamingPolicy.SnakeCaseLower) }
    };

    // {
    //   責務: [Parse: worker 応答の run_report 要素を TrainingRunReport にする]
    //   戻り値: [report: 読み取った記録。要素が無い・形式不正なら null]
    // }
    public static TrainingRunReport? Parse(JsonElement? element)
    {
        if (element is not { ValueKind: JsonValueKind.Object } value) return null;
        try
        {
            return value.Deserialize<TrainingRunReport>(JsonOptions);
        }
        catch (JsonException)
        {
            return null;
        }
    }

    // {
    //   責務: [VerifyAndRecord: worker 応答の run_report をジョブに照合し、結果をジョブに残す。失敗は例外にする]
    //   エラー: [記録が計画と一致しない(Failed)とき InvalidOperationException。Unverified は例外にせず、ジョブに残す]
    // }
    public static void VerifyAndRecord(TrainingJobRecord job, JsonElement result, string outputDirectory)
    {
        var report = result.TryGetProperty("run_report", out var element) ? Parse(element) : null;
        job.RunVerification = Verify(job, report, outputDirectory);
        if (job.RunVerification.Status == TrainingRunVerificationStatus.Failed)
            throw new InvalidOperationException("学習の実行記録が計画と一致しません: " + string.Join(" / ", job.RunVerification.Problems));
    }

    // {
    //   責務: [Verify: 記録をジョブと出力先の実ファイルに照合し、結果を返す]
    //   引数: [job: 解決済み計画つきのジョブ, report: worker の記録(無ければnull), outputDirectory: 学習出力ディレクトリ]
    //   戻り値: [record: verified / failed / unverified と理由(日本語)]
    // }
    public static TrainingRunVerificationRecord Verify(TrainingJobRecord job, TrainingRunReport? report, string outputDirectory)
    {
        var problems = new List<string>();
        if (report is null || report.SchemaVersion != TrainingRunReport.CurrentSchemaVersion)
            return Failed(report,
                $"workerの実行記録がありません、または旧形式です(schema_version {TrainingRunReport.CurrentSchemaVersion} が必要)。新しい仕様の成功としては扱えません。");
        if (report.JobId != job.JobId) problems.Add("実行記録のジョブIDがジョブと一致しません。");
        if (report.TrainerExitCode != 0) problems.Add($"Trainerの終了コードが0ではありません: {report.TrainerExitCode?.ToString() ?? "未記録"}");
        if (job.Seed is { } seed && report.Seed != seed) problems.Add($"seedが指定と違います(指定 {seed}、記録 {report.Seed?.ToString() ?? "なし"})。");
        VerifyMode(job, report, problems);
        VerifyWeightSampling(job, report, outputDirectory, problems);
        VerifyArtifacts(report, outputDirectory, problems);
        VerifyResourceRevision(report, problems);
        if (problems.Count > 0) return Failed(report, [.. problems]);
        // 起動前に置いた重みのhash確認(staged)は、Trainerが実際に読み込んだこと(loaded)の確認ではない。
        var unverified = job.ResolvedPlan?.ResolvedTrainingMode is not null &&
            (report.InitializationObserved is null || report.InitializationEvidence != TrainingInitializationEvidence.Loaded);
        if (!unverified) return Record(report, TrainingRunVerificationStatus.Verified, []);
        string reason = report.InitializationObserved is null
            ? "初期重みの実際の読込が観測できていないため、指定どおりの初期化は確認できていません。"
            : "初期重みは起動前に置いた状態のhashまで確認しました。Trainerが実際に読み込んだことは未確認です。";
        return Record(report, TrainingRunVerificationStatus.Unverified, [reason]);
    }

    // {
    //   責務: [Record: 照合結果を実行記録にする。版・観測モード・報告された成果物のhashを残す]
    //   引数: [report: worker の記録(版・成果物の確認に使う), status: 照合の結果, problems: 理由(日本語)]
    // }
    private static TrainingRunVerificationRecord Record(TrainingRunReport? report, string status, IEnumerable<string> problems) => new()
    {
        Status = status,
        Problems = [.. problems],
        SchemaVersion = report?.SchemaVersion,
        ObservedMode = report?.ObservedMode,
        Artifacts = report is null ? [] : [.. report.Artifacts]
    };

    // 評価付きのジョブ(トークも歌唱も)では、重み付きサンプラーが学習中に実際に使われたことを要求する。
    // 無効・欠落を等重みの成功として扱わない。
    private static void VerifyWeightSampling(
        TrainingJobRecord job, TrainingRunReport report, string outputDirectory, List<string> problems)
    {
        if (job.InputFingerprint is null) return;
        var sampling = report.WeightSampling;
        if (sampling is not { Applied: true } || sampling.Iterations < 1 || string.IsNullOrEmpty(sampling.SamplerVersion))
        {
            problems.Add("重み付きサンプリングが学習中に使われた記録がありません(等重みの学習を成功にしません)。");
            return;
        }
        if (job.Seed is { } seed && sampling.Seed != seed)
            problems.Add($"サンプラーのseedが指定と違います(指定 {seed}、記録 {sampling.Seed?.ToString() ?? "なし"})。");
        VerifyWeightManifest(job, sampling.ManifestSha256, outputDirectory, problems);
    }

    // {
    //   責務: [VerifyWeightManifest: サンプラーが使った重み一覧が、このジョブの公開済みtrain_weights.jsonであることを確認する]
    //   処理: [1: 学習出力の親(ジョブの学習入力)にある重み一覧を一度だけ読む 2: 記録のhashと照合する 3: ジョブIDと入力fingerprintを照合する]
    //   引数: [job: ジョブ, recordedSha256: サンプラーが記録した重み一覧のhash, outputDirectory: 学習出力ディレクトリ, problems: 理由の追加先]
    //   戻り値: []
    //   副作用: [不一致の理由を problems へ追加する]
    // }
    private static void VerifyWeightManifest(
        TrainingJobRecord job, string? recordedSha256, string outputDirectory, List<string> problems)
    {
        var inputDirectory = Path.GetDirectoryName(Path.TrimEndingDirectorySeparator(Path.GetFullPath(outputDirectory)))!;
        var path = Path.Combine(inputDirectory, TrainingWeightManifest.FileName);
        if (!File.Exists(path))
        {
            problems.Add("ジョブの重み一覧(train_weights.json)がありません。");
            return;
        }
        var bytes = File.ReadAllBytes(path);
        if (!string.Equals(Convert.ToHexStringLower(SHA256.HashData(bytes)), recordedSha256, StringComparison.OrdinalIgnoreCase))
        {
            problems.Add("サンプラーが使った重み一覧のhashが、ジョブの重み一覧と一致しません。");
            return;
        }
        TrainingWeightManifest? manifest;
        try
        {
            manifest = JsonSerializer.Deserialize<TrainingWeightManifest>(bytes, JsonOptions);
        }
        catch (JsonException)
        {
            manifest = null;
        }
        if (manifest is null || manifest.JobId != job.JobId || manifest.InputFingerprint != job.InputFingerprint)
            problems.Add("重み一覧がこのジョブの学習入力のものではありません。");
    }

    private static void VerifyMode(TrainingJobRecord job, TrainingRunReport report, List<string> problems)
    {
        var planned = job.ResolvedPlan?.ResolvedTrainingMode;
        if (planned is null) return;
        if (report.ResolvedMode != planned)
            problems.Add($"学習モードが計画と違います(計画 {planned}、記録 {report.ResolvedMode ?? "なし"})。暗黙のfallbackは認めません。");
        // 実際に使われたモードは、要求値の写しではなく観測値で照合する。未記録は成功にしない。
        if (report.ObservedMode != planned)
            problems.Add($"実際の学習モードが計画と違います(計画 {planned}、観測 {report.ObservedMode ?? "未記録"})。");
        var observed = report.InitializationObserved;
        if (observed is null) return;
        if (planned == "from_scratch" && (observed.Type != TrainingJobVocabulary.RandomInitialization || observed.Components.Count > 0))
            problems.Add("from_scratch の計画なのに、初期重みを読み込んでいます。");
        if (planned == "fine_tune")
        {
            var expected = job.ResolvedPlan!.Stages.FirstOrDefault(x => x.Initialization is not null)?.Initialization?.Components ?? [];
            var expectedKeys = expected.Select(x => $"{x.Name}:{x.Sha256.ToLowerInvariant()}").Order(StringComparer.Ordinal);
            var actualKeys = observed.Components.Select(x => $"{x.Name}:{x.Sha256.ToLowerInvariant()}").Order(StringComparer.Ordinal);
            if (observed.Type != TrainingJobVocabulary.PretrainedCheckpoint || !expectedKeys.SequenceEqual(actualKeys))
                problems.Add("実際に読み込んだ初期重みが、計画の初期重み(名前とhash)と一致しません。");
        }
    }

    // {
    //   責務: [VerifyResourceRevision: 実行記録に使った資源revision(lockのsha256)が記録されているかを確認する]
    //   処理: [1: revisionの有無を確認する 2: lockファイル名と小文字16進sha256(64桁)であることを確認する]
    //   引数: [report: worker の記録, problems: 理由の追加先]
    //   戻り値: []
    //   副作用: [記録が無い・不正な場合は理由を problems へ追加する(資源を特定できない実行を成功にしない)]
    // }
    private static void VerifyResourceRevision(TrainingRunReport report, List<string> problems)
    {
        var revision = report.ResourceRevision;
        if (revision is null || string.IsNullOrEmpty(revision.Lock) ||
            revision.Sha256.Length != 64 || !revision.Sha256.All(Uri.IsHexDigit))
            problems.Add("使った資源revision(lockのsha256)が記録されていません。資源を特定できないため成功にしません。");
    }

    // {
    //   責務: [VerifyArtifacts: 成果物の一覧を出力先の実ファイルとsha256に照合する]
    //   引数: [report: worker の記録, outputDirectory: 学習出力ディレクトリ, problems: 理由の追加先]
    //   副作用: [不一致・欠損・不正パスの理由を problems へ追加する]
    // }
    private static void VerifyArtifacts(TrainingRunReport report, string outputDirectory, List<string> problems)
    {
        if (report.Artifacts.Count == 0)
        {
            problems.Add("成果物が記録されていません(空の成果物は成功にしません)。");
            return;
        }
        var root = Path.GetFullPath(outputDirectory);
        var prefix = root.EndsWith(Path.DirectorySeparatorChar) ? root : root + Path.DirectorySeparatorChar;
        foreach (var artifact in report.Artifacts)
        {
            if (Path.IsPathRooted(artifact.Path) || artifact.Path.Split('/', '\\').Contains(".."))
            {
                problems.Add($"成果物のパスが相対パスではありません: {artifact.Path}");
                continue;
            }
            var full = Path.GetFullPath(artifact.Path, root);
            if (!full.StartsWith(prefix, StringComparison.OrdinalIgnoreCase)) problems.Add($"成果物が出力先の外を指しています: {artifact.Path}");
            else if (!File.Exists(full) || new FileInfo(full).Length == 0) problems.Add($"成果物がありません、または空です: {artifact.Path}");
            else if (Convert.ToHexStringLower(SHA256.HashData(File.ReadAllBytes(full))) != artifact.Sha256.ToLowerInvariant())
                problems.Add($"成果物のhashが記録と一致しません: {artifact.Path}");
        }
    }

    private static TrainingRunVerificationRecord Failed(TrainingRunReport? report, params string[] problems) =>
        Record(report, TrainingRunVerificationStatus.Failed, problems);
}

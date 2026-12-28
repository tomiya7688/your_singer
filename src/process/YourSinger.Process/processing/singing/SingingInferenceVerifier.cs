using System.Security.Cryptography;
using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Talk;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Processing.Singing;

// {
//   責務: [SingingInferenceVerifier: 書き出し済みDiffSinger歌唱モデルを検査・実レンダリングし、内部推論とOpenUtau互換を独立状態で保存する]
//   フィールド: [workerClient: 推論要求を送るMLワーカー]
//   処理: [1: 必須サブモデル実在を検査する 2: DiffSingerExportValidatorで書き出し構成を検査する 3: 未学習フレーズをワーカーで推論・測定しWAVも検査する 4: external_compatibilityは独立のnot_runで保存する]
//   補足: [D-15に従い、内部推論がpassedでもOpenUtau実機確認なしにexternal_compatibilityをpassedにしない]
// }
public sealed class SingingInferenceVerifier(MlWorkerClient workerClient)
{
    private const string Command = "verify_singing_model";

    // {
    //   責務: [VerifyAsync: 1件の歌唱学習成功ジョブを検証し verification.json を保存する]
    //   引数: [workspace: 作業領域, job: 対象ジョブ, exportDirectory: 書き出し済み声庫フォルダ, trainerRoot: 同梱DiffSingerフォルダ, trainingLyrics: 学習歌詞(省略可)]
    //   戻り値: [record: 保存した検証記録]
    //   副作用: [training/verification/<job-id>/ に記録・ログ・試験音声を書く]
    //   エラー: [取消は not_run(cancelled) を保存してから OperationCanceledException を送出する]
    // }
    public async Task<TrainingVerificationRecord> VerifyAsync(
        ProjectWorkspace workspace,
        TrainingJobRecord job,
        string exportDirectory,
        string trainerRoot,
        IEnumerable<string>? trainingLyrics = null,
        CancellationToken cancellationToken = default)
    {
        var directory = TrainingVerificationStore.DirectoryOf(workspace, job.JobId)
            ?? throw new ArgumentException("ジョブ識別子が不正です。", nameof(job));
        var checkpoint = CheckRequiredModels(exportDirectory);
        var exportErrors = Directory.Exists(exportDirectory)
            ? new DiffSingerExportValidator().Validate(exportDirectory)
            : ["export_directory_missing"];
        var export = exportErrors.Count == 0 ? Stage("passed") : Stage("failed", [.. exportErrors]);
        var inputs = PlanInputs(trainingLyrics);
        var acousticPath = Path.Combine(exportDirectory, "acoustic.onnx");
        var sha256 = await HashAsync(acousticPath);
        var run = new InferenceRun(Stage("not_run", "prerequisite_failed"));
        var cancelled = false;
        var requested = false;

        if (checkpoint.State == "passed" && export.State == "passed")
        {
            try
            {
                cancellationToken.ThrowIfCancellationRequested();
                requested = inputs.Any(x => x.Used);
                run = requested
                    ? await InferAsync(directory, trainerRoot, exportDirectory, inputs, cancellationToken)
                    : new InferenceRun(Stage("not_run", "no_unseen_phrases"));
            }
            catch (OperationCanceledException)
            {
                cancelled = true;
                run = new InferenceRun(Stage("not_run", "cancelled"));
            }
        }

        if (run.Stage.State == "passed" && await HashAsync(acousticPath) != sha256)
            run = run with { Stage = Stage("failed", "weights_changed") };

        if (!requested)
            inputs = inputs.Select(x => NotRequested(x, run.Stage.Reasons.FirstOrDefault() ?? "not_requested")).ToList();

        var record = BuildRecord(job, exportDirectory, sha256, inputs, checkpoint, export, run);
        TrainingVerificationStore.Save(workspace, record);
        if (cancelled) throw new OperationCanceledException(cancellationToken);
        return record;
    }

    // {
    //   責務: [CheckRequiredModels: 歌唱モデル完成に必要なサブモデル(acoustic/duration/vocoder)の存在と非空を検査する]
    //   引数: [exportDirectory: 書き出し済み声庫フォルダ]
    //   戻り値: [stage: checkpoint工程の判定結果]
    // }
    private static VerificationStageRecord CheckRequiredModels(string exportDirectory)
    {
        var reasons = new List<string>();
        CheckFile(exportDirectory, "acoustic.onnx", "acoustic_missing", reasons);
        CheckFile(exportDirectory, Path.Combine("dsdur", "dur.onnx"), "duration_missing", reasons);
        CheckFile(exportDirectory, Path.Combine("dsdur", "linguistic.onnx"), "duration_linguistic_missing", reasons);
        CheckFile(exportDirectory, Path.Combine("dsvocoder", "vocoder.yaml"), "vocoder_missing", reasons);
        return reasons.Count == 0 ? Stage("passed") : Stage("failed", [.. reasons]);
    }

    private static void CheckFile(string root, string relative, string missingCode, List<string> reasons)
    {
        var path = Path.Combine(root, relative);
        if (!File.Exists(path) || new FileInfo(path).Length == 0)
            reasons.Add(missingCode);
    }

    private async Task<InferenceRun> InferAsync(
        string directory,
        string trainerRoot,
        string exportDirectory,
        List<VerificationTestInputRecord> inputs,
        CancellationToken cancellationToken)
    {
        var runName = $"run-{DateTimeOffset.UtcNow:yyyyMMddHHmmss}-{Guid.NewGuid().ToString("N")[..8]}";
        var output = Path.Combine(directory, runName);
        Directory.CreateDirectory(directory);
        var activeIds = inputs.Where(x => x.Used).Select(x => x.Id).ToHashSet(StringComparer.Ordinal);
        var phrases = SingingVerificationPlan.Phrases
            .Where(x => activeIds.Contains(x.Id))
            .Select(x => new
            {
                id = x.Id,
                lyrics = x.Lyrics,
                notes = x.Notes.Select(n => new { lyric = n.Lyric, midi = n.Midi, duration_sec = n.DurationSec }).ToArray()
            })
            .ToArray();
        try
        {
            var result = await workerClient.SendAsync(Command, new
            {
                trainer_root = trainerRoot,
                export_dir = exportDirectory,
                output_dir = output,
                phrases
            }, cancellationToken);
            return Judge(result, output, runName, inputs);
        }
        catch (Exception exception) when (exception is InvalidOperationException or InvalidDataException or IOException
            or JsonException or System.ComponentModel.Win32Exception or KeyNotFoundException)
        {
            return new InferenceRun(Stage("unavailable", "worker_error", exception.Message));
        }
    }

    private static InferenceRun Judge(
        JsonElement result,
        string output,
        string runName,
        List<VerificationTestInputRecord> inputs)
    {
        var status = Text(result, "status");
        var revision = Text(result, "target_revision");
        var log = File.Exists(Path.Combine(output, "inference.log")) ? $"{runName}/inference.log" : null;
        if (status == "runtime_unavailable")
            return new InferenceRun(Stage("unavailable", "runtime_unavailable", Text(result, "reason") ?? ""))
            { Revision = revision };
        if (status != "completed")
            return new InferenceRun(Stage("failed", "inference_failed", Text(result, "reason") ?? ""))
            { Revision = revision, LogPath = log };

        var reported = result.GetProperty("phrases").EnumerateArray()
            .ToDictionary(x => Text(x, "id") ?? "", x => Text(x, "error"));
        var reasons = new List<string>();
        var artifacts = new List<VerificationArtifactRecord>();
        var hashes = new HashSet<string>();

        foreach (var input in inputs.Where(x => x.Used))
        {
            if (!reported.TryGetValue(input.Id, out var error)) { reasons.Add($"{input.Id}:missing_audio"); continue; }
            if (error is not null) reasons.Add($"{input.Id}:{error}");
            var minSec = SingingVerificationPlan.Phrases.Single(x => x.Id == input.Id).MinDurationSec;
            var inspection = TalkSampleInspector.Inspect(Path.Combine(output, input.Id + ".wav"), minSec);
            if (inspection.Problem is not null) reasons.Add($"{input.Id}:{inspection.Problem}");
            if (inspection.Sha256 is null) continue;
            if (!hashes.Add(inspection.Sha256)) reasons.Add($"{input.Id}:duplicate_audio");
            var failed = error is not null || inspection.Problem is not null;
            artifacts.Add(new()
            {
                Kind = "sample_wav",
                Path = $"{runName}/{input.Id}.wav",
                AudioSha256 = inspection.Sha256,
                Label = failed ? $"{input.Text}(不合格)" : input.Text
            });
        }

        return new InferenceRun(reasons.Count == 0 ? Stage("passed") : Stage("failed", [.. reasons]))
        { Revision = revision, LogPath = log, Device = Text(result, "device"), Artifacts = artifacts };
    }

    private static List<VerificationTestInputRecord> PlanInputs(IEnumerable<string>? trainingLyrics)
    {
        var seenList = trainingLyrics?.ToArray() ?? [];
        return SingingVerificationPlan.Phrases.Select(phrase =>
        {
            var invalid = SingingVerificationPlan.ValidatePhrase(phrase);
            var reason = invalid ?? (SingingVerificationPlan.IsSeen(phrase.Lyrics, seenList) ? "used_in_training" : null);
            return new VerificationTestInputRecord { Id = phrase.Id, Text = phrase.Lyrics, Used = reason is null, Reason = reason };
        }).ToList();
    }

    private static VerificationTestInputRecord NotRequested(VerificationTestInputRecord input, string reason) =>
        input.Used ? new() { Id = input.Id, Text = input.Text, Used = false, Reason = reason } : input;

    private static async Task<string?> HashAsync(string path)
    {
        if (!File.Exists(path)) return null;
        await using var stream = File.OpenRead(path);
        return Convert.ToHexStringLower(await SHA256.HashDataAsync(stream));
    }

    private static TrainingVerificationRecord BuildRecord(
        TrainingJobRecord job,
        string exportDirectory,
        string? sha256,
        List<VerificationTestInputRecord> inputs,
        VerificationStageRecord checkpoint,
        VerificationStageRecord export,
        InferenceRun run) =>
        new()
        {
            SchemaVersion = TrainingVerificationRecord.SupportedSchemaVersion,
            JobId = job.JobId,
            DatasetFingerprint = job.DatasetFingerprint,
            CandidateCheckpointSha256 = sha256,
            Backend = "diffsinger",
            CompatibilityTarget = $"OpenUtau {DiffSingerExporter.TargetOpenUtauVersion}",
            TargetRevision = run.Revision,
            RunnerVersion = $"{SingingVerificationPlan.RunnerVersion}/{SingingVerificationPlan.PhraseSetVersion}",
            Timestamp = DateTimeOffset.UtcNow,
            StdoutLogPath = run.LogPath,
            Device = run.Device,
            TestInputs = inputs,
            Stages = new()
            {
                ["checkpoint"] = checkpoint,
                ["export"] = export,
                ["inference"] = run.Stage,
                // D-15: 内部レンダリング成功だけではOpenUtau互換成功とみなさず、独立した未実施状態で保存する。
                ["external_compatibility"] = Stage("not_run", "runner_unavailable"),
                ["quality"] = Stage("not_run", "metrics_unavailable")
            },
            Artifacts = run.Artifacts,
            CheckpointSelection = new()
            {
                State = "pending",
                Candidates = sha256 is null ? [] :
                    [new() { Id = Path.GetFileName(exportDirectory), Sha256 = sha256, Eligible = run.Stage.State == "passed" }]
            }
        };

    private static VerificationStageRecord Stage(string state, params string[] reasons) =>
        new() { State = state, Reasons = reasons.Where(x => x.Length > 0).ToList() };

    private static string? Text(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String ? value.GetString() : null;

    private sealed record InferenceRun(VerificationStageRecord Stage)
    {
        public string? Revision { get; init; }
        public string? LogPath { get; init; }
        public string? Device { get; init; }
        public List<VerificationArtifactRecord> Artifacts { get; init; } = [];
    }
}

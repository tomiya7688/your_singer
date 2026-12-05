using System.Security.Cryptography;
using System.Text.Json;
using System.Text.RegularExpressions;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Processing.Talk;

// {
//   責務: [TalkInferenceVerifier: 学習済みトークモデルを固定版runtimeで実際に読み上げさせ、結果を検証記録に残す]
//   フィールド: [workerClient: 推論要求を送るMLワーカー]
//   処理: [1: 重みと出力物を実ファイルで検査する 2: 学習に使っていない試験文を読み上げさせる 3: 保存されたWAVを自分で検査する 4: 工程別の状態を保存する]
//   補足: [ワーカーの成否報告だけでは合格にしない。実行環境が無い・測れない工程は passed にしない]
// }
public sealed partial class TalkInferenceVerifier(MlWorkerClient workerClient)
{
    private const string Command = "verify_talk_model";

    // {
    //   責務: [VerifyAsync: 1件の学習成功ジョブを検証して verification.json を保存する]
    //   引数: [workspace: 作業領域, job: 学習に成功したジョブ, modelName: 生成モデル名, trainerRoot: 同梱Trainerのフォルダ]
    //   戻り値: [record: 保存した検証記録]
    //   副作用: [training/verification/<job-id>/ に記録・ログ・試験音声を書く]
    //   エラー: [取消は not_run(cancelled)を保存してから OperationCanceledException を送出する。記録の保存失敗はそのまま送出する]
    // }
    public async Task<TrainingVerificationRecord> VerifyAsync(ProjectWorkspace workspace, TrainingJobRecord job,
        string modelName, string trainerRoot, CancellationToken cancellationToken = default)
    {
        var directory = TrainingVerificationStore.DirectoryOf(workspace, job.JobId)
            ?? throw new ArgumentException("ジョブ識別子が不正です。", nameof(job));
        var dataset = Path.Combine(workspace.RootPath, "training", "style-bert-vits2",
            TrainingInputDirectory.RequireComponent(job.JobId));
        var model = Path.Combine(dataset, "trainer", "model_assets", TrainingInputDirectory.RequireComponent(modelName));
        var weights = LatestWeights(model);
        var checkpoint = weights is null ? Stage("failed", "weights_missing")
            : TalkSampleInspector.IsSafetensors(weights) ? Stage("passed") : Stage("failed", "weights_invalid");
        var exportErrors = new StyleBertVits2ExportValidator().Validate(model);
        var export = exportErrors.Count == 0 ? Stage("passed") : Stage("failed", [.. exportErrors]);
        var inputs = await PlanInputsAsync(Path.Combine(dataset, "esd.list"));
        // 推論より前のhashを記録し、検証中に重みが差し替わった結果は合格にしない。
        var sha256 = await HashAsync(weights);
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
                    ? await InferAsync(directory, trainerRoot, model, weights!, inputs, cancellationToken)
                    : new InferenceRun(Stage("not_run", "no_unseen_sentences"));
            }
            catch (OperationCanceledException)
            {
                cancelled = true;
                run = new InferenceRun(Stage("not_run", "cancelled"));
            }
        }
        if (run.Stage.State == "passed" && await HashAsync(weights) != sha256)
            run = run with { Stage = Stage("failed", "weights_changed") };
        // ワーカーへ渡していない文は、使ったと記録しない。
        if (!requested) inputs = inputs.Select(x => NotRequested(x, run.Stage.Reasons[0])).ToList();
        var record = BuildRecord(job, weights, sha256, inputs, checkpoint, export, run);
        TrainingVerificationStore.Save(workspace, record);
        if (cancelled) throw new OperationCanceledException(cancellationToken);
        return record;
    }

    // {
    //   責務: [InferAsync: ワーカーへ読み上げを依頼し、結果を工程の状態にする]
    //   引数: [directory: 検証ディレクトリ, trainerRoot: 同梱Trainer, model: モデルフォルダ, weights: 検証する重み, inputs: 試験文]
    //   戻り値: [run: 推論工程の状態と試験音声。ワーカーを呼べない場合は unavailable]
    //   エラー: [取消は OperationCanceledException を送出する]
    // }
    private async Task<InferenceRun> InferAsync(string directory, string trainerRoot, string model, string weights,
        List<VerificationTestInputRecord> inputs, CancellationToken cancellationToken)
    {
        // 再検証で前の音声を上書きしないよう、実行ごとに新しいフォルダを使う。
        var runName = $"run-{DateTimeOffset.UtcNow:yyyyMMddHHmmss}-{Guid.NewGuid().ToString("N")[..8]}";
        var output = Path.Combine(directory, runName);
        Directory.CreateDirectory(directory);
        try
        {
            var result = await workerClient.SendAsync(Command, new
            {
                trainer_root = trainerRoot,
                model_dir = model,
                weights_path = weights,
                output_dir = output,
                sentences = inputs.Where(x => x.Used).Select(x => new { id = x.Id, text = x.Text }).ToArray()
            }, cancellationToken);
            return Judge(result, output, runName, inputs);
        }
        catch (Exception exception) when (exception is InvalidOperationException or InvalidDataException or IOException
            or JsonException or System.ComponentModel.Win32Exception or KeyNotFoundException)
        {
            return new InferenceRun(Stage("unavailable", "worker_error", exception.Message));
        }
    }

    // {
    //   責務: [Judge: ワーカーの報告と保存されたWAVから推論工程を判定する]
    //   処理: [1: 実行できたかを分ける 2: 依頼した全ての文のWAVを検査する 3: 別の文が同じ音声なら不合格にする]
    //   引数: [result: ワーカーの応答, output: 実行フォルダ, runName: その相対名, inputs: 試験文]
    //   戻り値: [run: 状態・理由・試験音声・実行情報]
    // }
    private static InferenceRun Judge(JsonElement result, string output, string runName,
        List<VerificationTestInputRecord> inputs)
    {
        var status = Text(result, "status");
        var revision = Text(result, "target_revision");
        var log = File.Exists(Path.Combine(output, "inference.log")) ? $"{runName}/inference.log" : null;
        if (status == "runtime_unavailable")
            return new InferenceRun(Stage("unavailable", "runtime_unavailable", Text(result, "reason") ?? ""));
        if (status != "completed")
            return new InferenceRun(Stage("failed", "inference_failed", Text(result, "reason") ?? ""))
            { Revision = revision, LogPath = log };

        var reported = result.GetProperty("sentences").EnumerateArray()
            .ToDictionary(x => Text(x, "id") ?? "", x => Text(x, "error"));
        var reasons = new List<string>();
        var artifacts = new List<VerificationArtifactRecord>();
        var hashes = new HashSet<string>();
        foreach (var input in inputs.Where(x => x.Used))
        {
            if (!reported.TryGetValue(input.Id, out var error)) { reasons.Add($"{input.Id}:missing_audio"); continue; }
            if (error is not null) { reasons.Add($"{input.Id}:synthesis_error"); continue; }
            var minimum = TalkVerificationPlan.Sentences.Single(x => x.Id == input.Id).MinDurationSec;
            var inspection = TalkSampleInspector.Inspect(Path.Combine(output, input.Id + ".wav"), minimum);
            if (inspection.Problem is not null) reasons.Add($"{input.Id}:{inspection.Problem}");
            if (inspection.Sha256 is null) continue;
            if (!hashes.Add(inspection.Sha256)) reasons.Add($"{input.Id}:duplicate_audio");
            // 不合格の音声も、原因を聞いて確かめられるように残す。
            artifacts.Add(new()
            {
                Kind = "sample_wav",
                Path = $"{runName}/{input.Id}.wav",
                AudioSha256 = inspection.Sha256,
                Label = inspection.Problem is null ? input.Text : $"{input.Text}(不合格)"
            });
        }
        return new InferenceRun(reasons.Count == 0 ? Stage("passed") : Stage("failed", [.. reasons]))
        { Revision = revision, LogPath = log, Device = Text(result, "device"), Artifacts = artifacts };
    }

    // { 責務: [PlanInputsAsync: 固定の試験文から、学習の書き起こしに含まれる文を除く] 引数: [list: esd.list のパス] 戻り値: [inputs: 使う文と除いた理由。書き起こしを読めなければ全て使わない] }
    private static async Task<List<VerificationTestInputRecord>> PlanInputsAsync(string list)
    {
        var transcripts = File.Exists(list)
            ? (await File.ReadAllLinesAsync(list)).Select(x => x.Split('|', 4)).Where(x => x.Length == 4).Select(x => x[3]).ToArray()
            : null;
        return TalkVerificationPlan.Sentences.Select(sentence =>
        {
            var reason = transcripts is null ? "transcripts_missing"
                : TalkVerificationPlan.IsSeen(sentence.Text, transcripts) ? "used_in_training" : null;
            return new VerificationTestInputRecord { Id = sentence.Id, Text = sentence.Text, Used = reason is null, Reason = reason };
        }).ToList();
    }

    // { "責務": "NotRequested: 推論へ渡さなかった試験文を、理由つきの未使用にする", "処理": ["使う予定の文だけ置き換える"], "引数": ["input: 試験文", "reason: 渡さなかった理由コード"], "戻り値": ["input: 記録する試験文"] }
    private static VerificationTestInputRecord NotRequested(VerificationTestInputRecord input, string reason) =>
        input.Used ? new() { Id = input.Id, Text = input.Text, Used = false, Reason = reason } : input;

    // { "責務": "HashAsync: 検証対象の重みのSHA-256を求める", "処理": ["ファイルを読んで小文字16進にする"], "引数": ["path: 重みの絶対パス"], "戻り値": ["sha256: 無ければ null"] }
    private static async Task<string?> HashAsync(string? path)
    {
        if (!File.Exists(path)) return null;
        await using var stream = File.OpenRead(path);
        return Convert.ToHexStringLower(await SHA256.HashDataAsync(stream));
    }

    // { "責務": "BuildRecord: 工程の判定と検証対象のhashを、保存する記録にまとめる", "処理": ["版・日時・工程・試験音声を記録へ詰める"], "引数": ["job: 対象ジョブ", "weights: 検証した重み", "sha256: 推論前の重みのhash", "inputs: 試験文", "checkpoint/export: 検査結果", "run: 推論の判定"], "戻り値": ["record: 検証記録"] }
    private static TrainingVerificationRecord BuildRecord(TrainingJobRecord job, string? weights, string? sha256,
        List<VerificationTestInputRecord> inputs, VerificationStageRecord checkpoint, VerificationStageRecord export,
        InferenceRun run) =>
        new()
        {
            SchemaVersion = TrainingVerificationRecord.SupportedSchemaVersion,
            JobId = job.JobId,
            DatasetFingerprint = job.DatasetFingerprint,
            CandidateCheckpointSha256 = sha256,
            Backend = "style-bert-vits2",
            CompatibilityTarget = "Style-Bert-VITS2 2.7.0",
            TargetRevision = run.Revision,
            RunnerVersion = $"{TalkVerificationPlan.RunnerVersion}/{TalkVerificationPlan.SentenceSetVersion}",
            Timestamp = DateTimeOffset.UtcNow,
            StdoutLogPath = run.LogPath,
            Device = run.Device,
            TestInputs = inputs,
            Stages = new()
            {
                ["checkpoint"] = checkpoint,
                ["export"] = export,
                ["inference"] = run.Stage,
                ["external_compatibility"] = Stage("not_run", "runner_unavailable"),
                ["quality"] = Stage("not_run", "metrics_unavailable")
            },
            Artifacts = run.Artifacts,
            CheckpointSelection = new()
            {
                State = "pending",
                Candidates = weights is null ? [] :
                    [new() { Id = Path.GetFileName(weights), Sha256 = sha256, Eligible = run.Stage.State == "passed" }]
            }
        };

    // { 責務: [LatestWeights: モデルフォルダから、学習ステップが最も進んだ重みを選ぶ] 引数: [model: モデルフォルダ] 戻り値: [path: 重みの絶対パス。無ければ null] }
    private static string? LatestWeights(string model) => !Directory.Exists(model) ? null
        : Directory.GetFiles(model, "*.safetensors", SearchOption.TopDirectoryOnly)
            .OrderByDescending(path => long.TryParse(StepPattern().Match(Path.GetFileName(path)).Groups[1].Value, out var step) ? step : -1)
            .ThenBy(path => path, StringComparer.OrdinalIgnoreCase)
            .FirstOrDefault();

    [GeneratedRegex(@"_s(\d+)\.safetensors$", RegexOptions.IgnoreCase)]
    private static partial Regex StepPattern();

    private static VerificationStageRecord Stage(string state, params string[] reasons) =>
        new() { State = state, Reasons = reasons.Where(x => x.Length > 0).ToList() };

    private static string? Text(JsonElement element, string name) =>
        element.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String ? value.GetString() : null;

    // { 責務: [InferenceRun: 推論工程の判定結果] フィールド: [Stage: 状態, Revision: 公式ソースの版, LogPath: ログの相対パス, Device: 装置, Artifacts: 試験音声] }
    private sealed record InferenceRun(VerificationStageRecord Stage)
    {
        public string? Revision { get; init; }
        public string? LogPath { get; init; }
        public string? Device { get; init; }
        public List<VerificationArtifactRecord> Artifacts { get; init; } = [];
    }
}

using System.Text.Encodings.Web;
using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Process.Processing.Ml.Bridge;

namespace YourSinger.Process.Processing.Training;

// {
//   責務: [CheckpointEvaluationService: 複数checkpointを実測指標で比較し、自動推薦・ユーザー選択・根拠を保存する]
//   フィールド: [workerClient: Python比較コマンド compare_checkpoints を呼ぶクライアント]
//   処理: [1: 候補と条件キーをワーカーへ送る 2: 比較結果を checkpoint-comparison.json へ保存する 3: verification.json の CheckpointSelection を更新する]
//   補足: [未計測は0にも満点にもせず保留する。選定前のcheckpointファイルは一切削除・変更しない。]
// }
public sealed class CheckpointEvaluationService(MlWorkerClient workerClient)
{
    public const string ComparisonFileName = "checkpoint-comparison.json";
    private const string Command = "compare_checkpoints";
    private static readonly JsonSerializerOptions JsonOptions = new()
    {
        WriteIndented = true,
        PropertyNameCaseInsensitive = false,
        Encoder = JavaScriptEncoder.UnsafeRelaxedJsonEscaping
    };

    // {
    //   責務: [EvaluateAsync: 複数checkpoint候補を比較し、比較記録と検証記録の両方へ保存する]
    //   引数: [workspace: 作業領域, jobId: ジョブID, expectedKey: 比較条件キー, candidates: 候補入力一覧]
    //   戻り値: [record: 評価・順位・選定結果の記録]
    // }
    public async Task<CheckpointComparisonRecord> EvaluateAsync(
        ProjectWorkspace workspace,
        string jobId,
        CheckpointComparisonKey expectedKey,
        IReadOnlyList<CheckpointCandidateInput> candidates,
        CancellationToken cancellationToken = default)
    {
        var dir = TrainingVerificationStore.DirectoryOf(workspace, jobId)
            ?? throw new ArgumentException("ジョブ識別子が不正です。", nameof(jobId));
        var payload = new { expected_key = expectedKey, candidates };
        var result = await workerClient.SendAsync(Command, payload, cancellationToken);
        var record = JsonSerializer.Deserialize<CheckpointComparisonRecord>(result.GetRawText(), JsonOptions)
            ?? throw new InvalidDataException("checkpoint比較結果を解析できません。");

        SaveComparisonRecord(dir, record);
        UpdateVerificationSelection(workspace, jobId, record);
        return record;
    }

    // {
    //   責務: [SelectByUserAsync: 適格な候補からユーザー選択を根拠付きで保存する（自動推薦値は保持する）]
    //   引数: [workspace: 作業領域, jobId: ジョブID, candidateName: 選ぶ候補名, reason: 選択理由]
    //   戻り値: [updated: ユーザー選択反映後の記録]
    //   エラー: [比較記録が無い・候補が不適格な場合は InvalidOperationException]
    // }
    public CheckpointComparisonRecord SelectByUser(
        ProjectWorkspace workspace,
        string jobId,
        string candidateName,
        string reason)
    {
        var dir = TrainingVerificationStore.DirectoryOf(workspace, jobId)
            ?? throw new ArgumentException("ジョブ識別子が不正です。", nameof(jobId));
        var path = Path.Combine(dir, ComparisonFileName);
        if (!File.Exists(path))
            throw new InvalidOperationException("checkpoint比較記録がありません。");

        var current = JsonSerializer.Deserialize<CheckpointComparisonRecord>(File.ReadAllText(path), JsonOptions)
            ?? throw new InvalidDataException("checkpoint比較記録を読み込めません。");
        var target = current.Candidates.FirstOrDefault(x => x.Name == candidateName)
            ?? throw new InvalidOperationException($"候補 '{candidateName}' が見つかりません。");
        if (target.Status != "eligible")
            throw new InvalidOperationException($"適格でない候補 '{candidateName}' (status={target.Status}) は選択できません。");

        var updated = new CheckpointComparisonRecord
        {
            MetricSetVersion = current.MetricSetVersion,
            RuleVersion = current.RuleVersion,
            ExpectedKey = current.ExpectedKey,
            TieTolerance = current.TieTolerance,
            Candidates = current.Candidates,
            Ranking = current.Ranking,
            Selected = current.Selected,
            Decision = current.Decision,
            DecisionReason = current.DecisionReason,
            Gap = current.Gap,
            UserSelection = new CheckpointUserSelection
            {
                Name = candidateName,
                Reason = reason,
                AutoRecommendation = current.Selected
            }
        };
        SaveComparisonRecord(dir, updated);
        UpdateVerificationSelection(workspace, jobId, updated);
        return updated;
    }

    // {
    //   責務: [ToVerificationSelection: 比較記録を verification.json の CheckpointSelectionRecord へ変換する]
    // }
    public static CheckpointSelectionRecord ToVerificationSelection(CheckpointComparisonRecord record)
    {
        var chosenId = record.UserSelection?.Name ?? record.Selected;
        var chosenReason = record.UserSelection is not null
            ? $"ユーザー選択: {record.UserSelection.Reason} (自動推薦: {record.Selected ?? "保留"})"
            : record.DecisionReason;
        var state = chosenId is not null ? "selected" : "pending";
        var candidates = record.Candidates.Select(c => new CheckpointCandidateRecord
        {
            Id = c.Name,
            Sha256 = c.Checkpoint?.Sha256,
            Eligible = c.Status == "eligible",
            Reason = c.Reasons.Count > 0 ? string.Join(" / ", c.Reasons)
                : c.Score.HasValue ? $"score={c.Score.Value:F4}" : null
        }).ToList();

        return new CheckpointSelectionRecord
        {
            State = state,
            SelectedId = chosenId,
            Reason = chosenReason,
            Candidates = candidates
        };
    }

    private static void SaveComparisonRecord(string dir, CheckpointComparisonRecord record)
    {
        Directory.CreateDirectory(dir);
        var path = Path.Combine(dir, ComparisonFileName);
        var temp = path + $".{Guid.NewGuid():N}.tmp";
        try
        {
            File.WriteAllText(temp, JsonSerializer.Serialize(record, JsonOptions));
            File.Move(temp, path, overwrite: true);
        }
        finally
        {
            if (File.Exists(temp)) File.Delete(temp);
        }
    }

    private static void UpdateVerificationSelection(ProjectWorkspace workspace, string jobId, CheckpointComparisonRecord record)
    {
        var load = TrainingVerificationStore.Load(workspace, jobId);
        if (load.Status != VerificationLoadStatus.Loaded || load.Record is null)
            return;

        var existing = load.Record;
        var updated = new TrainingVerificationRecord
        {
            SchemaVersion = existing.SchemaVersion,
            JobId = existing.JobId,
            DatasetFingerprint = existing.DatasetFingerprint,
            CandidateCheckpointSha256 = existing.CandidateCheckpointSha256,
            Backend = existing.Backend,
            CompatibilityTarget = existing.CompatibilityTarget,
            TargetRevision = existing.TargetRevision,
            RunnerVersion = existing.RunnerVersion,
            Timestamp = existing.Timestamp,
            StdoutLogPath = existing.StdoutLogPath,
            Device = existing.Device,
            TestInputs = existing.TestInputs,
            Stages = existing.Stages,
            Artifacts = existing.Artifacts,
            CheckpointSelection = ToVerificationSelection(record)
        };
        TrainingVerificationStore.Save(workspace, updated);
    }
}

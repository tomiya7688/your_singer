using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Data.Repositories;
using YourSinger.Process.Processing.Audio.Candidates;
using YourSinger.Process.Processing.Ml.Bridge;

namespace YourSinger.Process.Processing.Audio;

// {
//   "責務": "AudioPreprocessingService: 素材の前処理を実行または再利用し、成果物と候補の記録を保存する",
//   "フィールド": ["StageVersion: 前処理の版", "_worker: 音声処理worker", "_repository: 前処理記録の保存先", "_candidates: 候補の記録"]
// }
public sealed class AudioPreprocessingService
{
    public const string StageVersion = "v1-02.1";

    private readonly MlWorkerClient _worker;
    private readonly AudioPreprocessingRepository _repository;
    private readonly AudioCandidateRecorder _candidates = new();

    public AudioPreprocessingService(
        MlWorkerClient worker,
        AudioPreprocessingRepository repository)
    {
        _worker = worker;
        _repository = repository;
    }

    // {
    //   "責務": "ProcessAsync: 素材1件を前処理し、使える記録があれば再利用する",
    //   "処理": ["1: 抽出済み音声を確認する", "2: 同じ版の成功記録があり、記録した内容から変わっていなければ再利用する", "3: それ以外はworkerで処理する", "4: 候補の記録を作るか再検証する"],
    //   "引数": ["workspace: 作業領域", "source: 素材", "progress: 進捗の通知先", "cancellationToken: 中止指示"],
    //   "戻り値": ["record: 前処理の記録"],
    //   "エラー": ["抽出済み音声が無いか前処理に失敗した場合に失敗する。候補の記録だけの失敗は進捗の文言で知らせる"]
    // }
    public async Task<AudioPreprocessingRecord> ProcessAsync(
        ProjectWorkspace workspace,
        SourceRecord source,
        IProgress<AudioPreprocessingProgress>? progress = null,
        CancellationToken cancellationToken = default)
    {
        if (source.ExtractedAudioPath is null)
        {
            throw new InvalidOperationException(
                "抽出済み音声がありません。先にv1-01の入力処理を実行してください。");
        }

        var cached = await _repository.LoadAsync(
            workspace,
            source.SourceId,
            cancellationToken);

        if (cached is not null && IsReusable(workspace, cached))
        {
            var (cacheNote, stale) = await RecordCandidatesAsync(workspace, cached, false, null, cancellationToken);
            // 入力が無いと作り直せないため、その場合は成功記録を失わないよう再利用する。
            if (!stale || !File.Exists(Path.Combine(workspace.RootPath, source.ExtractedAudioPath)))
            {
                progress?.Report(new(source.SourceId, "cache", 1, "前処理済み成果物を再利用しました" + cacheNote));
                return cached;
            }
        }

        progress?.Report(new(source.SourceId, "preprocessing", 0.05, "音声前処理を開始します"));
        var (record, model, rawCleanupError) = await RunWorkerAsync(workspace, source, cancellationToken);
        var (note, _) = await RecordCandidatesAsync(workspace, record, true, model, cancellationToken);
        // 原音側の候補と失敗理由を記録してから、呼び出し元へ失敗を伝える。
        if (record.ErrorMessage is not null) throw new InvalidOperationException(record.ErrorMessage + note);
        if (rawCleanupError is not null) note += $"(原音の軽整音は作れませんでした: {rawCleanupError})";
        progress?.Report(new(source.SourceId, "completed", 1, "音声前処理が完了しました" + note));
        return record;
    }

    private static bool IsReusable(ProjectWorkspace workspace, AudioPreprocessingRecord cached) =>
        cached.StageVersion == StageVersion &&
        cached.ErrorMessage is null &&
        cached.CleanedAudioPath is not null &&
        File.Exists(Path.Combine(workspace.RootPath, cached.CleanedAudioPath));

    // {
    //   "責務": "RunWorkerAsync: workerで前処理し、成功または失敗の記録を保存する",
    //   "処理": ["1: workerへ依頼する", "2: 結果を保存する(分離以降の失敗は理由を持つ記録になる)", "3: workerが結果を返せない場合は理由を保存して送出する"],
    //   "引数": ["workspace: 作業領域", "source: 抽出済み音声を持つ素材", "cancellationToken: 中止指示"],
    //   "戻り値": ["record: 前処理の記録", "model: workerが報告した分離モデル", "rawCleanupError: 原音の軽整音の失敗理由。無ければ null"],
    //   "エラー": ["workerの失敗と結果の不正を送出する"]
    // }
    private async Task<(AudioPreprocessingRecord, SeparationModel?, string?)> RunWorkerAsync(
        ProjectWorkspace workspace, SourceRecord source, CancellationToken cancellationToken)
    {
        var rawPath = source.ExtractedAudioPath!;
        try
        {
            var result = await _worker.SendAsync(
                "preprocess_audio",
                new
                {
                    source_id = source.SourceId,
                    input_path = Path.Combine(workspace.RootPath, rawPath),
                    workspace_path = workspace.RootPath,
                    stage_version = StageVersion
                },
                cancellationToken);

            var record = ParseResult(result);
            await _repository.SaveAsync(workspace, record, cancellationToken);
            var rawCleanupError = result.TryGetProperty("raw_cleanup_error", out var value) &&
                value.ValueKind == JsonValueKind.String ? value.GetString() : null;
            return (record, ParseSeparationModel(result), rawCleanupError);
        }
        catch (Exception exception) when (exception is not OperationCanceledException)
        {
            var failed = new AudioPreprocessingRecord
            {
                SourceId = source.SourceId,
                StageVersion = StageVersion,
                RawAudioPath = rawPath,
                ErrorMessage = exception.Message
            };

            await _repository.SaveAsync(workspace, failed, cancellationToken);
            throw;
        }
    }

    // {
    //   "責務": "RecordCandidatesAsync: 候補の記録を更新し、利用者へ伝える注記と作り直しの要否を返す",
    //   "処理": ["1: 記録を作るか再検証する", "2: 有効な候補が無い成果物を数える", "3: 記録の失敗は前処理の結果を変えずに注記にする"],
    //   "引数": ["workspace: 作業領域", "record: 前処理の記録(失敗を含む)", "newOutputs: 成果物を作り直したか", "model: 分離モデル", "cancellationToken: 中止指示"],
    //   "戻り値": ["note: 問題が無ければ空文字", "stale: 記録した内容から成果物か入力が変わっていれば真。記録できない場合は偽"]
    // }
    private async Task<(string Note, bool Stale)> RecordCandidatesAsync(
        ProjectWorkspace workspace, AudioPreprocessingRecord record, bool newOutputs,
        SeparationModel? model, CancellationToken cancellationToken)
    {
        try
        {
            var manifest = await _candidates.RecordAsync(workspace, record, newOutputs, model, cancellationToken);
            var unusable = AudioCandidateRecorder.CountUnusable(manifest, record);
            var note = unusable == 0 ? string.Empty : $"(検証に通らない候補が{unusable}件あります)";
            return (note, AudioCandidateRecorder.IsStale(manifest, record));
        }
        catch (Exception exception) when (
            exception is IOException or UnauthorizedAccessException or InvalidDataException or ArgumentException)
        {
            return ($"(候補の記録を更新できませんでした: {exception.Message})", false);
        }
    }

    private static AudioPreprocessingRecord ParseResult(JsonElement result)
    {
        var record = JsonSerializer.Deserialize<AudioPreprocessingRecord>(
            result.GetRawText(),
            new JsonSerializerOptions
            {
                PropertyNameCaseInsensitive = true,
                PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower
            });

        return record ?? throw new InvalidDataException(
            "ML workerの前処理結果を読み取れませんでした。");
    }

    // {
    //   "責務": "ParseSeparationModel: worker結果の分離モデル情報を読む",
    //   "処理": ["1: 名前が文字列の場合だけ採用する", "2: 版が文字列でなければ不明にする"],
    //   "引数": ["result: workerの結果"],
    //   "戻り値": ["model: 報告が無ければ null"]
    // }
    private static SeparationModel? ParseSeparationModel(JsonElement result)
    {
        if (!result.TryGetProperty("separation_model", out var model) || model.ValueKind != JsonValueKind.Object ||
            Text(model, "model_id") is not { Length: > 0 } id) return null;
        return new SeparationModel(id, Text(model, "model_revision") is { Length: > 0 } revision ? revision : null);

        static string? Text(JsonElement element, string name) =>
            element.TryGetProperty(name, out var value) && value.ValueKind == JsonValueKind.String
                ? value.GetString()
                : null;
    }
}

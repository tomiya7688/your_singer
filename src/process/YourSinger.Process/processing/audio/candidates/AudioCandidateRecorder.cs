using System.Security.Cryptography;
using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Data.Repositories;

namespace YourSinger.Process.Processing.Audio.Candidates;

// {
//   "責務": "SeparationModel: workerが報告した歌声分離モデルの名前と版を保持する",
//   "フィールド": ["ModelId: モデル名", "ModelRevision: モデル版。取得できない場合は null"]
// }
public sealed record SeparationModel(string ModelId, string? ModelRevision);

// {
//   "責務": "AudioCandidateRecorder: 前処理の成果物から候補音声の記録を作り、検証結果を保存する",
//   "フィールド": ["RawCleanupStage: 原音の軽整音の段階名", "_repository: 記録の保存先", "_validator: 候補の検証"]
// }
public sealed class AudioCandidateRecorder
{
    private const string RawCleanupStage = "denoise_normalize_raw";

    private readonly AudioCandidateManifestRepository _repository = new();
    private readonly AudioCandidateValidator _validator = new();

    // {
    //   "責務": "RecordAsync: 候補の記録を作るか既存の記録を再検証して返す",
    //   "処理": ["1: 成果物が前回のままで記録がある場合は再検証だけする", "2: それ以外は成果物から候補を作り、以前の候補を残して統合する", "3: 検証結果を保存する"],
    //   "引数": ["workspace: 作業領域", "record: 成功した前処理の記録", "newOutputs: 今回workerが成果物を作り直したか", "model: 今回の分離モデル", "cancellationToken: 中止指示"],
    //   "戻り値": ["manifest: 検証結果を反映した記録"],
    //   "エラー": ["成果物がWAVとして読めない場合や記録が壊れている場合に失敗する"]
    // }
    public async Task<AudioCandidateManifest> RecordAsync(
        ProjectWorkspace workspace, AudioPreprocessingRecord record, bool newOutputs,
        SeparationModel? model, CancellationToken cancellationToken = default)
    {
        var manifest = newOutputs ? null : await _repository.LoadAsync(workspace, record.SourceId, cancellationToken);
        if (manifest is null)
        {
            var built = await BuildAsync(workspace, record, newOutputs ? model : null, cancellationToken);
            manifest = await _repository.UpdateAsync(workspace, record.SourceId, old => Merge(old, built), cancellationToken);
        }

        return await RevalidateAsync(workspace, manifest, cancellationToken);
    }

    // {
    //   "責務": "IsStale: 再利用しようとする成果物が、記録した内容から変わっているか判定する",
    //   "処理": ["1: 成果物ごとに最後に記録した候補を見る", "2: 基準音声か内容の不一致があれば古いとする"],
    //   "引数": ["manifest: 再検証した記録", "record: 前処理の記録"],
    //   "戻り値": ["stale: 作り直しが必要なら真"]
    // }
    public static bool IsStale(AudioCandidateManifest manifest, AudioPreprocessingRecord record) =>
        OutputCandidates(manifest, record).Any(x => x?.InvalidReasons.Any(ContentChanged.Contains) == true);

    // {
    //   "責務": "CountUnusable: 有効な候補が無い成果物を数える",
    //   "処理": ["1: 成果物ごとに最後に記録した候補の状態を見る"],
    //   "引数": ["manifest: 再検証した記録", "record: 前処理の記録"],
    //   "戻り値": ["count: 利用できない成果物の数"]
    // }
    public static int CountUnusable(AudioCandidateManifest manifest, AudioPreprocessingRecord record) =>
        OutputCandidates(manifest, record).Count(x => x?.Status != CandidateStatus.Valid);

    // 時間範囲などの不一致は作り直しても変わらないため、内容の変化だけを再実行の理由にする。
    private static readonly string[] ContentChanged = ["canonical_invalid", "hash_mismatch", "header_mismatch"];

    private static IEnumerable<AudioCandidate?> OutputCandidates(
        AudioCandidateManifest manifest, AudioPreprocessingRecord record) =>
        new[] { SeparationPath(record), record.CleanedAudioPath, OutputPath(record, RawCleanupStage) }
            .OfType<string>()
            .Select(path => manifest.Candidates.LastOrDefault(x => x.AudioPath == path.Replace('\\', '/')));

    // {
    //   "責務": "RevalidateAsync: 全候補を検証し、状態が変わった場合だけ保存する",
    //   "処理": ["1: 検証する", "2: IDと音声hashが一致する候補へ状態と理由を反映する"],
    //   "引数": ["workspace: 作業領域", "manifest: 読み込んだ記録", "cancellationToken: 中止指示"],
    //   "戻り値": ["manifest: 最新の記録"]
    // }
    private async Task<AudioCandidateManifest> RevalidateAsync(
        ProjectWorkspace workspace, AudioCandidateManifest manifest, CancellationToken cancellationToken)
    {
        var validated = await _validator.ValidateAsync(workspace, manifest, cancellationToken);
        if (validated.Zip(manifest.Candidates).All(x => SameState(x.First, x.Second))) return manifest;
        return await _repository.UpdateAsync(workspace, manifest.SourceId, current => WithCandidates(
            current ?? manifest, (current ?? manifest).Candidates.Select(candidate => validated.FirstOrDefault(x =>
                x.CandidateId == candidate.CandidateId && x.AudioSha256 == candidate.AudioSha256) is { } result
                ? candidate with { Status = result.Status, InvalidReasons = result.InvalidReasons }
                : candidate)), cancellationToken);
    }

    // {
    //   "責務": "BuildAsync: 抽出音声を基準にして、作れた成果物の候補を作る",
    //   "処理": ["1: 抽出音声を起点の候補にする", "2: 分離候補をその子に、整音候補を分離候補の子にする", "3: 原音の軽整音があれば起点の子にする"],
    //   "引数": ["workspace: 作業領域", "record: 前処理の記録", "model: 分離モデル。不明なら null", "cancellationToken: 中止指示"],
    //   "戻り値": ["manifest: 未保存の記録"],
    //   "エラー": ["成功記録に分離か整音の指定が無い場合や、音声がWAVとして読めない場合にInvalidDataExceptionを送出する"]
    // }
    private static async Task<AudioCandidateManifest> BuildAsync(
        ProjectWorkspace workspace, AudioPreprocessingRecord record, SeparationModel? model,
        CancellationToken cancellationToken)
    {
        var raw = await InspectAsync(workspace, record.RawAudioPath, "抽出音声", cancellationToken);
        // 抽出音声そのものも候補にし、加工した候補と比べて選べるようにする。
        var original = Create(record, "raw", "raw", raw, raw.Header.SampleRate) with { ParentAudioSha256 = raw.Sha256 };
        original = original with { CandidateId = AudioCandidateIdentity.CreateId(record.SourceId, raw.Sha256, original) };
        var candidates = new List<AudioCandidate> { original };

        // 失敗した前処理は作れた成果物だけを記録し、成功記録は分離と整音の両方を必須にする。
        var failed = record.ErrorMessage is not null;
        var separatedPath = SeparationPath(record);
        if (separatedPath is not null || !failed)
        {
            var separated = await InspectAsync(workspace, separatedPath, "分離音声", cancellationToken);
            var separation = Derive(record, raw, original, "separation", "vocal_separation", separated) with
            {
                // 旧記録は処理名しか残っていないため、版を推測で埋めない。
                ModelId = model?.ModelId ?? History(record, "separation"),
                ModelRevision = model?.ModelRevision,
                RevisionStatus = model?.ModelRevision is null ? ModelRevisionStatus.LegacyUnknown : ModelRevisionStatus.Recorded
            };
            separation = Identify(record, raw, separation);
            candidates.Add(separation);
            if (record.CleanedAudioPath is not null || !failed)
            {
                var cleaned = await InspectAsync(workspace, record.CleanedAudioPath, "整音音声", cancellationToken);
                candidates.Add(Identify(record, raw,
                    Derive(record, raw, separation, "denoise_normalize", "denoise_normalize", cleaned)));
            }
        }

        if (OutputPath(record, RawCleanupStage) is { } rawCleanupPath)
        {
            var cleaned = await InspectAsync(workspace, rawCleanupPath, "原音の軽整音", cancellationToken);
            candidates.Add(Identify(record, raw,
                Derive(record, raw, original, RawCleanupStage, "raw_denoise_normalize", cleaned)));
        }

        return new AudioCandidateManifest
        {
            SchemaVersion = AudioCandidateManifest.CurrentSchemaVersion,
            SourceId = record.SourceId,
            SourceSha256 = raw.Sha256,
            CanonicalAudio = new CanonicalAudio(raw.Path, raw.Header.SampleRate, raw.Header.Frames),
            Candidates = candidates
        };
    }

    // {
    //   "責務": "Derive: 親候補から作った候補の基本形を返す",
    //   "処理": ["1: 基本形へ親のIDと音声hashを設定する"],
    //   "引数": ["record: 前処理の記録", "raw: 基準音声", "parent: 親候補", "stage: 履歴の段階名", "method: 生成方法", "audio: 候補の音声"],
    //   "戻り値": ["candidate: IDを設定する前の候補"]
    // }
    private static AudioCandidate Derive(
        AudioPreprocessingRecord record, AudioFile raw, AudioCandidate parent, string stage, string method, AudioFile audio) =>
        Create(record, stage, method, audio, raw.Header.SampleRate) with
        {
            ParentCandidateId = parent.CandidateId,
            ParentAudioSha256 = parent.AudioSha256
        };

    private static AudioCandidate Identify(AudioPreprocessingRecord record, AudioFile raw, AudioCandidate candidate) =>
        candidate with { CandidateId = AudioCandidateIdentity.CreateId(record.SourceId, raw.Sha256, candidate) };

    // {
    //   "責務": "SeparationPath: 分離音声の場所を返す",
    //   "処理": ["1: 公開された指定を使う", "2: 失敗した記録では分離の履歴から探す"],
    //   "引数": ["record: 前処理の記録"],
    //   "戻り値": ["path: 分離していなければ null"]
    // }
    private static string? SeparationPath(AudioPreprocessingRecord record) =>
        record.SeparatedAudioPath ?? (record.ErrorMessage is null ? null : OutputPath(record, "separation"));

    private static string? OutputPath(AudioPreprocessingRecord record, string stage) =>
        record.History.LastOrDefault(x => x.Stage == stage)?.OutputPath;

    // {
    //   "責務": "Create: 音声の実体から、モデルを使わない全区間候補の基本形を作る",
    //   "処理": ["1: 前処理の版と段階名から設定hashを作る(抽出音声は前処理の版に依存させない)", "2: 周波数から時間対応を作る"],
    //   "引数": ["record: 前処理の記録", "stage: 履歴の段階名", "method: 生成方法", "audio: 候補の音声", "canonicalRate: 基準の標本化周波数"],
    //   "戻り値": ["candidate: IDと親を設定する前の候補"]
    // }
    private static AudioCandidate Create(
        AudioPreprocessingRecord record, string stage, string method, AudioFile audio, int canonicalRate)
    {
        string?[] settings = stage == "raw" ? [stage] : [record.StageVersion, stage, History(record, stage)];
        return new AudioCandidate
        {
            CandidateId = string.Empty,
            Method = method,
            RevisionStatus = ModelRevisionStatus.NotApplicable,
            SettingsSha256 = Convert.ToHexStringLower(SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(settings))),
            AudioPath = audio.Path,
            AudioSha256 = audio.Sha256,
            SampleRate = audio.Header.SampleRate,
            Channels = audio.Header.Channels,
            Frames = audio.Header.Frames,
            TimeTransform = AudioCandidateIdentity.CreateTransform(canonicalRate, audio.Header.SampleRate)
        };
    }

    // {
    //   "責務": "History: 前処理の履歴から段階の処理版を返す",
    //   "処理": ["1: 段階名が一致する最後の履歴を探す"],
    //   "引数": ["record: 前処理の記録", "stage: 段階名"],
    //   "戻り値": ["version: 処理版。履歴が無ければ null"]
    // }
    private static string? History(AudioPreprocessingRecord record, string stage) =>
        record.History.LastOrDefault(x => x.Stage == stage)?.Version;

    // {
    //   "責務": "InspectAsync: 作業領域内のWAVを読み、保存用の相対パス・形式・hashを返す",
    //   "処理": ["1: 区切りを / にそろえる", "2: 作業領域内か確認する", "3: ヘッダとhashを読む"],
    //   "引数": ["workspace: 作業領域", "relativePath: 記録の相対パス", "label: 失敗時の呼び名", "cancellationToken: 中止指示"],
    //   "戻り値": ["audio: 音声の情報"],
    //   "エラー": ["指定が無いか読めない場合にInvalidDataExceptionを送出する"]
    // }
    private static async Task<AudioFile> InspectAsync(
        ProjectWorkspace workspace, string? relativePath, string label, CancellationToken cancellationToken)
    {
        if (relativePath is null) throw new InvalidDataException($"{label}の指定がありません。");
        var portable = relativePath.Replace('\\', '/');
        var (path, pathReason) = WorkspacePathGuard.TryResolve(workspace, portable);
        if (path is null) throw new InvalidDataException($"{label}を利用できません: {pathReason}");
        var (header, headerReason) = WavHeader.TryRead(path);
        if (header is null) throw new InvalidDataException($"{label}を利用できません: {headerReason}");
        await using var stream = File.OpenRead(path);
        var hash = Convert.ToHexStringLower(await SHA256.HashDataAsync(stream, cancellationToken));
        return new AudioFile(portable, header, hash);
    }

    // {
    //   "責務": "Merge: 以前の候補を残したまま、今回の基準音声と候補へ更新する",
    //   "処理": ["1: 同じIDの候補は今回の内容に置き換える", "2: 他の候補は残し、検証で状態を決める"],
    //   "引数": ["old: 以前の記録", "built: 今回の記録"],
    //   "戻り値": ["manifest: 統合した記録"]
    // }
    private static AudioCandidateManifest Merge(AudioCandidateManifest? old, AudioCandidateManifest built) =>
        old is null ? built : WithCandidates(built, old.Candidates
            .Where(x => built.Candidates.All(y => y.CandidateId != x.CandidateId))
            .Concat(built.Candidates));

    private static AudioCandidateManifest WithCandidates(
        AudioCandidateManifest header, IEnumerable<AudioCandidate> candidates) => new()
        {
            SchemaVersion = header.SchemaVersion,
            SourceId = header.SourceId,
            SourceSha256 = header.SourceSha256,
            CanonicalAudio = header.CanonicalAudio,
            Candidates = candidates.ToList()
        };

    private static bool SameState(AudioCandidate left, AudioCandidate right) =>
        left.Status == right.Status && left.InvalidReasons.SequenceEqual(right.InvalidReasons);

    // { "責務": "AudioFile: 読み取った音声の相対パス・形式・hashを保持する", "フィールド": ["Path: 相対パス", "Header: WAVの形式", "Sha256: 内容のhash"] }
    private sealed record AudioFile(string Path, WavHeader Header, string Sha256);
}

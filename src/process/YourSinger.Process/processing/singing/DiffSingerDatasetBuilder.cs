using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Data.Repositories;
using YourSinger.Process.Processing.Dataset;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Processing.Singing;

// {
//   責務: [DiffSingerDatasetBuilder: 学習ジョブからDiffSinger用入力データを作成する]
//   フィールド: [datasetRepository: 共通音声データの読み込み]
//   処理: [1: jobのsegmentと特徴量を検証しdataset.jsonへ保存する]
// }
public sealed class DiffSingerDatasetBuilder(
    UniversalVoiceDatasetRepository datasetRepository, TrainingAssessmentRepository? assessmentRepository = null)
{
    public const string StageVersion = "v1-10.6-weight-manifest";
    public const string RequiredAlignmentMethod = UniversalVoiceSegment.RequiredSingingTrainingAlignmentMethod;

    // {
    //   責務: [BuildAsync: 歌唱学習jobからDiffSinger用datasetを生成する]
    //   処理: [
    //     1: jobとforced alignmentを検証する
    //     2: 音声・特徴量の入力ファイルを確認する
    //     3: 学習項目を組み立てdataset.jsonを保存する
    //   ]
    //   引数: [workspace: 作業領域, job: 歌唱学習対象と設定]
    //   戻り値: [record: 生成したDiffSinger用dataset]
    //   エラー: [job、alignment、入力ファイルが不正な場合に例外を送出する]
    // }
    public async Task<DiffSingerDatasetRecord> BuildAsync(ProjectWorkspace workspace, TrainingJobRecord job,
        CancellationToken cancellationToken = default)
    {
        if (job.Target != TrainingTarget.Singing)
            throw new InvalidOperationException("歌唱学習ジョブのみ歌唱用データを生成できます。");
        // 保存済みjobのsegmentを再解決し、計画後にalignmentが変わっていないか検証する。
        var resolved = await TrainingDatasetSnapshotService.ResolveJobAsync(datasetRepository, workspace, job, cancellationToken);
        // 推定時刻の素材が1件でも混ざるジョブは、評価の有無に関係なく拒否する(音素時刻が推定値の素材は学習に使えない)。
        var unaligned = resolved.FirstOrDefault(x => !x.HasValidSingingTrainingAlignment());
        if (unaligned is not null)
            throw new InvalidDataException(
                $"セグメント {unaligned.SegmentId} に検証済みの音素単位forced alignmentがありません。" +
                "音素時刻が推定値の素材はDiffSinger学習に使用できません。");
        var assessment = await (assessmentRepository ?? new TrainingAssessmentRepository())
            .LoadAsync(workspace, job.JobId, cancellationToken);
        // 評価でeligibleな区間だけを学習に使う。needs_review・excludedは素材を消さずに学習へ流さず、manifestのskippedに理由を残す。
        var (manifest, usedIds) = TrainingWeightManifestService.Build(job, assessment,
            resolved.Select(x => x.SegmentId).ToArray(), id => TrainingInputDirectory.RequireComponent(id) + ".wav");
        var used = usedIds.ToHashSet(StringComparer.Ordinal);
        var selected = resolved.Where(x => used.Contains(x.SegmentId)).ToArray();
        // { 処理: [計画後の外部ファイル変更をhash・音素・音声の照合で拒否する] }
        foreach (var segment in selected)
            await MfaMeasurementValidator.ValidateFeatureAsync(workspace, segment, cancellationToken);
        string RequireInput(string relative)
        {
            // workspace相対パスを絶対化してから存在確認し、保存するrecordには解決済みパスを含める。
            if (string.IsNullOrWhiteSpace(relative)) throw new InvalidDataException("歌唱学習の入力パスが空です。");
            var path = Path.GetFullPath(relative, workspace.RootPath);
            if (!File.Exists(path)) throw new FileNotFoundException("歌唱学習の入力ファイルがありません。", path);
            return path;
        }
        var items = selected.Select((x, index) => new DiffSingerTrainingItem
        {
            SegmentId = x.SegmentId,
            Index = index,
            SourceAudioSha256 = x.AlignmentMeasurement?.AudioSha256
                ?? throw new InvalidDataException($"セグメント {x.SegmentId} に測定時の元音声hashがありません。"),
            AudioPath = RequireInput(x.AudioPath),
            Transcript = x.Transcript,
            Phonemes = x.Phonemes.Select(p => p.Phoneme).ToList(),
            DurationsSec = x.Phonemes.Select(p => Math.Max(0, p.EndSec - p.StartSec)).ToList(),
            AlignmentMethod = x.AlignmentMethod,
            AlignmentMeasurement = x.AlignmentMeasurement,
            PhonemeStartsSec = x.Phonemes.Select(p => p.StartSec).ToList(),
            PhonemeEndsSec = x.Phonemes.Select(p => p.EndSec).ToList(),
            F0FeaturePath = RequireInput(x.F0FeaturePath),
            EnergyFeaturePath = RequireInput(x.EnergyFeaturePath),
            MeanF0Hz = x.MeanF0Hz,
            PitchReliability = x.PitchReliability
        }).ToList();
        var root = Path.Combine(workspace.RootPath, "training", "diffsinger", TrainingInputDirectory.RequireComponent(job.JobId));
        // 学習itemの入力順と元音声hashをmanifestへ書き込み、保存前に1対1の対応を検証する。
        var linked = LinkManifest(manifest, items);
        VerifyWeightLinks(linked, items);
        return await TrainingInputDirectory.BuildAsync(root, async staging =>
        {
            // 重みは公式のdataset形式を変えず、別ファイルで学習itemと1対1に持つ。
            var manifestHash = await TrainingWeightManifestService.WriteAsync(
                Path.Combine(staging, TrainingWeightManifest.FileName), linked, cancellationToken);
            var record = new DiffSingerDatasetRecord
            {
                StageVersion = StageVersion,
                JobId = job.JobId,
                SpeakerId = job.SpeakerId,
                DatasetFingerprint = job.DatasetFingerprint,
                AutoCorrectionEnabled = job.AutoCorrectionEnabled,
                WeightManifestFile = TrainingWeightManifest.FileName,
                WeightManifestSha256 = manifestHash,
                Items = items
            };
            await using var stream = File.Create(Path.Combine(staging, "dataset.json"));
            using var limited = new LimitedWriteStream(stream, MfaMeasurementFiles.MaxSingingDatasetBytes);
            await JsonSerializer.SerializeAsync(limited, record,
                new JsonSerializerOptions { WriteIndented = true, PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower }, cancellationToken);
            return record;
        }, cancellationToken);
    }

    // {
    //   責務: [LinkManifest: 学習itemの入力位置と元音声hashを、同じsegment_idのmanifest itemへ書き込む]
    //   処理: [
    //     1: segment_idから学習itemを引けるようにする
    //     2: 各manifest itemに位置・元音声hashを付けた新しいmanifestを作る
    //   ]
    //   引数: [manifest: 評価から作った区間Weight manifest, items: 公式binarization入力の順に並んだ学習item]
    //   戻り値: [linked: 位置と元音声hashを持つ区間Weight manifest]
    //   エラー: [学習itemに無いsegment_idや重複したsegment_idがあるとき InvalidDataException]
    // }
    internal static TrainingWeightManifest LinkManifest(TrainingWeightManifest manifest, IReadOnlyList<DiffSingerTrainingItem> items)
    {
        var byId = new Dictionary<string, DiffSingerTrainingItem>(StringComparer.Ordinal);
        foreach (var item in items)
        {
            if (!byId.TryAdd(item.SegmentId, item))
                throw new InvalidDataException($"学習itemのsegment_idが重複しています: {item.SegmentId}");
        }
        var linkedItems = manifest.Items.Select(weight =>
        {
            if (!byId.TryGetValue(weight.SegmentId, out var item))
                throw new InvalidDataException($"重み {weight.SegmentId} に対応する学習itemがありません。");
            return new TrainingWeightManifestItem
            {
                SegmentId = weight.SegmentId,
                AudioFilename = weight.AudioFilename,
                TrainingWeight = weight.TrainingWeight,
                DatasetIndex = item.Index,
                SourceAudioSha256 = item.SourceAudioSha256
            };
        }).ToList();
        return new TrainingWeightManifest
        {
            SchemaVersion = manifest.SchemaVersion,
            JobId = manifest.JobId,
            PolicyVersion = manifest.PolicyVersion,
            InputFingerprint = manifest.InputFingerprint,
            Items = linkedItems,
            Skipped = manifest.Skipped
        };
    }

    // {
    //   責務: [VerifyWeightLinks: 区間Weight manifestと公式binarization入力のitemが1対1で対応することを確認する]
    //   処理: [
    //     1: manifestの重み範囲・音声名の重複・件数を既存の検証で確認する
    //     2: 学習itemのIndexが配列位置と一致することを確認する
    //     3: 各manifest itemの位置が範囲内で重複せず、segment_id・音声名・元音声hashが学習itemと一致することを確認する
    //   ]
    //   引数: [manifest: 保存する区間Weight manifest, items: 保存するDiffSinger学習item]
    //   エラー: [欠番・重複・範囲外・segment_id/音声名/hashの不一致、重みの無効値のとき InvalidDataException]
    // }
    public static void VerifyWeightLinks(TrainingWeightManifest manifest, IReadOnlyList<DiffSingerTrainingItem> items)
    {
        TrainingWeightManifestService.Validate(manifest, items.Select(x => Path.GetFileName(x.AudioPath)).ToArray());
        if (manifest.Items.Count != items.Count)
            throw new InvalidDataException($"重みと学習itemの件数が一致しません(重み {manifest.Items.Count} 件、item {items.Count} 件)。");
        for (var i = 0; i < items.Count; i++)
        {
            if (items[i].Index != i)
                throw new InvalidDataException($"学習itemの位置が配列位置と一致しません: {items[i].SegmentId}");
        }
        var seen = new HashSet<int>();
        foreach (var weight in manifest.Items)
        {
            if (weight.DatasetIndex is not { } index)
                throw new InvalidDataException($"重み {weight.SegmentId} に学習itemの位置が記録されていません。");
            if (index < 0 || index >= items.Count)
                throw new InvalidDataException($"重み {weight.SegmentId} の位置 {index} が学習itemの範囲外です。");
            if (!seen.Add(index))
                throw new InvalidDataException($"学習itemの位置 {index} が重複しています。");
            var item = items[index];
            if (item.SegmentId != weight.SegmentId)
                throw new InvalidDataException($"位置 {index} のsegment_idが重みと一致しません: {weight.SegmentId} と {item.SegmentId}");
            if (!string.Equals(Path.GetFileName(item.AudioPath), weight.AudioFilename, StringComparison.Ordinal))
                throw new InvalidDataException($"重み {weight.SegmentId} の音声名が学習itemと一致しません。");
            if (!string.Equals(weight.SourceAudioSha256, item.SourceAudioSha256, StringComparison.Ordinal))
                throw new InvalidDataException($"重み {weight.SegmentId} の元音声hashが学習itemと一致しません。");
        }
    }
}

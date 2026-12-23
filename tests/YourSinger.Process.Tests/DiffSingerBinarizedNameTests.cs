using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Dataset;
using YourSinger.Process.Processing.Singing;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// { 責務: [DiffSingerBinarizedNameTests: 公式binarizationが記録したitem名を、区間・位置・元音声hash・重みと突き合わせられることを確認する]
//   処理: [
//     1: Pythonと同じclip名の規則を確認する
//     2: 正しい名前は通り、未知・重複・位置違い・hash違い・重み欠落は理由付きで拒否されることを確認する
//     3: 保存済みのdataset・manifest・train.names.jsonを読み直す入口(VerifyBinarizedAsync)を確認する
//   ]
// }
public sealed class DiffSingerBinarizedNameTests
{
    private static readonly SpeakerTrainingSelection Singing = new()
    {
        SpeakerId = "spk_a",
        Target = TrainingTarget.Singing,
        AutoCorrectionEnabled = false
    };

    // { 責務: [ClipNameMatchesThePythonAcousticInputName: C#のclip名がPython音響入力の名前と同じ規則であることを確認する] }
    [Fact]
    public void ClipNameMatchesThePythonAcousticInputName()
    {
        // Python: "segment_" + hashlib.sha256("seg-1".encode("utf-8")).hexdigest() の結果
        Assert.Equal("segment_a227d5d513c00e5cac31d693f27b064a1c936b358543429c584eb84cd528706b",
            DiffSingerBinarizedNameMatcher.ClipNameOf("seg-1"));
    }

    // { 責務: [CorrectNamesPassAndTheHeldOutItemIsNotRequired: 検証用に除かれた項目を除いた学習item名が通ることを確認する] }
    [Fact]
    public async Task TrainingNamesMatchTheirSegmentsWeightsAndIndexes()
    {
        using var p = new TestProject();
        var clip = p.Segment("clip", type: SegmentContentType.Singing);
        clip.Phonemes.Clear();
        clip.Phonemes.Add(new() { Phoneme = "a", StartSec = 0.2, EndSec = 0.7, Confidence = 0.95 });
        await p.SeedAsync(clip, p.Segment("plain", type: SegmentContentType.Singing));
        var (_, record, manifest) = await BuildLinkedAsync(p);

        DiffSingerBinarizedNameMatcher.VerifyTrainNames([DiffSingerBinarizedNameMatcher.ClipNameOf("clip")], record, manifest);
    }

    // { 責務: [UnknownDuplicateOrEmptyNamesAreRejected: 入力に無い名前・重複・空の学習item名を拒否する] }
    [Fact]
    public async Task UnknownDuplicateOrEmptyNamesAreRejected()
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("a", type: SegmentContentType.Singing), p.Segment("b", type: SegmentContentType.Singing));
        var (_, record, manifest) = await BuildLinkedAsync(p);
        var a = DiffSingerBinarizedNameMatcher.ClipNameOf("a");

        Assert.Throws<InvalidDataException>(() => DiffSingerBinarizedNameMatcher.VerifyTrainNames([], record, manifest));
        Assert.Throws<InvalidDataException>(() => DiffSingerBinarizedNameMatcher.VerifyTrainNames(
            [a, DiffSingerBinarizedNameMatcher.ClipNameOf("unknown")], record, manifest));
        Assert.Throws<InvalidDataException>(() => DiffSingerBinarizedNameMatcher.VerifyTrainNames([a, a], record, manifest));
    }

    // { 責務: [IndexOrHashMismatchIsRejected: 重みの学習item位置・元音声hashが保存済みitemと違う場合を拒否する] }
    [Fact]
    public async Task IndexOrHashMismatchIsRejected()
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("a", type: SegmentContentType.Singing), p.Segment("b", type: SegmentContentType.Singing));
        var (_, record, manifest) = await BuildLinkedAsync(p);
        var names = new[] { DiffSingerBinarizedNameMatcher.ClipNameOf("a") };
        var first = manifest.Items.Single(x => x.SegmentId == "a");

        var wrongIndex = WithItems(manifest, items =>
        {
            var other = items.Single(x => x.SegmentId == "b");
            items[items.IndexOf(first)] = Copy(first, DatasetIndex: other.DatasetIndex);
            return items;
        });
        Assert.Throws<InvalidDataException>(() => DiffSingerBinarizedNameMatcher.VerifyTrainNames(names, record, wrongIndex));

        var wrongHash = WithItems(manifest, items =>
        {
            items[items.IndexOf(first)] = Copy(first, SourceAudioSha256: new string('0', 64));
            return items;
        });
        Assert.Throws<InvalidDataException>(() => DiffSingerBinarizedNameMatcher.VerifyTrainNames(names, record, wrongHash));
    }

    // { 責務: [TrainingItemWithoutWeightIsRejected: 学習itemに対応する重みが無い場合は等重みで続けず拒否する] }
    [Fact]
    public async Task TrainingItemWithoutWeightIsRejected()
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("a", type: SegmentContentType.Singing), p.Segment("b", type: SegmentContentType.Singing));
        var (_, record, manifest) = await BuildLinkedAsync(p);
        var withoutA = WithItems(manifest, items => items.Where(x => x.SegmentId != "a").ToList());

        Assert.Throws<InvalidDataException>(() => DiffSingerBinarizedNameMatcher.VerifyTrainNames(
            [DiffSingerBinarizedNameMatcher.ClipNameOf("a")], record, withoutA));
    }

    // { 責務: [VerifyBinarizedAsyncReadsTheSavedFilesAndRejectsAMissingNameRecord: 保存済みファイルを読み直して照合し、名前記録が無いと失敗することを確認する] }
    [Fact]
    public async Task VerifyBinarizedAsyncReadsTheSavedFilesAndRejectsAMissingNameRecord()
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("a", type: SegmentContentType.Singing), p.Segment("b", type: SegmentContentType.Singing));
        var (job, _, _) = await BuildLinkedAsync(p);
        var binary = Path.Combine(p.Workspace.RootPath, "training", "diffsinger", job.JobId, "binary");
        Directory.CreateDirectory(binary);
        var namesPath = Path.Combine(binary, DiffSingerBinarizedNameMatcher.NamesFileName);

        await Assert.ThrowsAsync<InvalidDataException>(() =>
            DiffSingerBinarizedNameMatcher.VerifyBinarizedAsync(p.Workspace, job, TestProject.Token));

        await File.WriteAllTextAsync(namesPath, JsonSerializer.Serialize(new
        {
            names = new[] { DiffSingerBinarizedNameMatcher.ClipNameOf("a"), DiffSingerBinarizedNameMatcher.ClipNameOf("b") }
        }), TestProject.Token);
        await DiffSingerBinarizedNameMatcher.VerifyBinarizedAsync(p.Workspace, job, TestProject.Token);

        await File.WriteAllTextAsync(namesPath, "{\"names\":[\"segment_unknown\"]}", TestProject.Token);
        await Assert.ThrowsAsync<InvalidDataException>(() =>
            DiffSingerBinarizedNameMatcher.VerifyBinarizedAsync(p.Workspace, job, TestProject.Token));
    }

    // { 責務: [BuildLinkedAsync: 単一話者の歌唱jobを作り、保存済みjob・dataset・区間Weight manifestを読み直す] }
    private static async Task<(TrainingJobRecord Job, DiffSingerDatasetRecord Record, TrainingWeightManifest Manifest)> BuildLinkedAsync(TestProject p)
    {
        var job = Assert.Single((await p.Planner().CreateBatchAsync(p.Workspace, [Singing], TestProject.Token)).Jobs);
        var record = await new DiffSingerDatasetBuilder(p.DatasetRepository).BuildAsync(p.Workspace, job, TestProject.Token);
        var root = Path.Combine(p.Workspace.RootPath, "training", "diffsinger", job.JobId);
        var names = record.Items.Select(x => Path.GetFileName(x.AudioPath)).ToArray();
        var manifest = await TrainingWeightManifestService.VerifyAsync(
            Path.Combine(root, TrainingWeightManifest.FileName), record.WeightManifestSha256!, names, TestProject.Token);
        return (job, record, manifest);
    }

    // { 責務: [WithItems: 項目だけを差し替えたmanifestを作る] }
    private static TrainingWeightManifest WithItems(TrainingWeightManifest source,
        Func<List<TrainingWeightManifestItem>, List<TrainingWeightManifestItem>> change) => new()
        {
            SchemaVersion = source.SchemaVersion,
            JobId = source.JobId,
            PolicyVersion = source.PolicyVersion,
            InputFingerprint = source.InputFingerprint,
            Items = change([.. source.Items]),
            Skipped = source.Skipped
        };

    // { 責務: [Copy: 1項目を指定した値だけ変えて複製する] }
    private static TrainingWeightManifestItem Copy(TrainingWeightManifestItem source,
        int? DatasetIndex = null, string? SourceAudioSha256 = null) => new()
        {
            SegmentId = source.SegmentId,
            AudioFilename = source.AudioFilename,
            TrainingWeight = source.TrainingWeight,
            DatasetIndex = DatasetIndex ?? source.DatasetIndex,
            SourceAudioSha256 = SourceAudioSha256 ?? source.SourceAudioSha256
        };
}

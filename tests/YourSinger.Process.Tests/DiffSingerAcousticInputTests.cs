using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Dataset;
using YourSinger.Process.Processing.Singing;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

// {
//   責務: [DiffSingerAcousticInputTests: 音素長だけでなく元音声の実測境界と区間Weightの1対1対応が保存されることを確認する]
//   処理: [
//     1: 先頭余白がある合成区間を計画し、Builderの出力を読み直す
//     2: 区間Weight manifestとbinarization入力のindex・元音声hashが一致することを確認する
//     3: MFA失敗・改竄・重み無効値を理由付きで拒否し、素材ファイルを消さないことを確認する
//   ]
// }
public sealed class DiffSingerAcousticInputTests
{
    private static readonly SpeakerTrainingSelection Singing = new()
    {
        SpeakerId = "spk_a",
        Target = TrainingTarget.Singing,
        AutoCorrectionEnabled = false
    };

    // { 責務: [DatasetPreservesMeasuredPhoneOffsets: 先頭の余白を詰めずに開始・終了時刻を保存する] }
    [Fact]
    public async Task DatasetPreservesMeasuredPhoneOffsets()
    {
        using var project = new TestProject();
        var segment = project.Segment("offset", type: SegmentContentType.Singing);
        segment.Phonemes.Clear();
        segment.Phonemes.Add(new() { Phoneme = "a", StartSec = 0.2, EndSec = 0.7, Confidence = 0 });
        await project.SeedAsync(segment);
        var job = Assert.Single((await project.Planner().CreateBatchAsync(project.Workspace,
            [new SpeakerTrainingSelection
            {
                SpeakerId = "spk_a", Target = TrainingTarget.Singing, AutoCorrectionEnabled = false
            }], TestProject.Token)).Jobs);
        var dataset = await new DiffSingerDatasetBuilder(project.DatasetRepository)
            .BuildAsync(project.Workspace, job, TestProject.Token);
        var item = Assert.Single(dataset.Items);
        Assert.Equal([0.2], item.PhonemeStartsSec);
        Assert.Equal([0.7], item.PhonemeEndsSec);
        Assert.Equal(DiffSingerDatasetBuilder.RequiredAlignmentMethod, item.AlignmentMethod);
        var path = Path.Combine(project.Workspace.RootPath, "training", "diffsinger", job.JobId, "dataset.json");
        using var json = JsonDocument.Parse(await File.ReadAllTextAsync(path, TestProject.Token));
        var saved = json.RootElement.GetProperty("items")[0];
        Assert.Equal(0.2, saved.GetProperty("phoneme_starts_sec")[0].GetDouble());
        Assert.Equal(0.7, saved.GetProperty("phoneme_ends_sec")[0].GetDouble());
    }

    // { 責務: [ClipWithNonZeroStartLinksIndexAndSourceHash: 開始0以外の区間もbinarization位置と元音声hashで突き合わせられることを確認する] }
    [Fact]
    public async Task ClipWithNonZeroStartLinksIndexAndSourceHash()
    {
        using var p = new TestProject();
        var clip = p.Segment("clip", type: SegmentContentType.Singing);
        clip.Phonemes.Clear();
        clip.Phonemes.Add(new() { Phoneme = "a", StartSec = 0.2, EndSec = 0.7, Confidence = 0.95 });
        await p.SeedAsync(clip, p.Segment("plain", type: SegmentContentType.Singing));
        var (record, manifest) = await BuildLinkedAsync(p);

        Assert.Equal(["clip", "plain"], manifest.Items.Select(x => x.SegmentId));
        foreach (var weight in manifest.Items)
        {
            var item = record.Items[weight.DatasetIndex!.Value];
            Assert.Equal(weight.SegmentId, item.SegmentId);
            Assert.Equal(weight.SourceAudioSha256, item.SourceAudioSha256);
            Assert.False(string.IsNullOrEmpty(item.SourceAudioSha256));
        }
        Assert.Equal([0.2], record.Items.Single(x => x.SegmentId == "clip").PhonemeStartsSec);
        DiffSingerDatasetBuilder.VerifyWeightLinks(manifest, record.Items);
    }

    // { 責務: [MfaFailureIsRejectedWithReasonAndKeepsMaterial: MFA未計測の区間を理由付きで拒否し、素材ファイルは消さないことを確認する] }
    [Fact]
    public async Task MfaFailureIsRejectedWithReasonAndKeepsMaterial()
    {
        using var p = new TestProject();
        var failed = p.Segment("bad-mfa", type: SegmentContentType.Singing);
        failed.AlignmentMethod = "asr-word-boundary-proportional";
        await p.SeedAsync(failed);
        var view = await p.Correction().BuildAsync(p.Workspace, false, TestProject.Token);
        var job = new TrainingJobRecord
        {
            JobId = "mfa-failure-direct",
            SpeakerId = "spk_a",
            Target = TrainingTarget.Singing,
            AutoCorrectionEnabled = false,
            DatasetFingerprint = TrainingDatasetSnapshotService.CreateJobFingerprint(
                view.Fingerprint, "spk_a", TrainingTarget.Singing, ["bad-mfa"]),
            SegmentIds = ["bad-mfa"]
        };

        var error = await Assert.ThrowsAsync<InvalidDataException>(() =>
            new DiffSingerDatasetBuilder(p.DatasetRepository).BuildAsync(p.Workspace, job, TestProject.Token));
        Assert.Contains("forced alignment", error.Message);
        TestProject.AssertNoTrainingInputPublished(p.Workspace);
        Assert.True(File.Exists(Path.Combine(p.Workspace.RootPath, failed.AudioPath)));
    }

    // { 責務: [IndexMismatchIsRejected: 学習itemの位置をずらしたmanifestを突き合わせで拒否することを確認する] }
    [Fact]
    public async Task IndexMismatchIsRejected()
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("a", type: SegmentContentType.Singing), p.Segment("b", type: SegmentContentType.Singing));
        var (record, manifest) = await BuildLinkedAsync(p);
        var swapped = WithItems(manifest, items =>
        {
            var first = items[0];
            items[0] = Copy(items[1], DatasetIndex: first.DatasetIndex);
            items[1] = Copy(first, DatasetIndex: items[1].DatasetIndex);
            return items;
        });
        Assert.Throws<InvalidDataException>(() => DiffSingerDatasetBuilder.VerifyWeightLinks(swapped, record.Items));
    }

    // { 責務: [SourceHashMismatchIsRejected: 元音声hashが学習itemと違うmanifestを拒否することを確認する] }
    [Fact]
    public async Task SourceHashMismatchIsRejected()
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("a", type: SegmentContentType.Singing));
        var (record, manifest) = await BuildLinkedAsync(p);
        var tampered = WithItems(manifest, items =>
        {
            items[0] = Copy(items[0], SourceAudioSha256: new string('0', 64));
            return items;
        });
        var error = Assert.Throws<InvalidDataException>(() => DiffSingerDatasetBuilder.VerifyWeightLinks(tampered, record.Items));
        Assert.Contains("元音声hash", error.Message);
    }

    // { 責務: [DuplicateItemIndexIsRejected: 同じ学習itemを2回指すmanifestを重複として拒否することを確認する] }
    [Fact]
    public async Task DuplicateItemIndexIsRejected()
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("a", type: SegmentContentType.Singing), p.Segment("b", type: SegmentContentType.Singing));
        var (record, manifest) = await BuildLinkedAsync(p);
        var duplicated = WithItems(manifest, items =>
        {
            items[1] = Copy(items[1], DatasetIndex: items[0].DatasetIndex);
            return items;
        });
        Assert.Throws<InvalidDataException>(() => DiffSingerDatasetBuilder.VerifyWeightLinks(duplicated, record.Items));
    }

    // { 責務: [InvalidWeightIsRejected: 範囲外・非有限のweightを理由付きで拒否することを確認する] }
    [Theory]
    [InlineData(double.NaN)]
    [InlineData(double.PositiveInfinity)]
    [InlineData(-1.0)]
    public async Task InvalidWeightIsRejected(double weight)
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("a", type: SegmentContentType.Singing));
        var (record, manifest) = await BuildLinkedAsync(p);
        var invalid = WithItems(manifest, items =>
        {
            items[0] = Copy(items[0], TrainingWeight: weight);
            return items;
        });
        Assert.Throws<InvalidDataException>(() => DiffSingerDatasetBuilder.VerifyWeightLinks(invalid, record.Items));
    }

    // { 責務: [LowQualityRareRangeAndUncalibratedScoreStayTrainable: 低品質の希少音素と未校正scoreを0扱いで落とさないことを確認する] }
    [Fact]
    public async Task LowQualityRareRangeAndUncalibratedScoreStayTrainable()
    {
        using var p = new TestProject();
        var rare = p.Segment("rare-low", type: SegmentContentType.Singing, confidence: 0.3);
        rare.Phonemes[0] = new() { Phoneme = "o", StartSec = 0, EndSec = 2, Confidence = 0.3 };
        var uncalibrated = p.Segment("uncal", type: SegmentContentType.Singing);
        uncalibrated.AlignmentConfidence = 0;
        uncalibrated.AlignmentConfidenceStatus = ConfidenceStatus.Uncalibrated;
        await p.SeedAsync(rare, uncalibrated, p.Segment("common", type: SegmentContentType.Singing));
        var (record, manifest) = await BuildLinkedAsync(p);

        Assert.Contains("rare-low", record.Items.Select(x => x.SegmentId));
        Assert.Contains("uncal", record.Items.Select(x => x.SegmentId));
        Assert.All(manifest.Items, x => Assert.InRange(x.TrainingWeight, TrainingWeightPolicy.MinWeight, TrainingWeightPolicy.MaxWeight));
        DiffSingerDatasetBuilder.VerifyWeightLinks(manifest, record.Items);
    }

    // { 責務: [BuildLinkedAsync: 単一話者の歌唱jobを作り、保存済みdatasetと区間Weight manifestを読み直す] }
    private static async Task<(DiffSingerDatasetRecord Record, TrainingWeightManifest Manifest)> BuildLinkedAsync(TestProject p)
    {
        var job = Assert.Single((await p.Planner().CreateBatchAsync(p.Workspace, [Singing], TestProject.Token)).Jobs);
        var record = await new DiffSingerDatasetBuilder(p.DatasetRepository).BuildAsync(p.Workspace, job, TestProject.Token);
        var root = Path.Combine(p.Workspace.RootPath, "training", "diffsinger", job.JobId);
        var names = record.Items.Select(x => Path.GetFileName(x.AudioPath)).ToArray();
        var manifest = await TrainingWeightManifestService.VerifyAsync(
            Path.Combine(root, TrainingWeightManifest.FileName), record.WeightManifestSha256!, names, TestProject.Token);
        return (record, manifest);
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
        int? DatasetIndex = null, string? SourceAudioSha256 = null, double? TrainingWeight = null) => new()
        {
            SegmentId = source.SegmentId,
            AudioFilename = source.AudioFilename,
            TrainingWeight = TrainingWeight ?? source.TrainingWeight,
            DatasetIndex = DatasetIndex ?? source.DatasetIndex,
            SourceAudioSha256 = SourceAudioSha256 ?? source.SourceAudioSha256
        };
}

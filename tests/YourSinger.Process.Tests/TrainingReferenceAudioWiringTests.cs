using System.Buffers.Binary;
using System.Text;
using YourSinger.Data.Models;

namespace YourSinger.Process.Tests;

// 参考音声のジョブ保存・同意確認・再作成時の引き継ぎを検証する。
public sealed class TrainingReferenceAudioWiringTests
{
    private static CancellationToken Token => TestProject.Token;

    private static string CreateValidWav(string path, double seconds = 1.5)
    {
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        const int sampleRate = 16000;
        var samples = (int)(sampleRate * seconds);
        var dataBytes = samples * 2;
        var bytes = new byte[44 + dataBytes];
        Encoding.ASCII.GetBytes("RIFF").CopyTo(bytes, 0);
        BinaryPrimitives.WriteInt32LittleEndian(bytes.AsSpan(4), 36 + dataBytes);
        Encoding.ASCII.GetBytes("WAVE").CopyTo(bytes, 8);
        Encoding.ASCII.GetBytes("fmt ").CopyTo(bytes, 12);
        BinaryPrimitives.WriteInt32LittleEndian(bytes.AsSpan(16), 16);
        BinaryPrimitives.WriteInt16LittleEndian(bytes.AsSpan(20), 1);
        BinaryPrimitives.WriteInt16LittleEndian(bytes.AsSpan(22), 1);
        BinaryPrimitives.WriteInt32LittleEndian(bytes.AsSpan(24), sampleRate);
        BinaryPrimitives.WriteInt32LittleEndian(bytes.AsSpan(28), sampleRate * 2);
        BinaryPrimitives.WriteInt16LittleEndian(bytes.AsSpan(32), 2);
        BinaryPrimitives.WriteInt16LittleEndian(bytes.AsSpan(34), 16);
        Encoding.ASCII.GetBytes("data").CopyTo(bytes, 36);
        BinaryPrimitives.WriteInt32LittleEndian(bytes.AsSpan(40), dataBytes);
        File.WriteAllBytes(path, bytes);
        return path;
    }

    [Fact]
    public async Task CreateAndRecreateBatch_CopiesAndInheritsReferenceAudioWhenConsented()
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("a"));
        var refWav = CreateValidWav(Path.Combine(p.Workspace.RootPath, "external", "ref_01.wav"));

        await Assert.ThrowsAsync<InvalidOperationException>(() => p.Planner().CreateBatchAsync(p.Workspace,
        [
            new SpeakerTrainingSelection
            {
                SpeakerId = "spk_a",
                Target = TrainingTarget.Talk,
                ReferenceAudioPaths = [refWav],
                ReferenceAudioConsentConfirmed = false
            }
        ], Token));

        var batch = await p.Planner().CreateBatchAsync(p.Workspace,
        [
            new SpeakerTrainingSelection
            {
                SpeakerId = "spk_a",
                Target = TrainingTarget.Talk,
                ReferenceAudioPaths = [refWav],
                ReferenceAudioConsentConfirmed = true
            }
        ], Token);

        var job = Assert.Single(batch.Jobs);
        var entry = Assert.Single(job.ReferenceAudios);
        Assert.Equal("ref_01.wav", entry.OriginalName);
        Assert.True(File.Exists(Path.Combine(p.Workspace.RootPath, entry.RelativePath)));

        var recreated = await p.Planner().RecreateBatchAsync(p.Workspace, batch.BatchId, Token);
        var newJob = Assert.Single(recreated.Jobs);
        var newEntry = Assert.Single(newJob.ReferenceAudios);
        Assert.Equal(entry.Sha256, newEntry.Sha256);
        Assert.NotEqual(entry.RelativePath, newEntry.RelativePath);
        Assert.True(File.Exists(Path.Combine(p.Workspace.RootPath, newEntry.RelativePath)));
    }
}

using System.Security.Cryptography;
using YourSinger.Data.Models;
using YourSinger.Data.Repositories;
using YourSinger.Process.Processing.Audio.Candidates;

namespace YourSinger.Process.Tests;

// { "責務": "AudioCandidateManifestTests: 候補manifestの保存、WAV検査、時間対応、パス安全性、改ざん検知を検証する" }
public sealed class AudioCandidateManifestTests : IDisposable
{
    private const int Pcm = 1;
    private const int Float = 3;
    private readonly TestProject project = new();
    private readonly AudioCandidateValidator validator = new();

    public void Dispose() => project.Dispose();

    private string WriteWav(
        string name, int rate, int frames, int channels = 1, int bits = 16, int tag = Pcm,
        bool extensible = false, int missing = 0) =>
        CandidateWavFixture.Write(project.Workspace.RootPath, name, new(rate, channels, frames), bits, tag, extensible, missing);

    private string Hash(string relativePath) => Convert.ToHexStringLower(
        SHA256.HashData(File.ReadAllBytes(Path.Combine(project.Workspace.RootPath, relativePath))));

    private AudioCandidateManifest Manifest()
    {
        var path = WriteWav("extracted/source.wav", 48_000, 48_000);
        return new AudioCandidateManifest
        {
            SchemaVersion = AudioCandidateManifest.CurrentSchemaVersion,
            SourceId = "source-1",
            SourceSha256 = Hash(path),
            CanonicalAudio = new CanonicalAudio(path, 48_000, 48_000)
        };
    }

    // {
    //   "責務": "Candidate: 実体と一致する候補を作る",
    //   "処理": ["1: WAVを書く", "2: hashと時間対応とIDを設定する"],
    //   "引数": ["manifest: 追加先", "name: ファイル名", "rate: 標本化周波数", "frames: 標本数", "parent: 親候補", "offset: 開始位置", "coverage: 範囲の扱い", "settings: 設定hash"],
    //   "戻り値": ["candidate: 追加した候補"]
    // }
    private AudioCandidate Candidate(
        AudioCandidateManifest manifest, string name, int rate, int frames, AudioCandidate? parent = null,
        long offset = 0, CandidateCoverage coverage = CandidateCoverage.Full, string settings = "settings-1")
    {
        var path = WriteWav(name, rate, frames);
        var candidate = new AudioCandidate
        {
            CandidateId = "",
            ParentCandidateId = parent?.CandidateId,
            ParentAudioSha256 = parent?.AudioSha256,
            Method = "fixture",
            ModelId = "model",
            ModelRevision = "1",
            RevisionStatus = ModelRevisionStatus.Recorded,
            SettingsSha256 = settings,
            AudioPath = path,
            AudioSha256 = Hash(path),
            SampleRate = rate,
            Channels = 1,
            Frames = frames,
            TimeTransform = AudioCandidateIdentity.CreateTransform(48_000, rate, offset),
            Coverage = coverage
        };
        candidate = candidate with
        {
            CandidateId = AudioCandidateIdentity.CreateId(manifest.SourceId, manifest.SourceSha256, candidate)
        };
        manifest.Candidates.Add(candidate);
        return candidate;
    }

    private async Task<IReadOnlyList<AudioCandidate>> Validate(AudioCandidateManifest manifest) =>
        await validator.ValidateAsync(project.Workspace, manifest, TestProject.Token);

    [Fact]
    public async Task RoundTripKeepsEveryFieldAndLeavesNoTemporaryFile()
    {
        var manifest = Manifest();
        Candidate(manifest, "cleaned/a.wav", 48_000, 48_000);
        var repository = new AudioCandidateManifestRepository();

        Assert.Null(await repository.LoadAsync(project.Workspace, "source-1", TestProject.Token));
        await repository.SaveAsync(project.Workspace, manifest, TestProject.Token);
        await repository.SaveAsync(project.Workspace, manifest, TestProject.Token);
        var loaded = await repository.LoadAsync(project.Workspace, "source-1", TestProject.Token);

        Assert.NotNull(loaded);
        Assert.Equal(manifest.CanonicalAudio, loaded.CanonicalAudio);
        Assert.Equal(manifest.Candidates[0] with { InvalidReasons = [] }, loaded.Candidates[0] with { InvalidReasons = [] });
        var directory = Path.Combine(project.Workspace.MetadataPath, "audio-candidates");
        Assert.Equal(["source-1.json", "source-1.json.lock"], Directory.GetFiles(directory).Select(Path.GetFileName).Order());
        var json = await File.ReadAllTextAsync(Path.Combine(directory, "source-1.json"), TestProject.Token);
        Assert.Contains("\"revision_status\": \"recorded\"", json);
        Assert.Contains("\"scale_num\": 1", json);
    }

    [Theory]
    [InlineData("../escape")]
    [InlineData("a/b")]
    [InlineData("")]
    public async Task SourceIdCannotLeaveTheManifestDirectory(string sourceId) =>
        await Assert.ThrowsAsync<ArgumentException>(
            () => new AudioCandidateManifestRepository().LoadAsync(project.Workspace, sourceId, TestProject.Token));

    [Fact]
    public async Task UnknownSchemaVersionIsRejected()
    {
        var manifest = Manifest();
        var repository = new AudioCandidateManifestRepository();
        await repository.SaveAsync(project.Workspace, manifest, TestProject.Token);
        var path = Path.Combine(project.Workspace.MetadataPath, "audio-candidates", "source-1.json");
        var json = await File.ReadAllTextAsync(path, TestProject.Token);
        await File.WriteAllTextAsync(path, json.Replace("\"schema_version\": \"1\"", "\"schema_version\": \"9\""), TestProject.Token);

        await Assert.ThrowsAsync<InvalidDataException>(
            () => repository.LoadAsync(project.Workspace, "source-1", TestProject.Token));
        await File.WriteAllTextAsync(path, json[..(json.Length / 2)], TestProject.Token);
        await Assert.ThrowsAsync<InvalidDataException>(
            () => repository.LoadAsync(project.Workspace, "source-1", TestProject.Token));
    }

    [Fact]
    public async Task ConcurrentUpdatesKeepEveryCandidate()
    {
        var manifest = Manifest();
        var template = Candidate(manifest, "cleaned/a.wav", 48_000, 48_000);
        manifest.Candidates.Clear();
        var repository = new AudioCandidateManifestRepository();
        await repository.SaveAsync(project.Workspace, manifest, TestProject.Token);

        await Task.WhenAll(Enumerable.Range(0, 8).Select(index => Task.Run(
            () => repository.UpdateAsync(project.Workspace, "source-1", current =>
            {
                current!.Candidates.Add(template with { CandidateId = $"cand-{index}" });
                return current;
            }, TestProject.Token), TestProject.Token)));

        var loaded = await repository.LoadAsync(project.Workspace, "source-1", TestProject.Token);
        Assert.Equal(8, loaded!.Candidates.Select(x => x.CandidateId).Distinct().Count());
    }

    [Theory]
    [InlineData(16, Pcm, false)]
    [InlineData(32, Float, false)]
    [InlineData(24, Pcm, true)]
    [InlineData(32, Float, true)]
    public void HeaderReadsPcmFloatAndExtensible(int bits, int tag, bool extensible)
    {
        var path = WriteWav("h.wav", 44_100, 441, 2, bits, tag, extensible);

        var (header, reason) = WavHeader.TryRead(Path.Combine(project.Workspace.RootPath, path));

        Assert.Null(reason);
        Assert.Equal(new WavHeader(44_100, 2, 441), header);
    }

    [Theory]
    [InlineData(Pcm, 10, 100, "truncated")]
    [InlineData(Pcm, 0, 0, "empty")]
    [InlineData(6, 10, 0, "unsupported_format")]
    public void HeaderRejectsBrokenFiles(int tag, int frames, int missing, string expected)
    {
        var path = WriteWav("b.wav", 48_000, Math.Max(frames, frames == 0 ? 0 : 100), tag: tag, missing: missing);

        var (header, reason) = WavHeader.TryRead(Path.Combine(project.Workspace.RootPath, path));

        Assert.Null(header);
        Assert.Equal(expected, reason);
    }

    [Theory]
    [InlineData(48_000, 48_000, 1, 1)]
    [InlineData(44_100, 44_100, 160, 147)]
    [InlineData(16_000, 16_000, 3, 1)]
    public async Task ResampledCandidatesMapBackToTheSameSpan(int rate, int frames, int num, int den)
    {
        var manifest = Manifest();
        var candidate = Candidate(manifest, "separated/a.wav", rate, frames);

        Assert.Equal(new TimeTransform(0, num, den), candidate.TimeTransform);
        Assert.Equal(48_000, AudioCandidateIdentity.ToCanonicalSample(candidate.TimeTransform, frames));
        Assert.Equal(CandidateStatus.Valid, Assert.Single(await Validate(manifest)).Status);
    }

    [Theory]
    [InlineData(8_000, CandidateCoverage.Slice, 8_000, true)]
    [InlineData(40_000, CandidateCoverage.Slice, 8_000, false)]
    [InlineData(8_000, CandidateCoverage.Full, 8_000, false)]
    [InlineData(0, CandidateCoverage.Full, 15_990, false)]
    [InlineData(0, CandidateCoverage.Full, 15_999, true)]
    public async Task OffsetAndLengthMustFitTheParent(int offset, CandidateCoverage coverage, int frames, bool valid)
    {
        var manifest = Manifest();
        Candidate(manifest, "cleaned/part.wav", 16_000, frames, offset: offset, coverage: coverage);

        var result = Assert.Single(await Validate(manifest));

        Assert.Equal(valid ? [] : ["time_range_mismatch"], result.InvalidReasons);
    }

    [Fact]
    public async Task ChangedAudioIsReportedAndPropagatesWithoutRewritingRecords()
    {
        var manifest = Manifest();
        var parent = Candidate(manifest, "separated/a.wav", 48_000, 48_000);
        Candidate(manifest, "cleaned/a.wav", 48_000, 48_000, parent, settings: "settings-2");
        var path = Path.Combine(project.Workspace.RootPath, parent.AudioPath);
        var bytes = await File.ReadAllBytesAsync(path, TestProject.Token);
        bytes[^1] = 1;
        await File.WriteAllBytesAsync(path, bytes, TestProject.Token);

        var results = await Validate(manifest);

        Assert.Equal(["hash_mismatch"], results[0].InvalidReasons);
        Assert.Equal(["parent_invalid"], results[1].InvalidReasons);
        Assert.Equal(parent.AudioSha256, manifest.Candidates[0].AudioSha256);
        Assert.Equal(CandidateStatus.Valid, manifest.Candidates[0].Status);
    }

    [Fact]
    public async Task ChangedSourceInvalidatesEveryCandidate()
    {
        var manifest = Manifest();
        Candidate(manifest, "cleaned/a.wav", 48_000, 48_000);
        WriteWav(manifest.CanonicalAudio.Path, 48_000, 47_000);

        Assert.Contains("canonical_invalid", Assert.Single(await Validate(manifest)).InvalidReasons);
    }

    [Fact]
    public async Task IdsDependOnGenerationConditionsAndEditsAreDetected()
    {
        var manifest = Manifest();
        var first = Candidate(manifest, "cleaned/a.wav", 48_000, 48_000);
        var other = Candidate(manifest, "cleaned/b.wav", 48_000, 48_000, settings: "settings-2");

        Assert.Equal(first.CandidateId, AudioCandidateIdentity.CreateId(manifest.SourceId, manifest.SourceSha256, first with { AudioPath = "x" }));
        Assert.NotEqual(first.CandidateId, other.CandidateId);
        manifest.Candidates[1] = other with { ModelRevision = null };

        var reasons = (await Validate(manifest))[1].InvalidReasons;

        Assert.Equal(["id_mismatch", "revision_status_mismatch"], reasons);
    }

    [Theory]
    [InlineData("../outside.wav", "path_outside_workspace")]
    [InlineData("cleaned/none.wav", "file_missing")]
    public async Task UnsafeOrMissingPathsAreRejected(string path, string expected)
    {
        var manifest = Manifest();
        var candidate = Candidate(manifest, "cleaned/a.wav", 48_000, 48_000);
        manifest.Candidates[0] = candidate with { AudioPath = path };

        Assert.Equal([expected], Assert.Single(await Validate(manifest)).InvalidReasons);
        manifest.Candidates[0] = candidate with { AudioPath = Path.Combine(project.Workspace.RootPath, candidate.AudioPath) };
        Assert.Equal(["path_not_relative"], Assert.Single(await Validate(manifest)).InvalidReasons);
    }

    [Fact]
    public async Task LinkLeavingTheWorkspaceIsRejected()
    {
        var manifest = Manifest();
        var candidate = Candidate(manifest, "cleaned/a.wav", 48_000, 48_000);
        using var outside = new TestProject();
        var directory = Path.Combine(project.Workspace.RootPath, "cleaned");
        var target = Path.Combine(outside.Workspace.RootPath, "moved");
        Directory.Move(directory, target);
        CandidateLinkFixture.LinkDirectory(directory, target);
        try
        {
            Assert.Equal(["link_outside_workspace"], Assert.Single(await Validate(manifest)).InvalidReasons);
        }
        finally
        {
            // リンクだけを消し、後片付けがリンク先をたどらないようにする。
            Directory.Delete(directory);
        }
    }

    [Fact]
    public async Task LinkInsideTheWorkspaceStaysValid()
    {
        var manifest = Manifest();
        var candidate = Candidate(manifest, "cleaned/a.wav", 48_000, 48_000);
        var directory = Path.Combine(project.Workspace.RootPath, "cleaned");
        var target = Path.Combine(project.Workspace.RootPath, "cache", "moved");
        Directory.CreateDirectory(Path.GetDirectoryName(target)!);
        Directory.Move(directory, target);
        CandidateLinkFixture.LinkDirectory(directory, target);
        try
        {
            Assert.Equal(CandidateStatus.Valid, Assert.Single(await Validate(manifest)).Status);
            Assert.Equal(candidate.AudioPath, manifest.Candidates[0].AudioPath);
        }
        finally
        {
            Directory.Delete(directory);
        }
    }

    [Fact]
    public async Task CopiedWorkspaceStaysValid()
    {
        var manifest = Manifest();
        Candidate(manifest, "cleaned/a.wav", 48_000, 48_000);
        await new AudioCandidateManifestRepository().SaveAsync(project.Workspace, manifest, TestProject.Token);
        using var copy = new TestProject();
        foreach (var file in Directory.GetFiles(project.Workspace.RootPath, "*", SearchOption.AllDirectories))
        {
            var destination = Path.Combine(copy.Workspace.RootPath, Path.GetRelativePath(project.Workspace.RootPath, file));
            Directory.CreateDirectory(Path.GetDirectoryName(destination)!);
            File.Copy(file, destination, overwrite: true);
        }

        var loaded = await new AudioCandidateManifestRepository().LoadAsync(copy.Workspace, "source-1", TestProject.Token);
        var results = await validator.ValidateAsync(copy.Workspace, loaded!, TestProject.Token);

        Assert.Equal(CandidateStatus.Valid, Assert.Single(results).Status);
    }
}

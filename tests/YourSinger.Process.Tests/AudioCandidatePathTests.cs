using YourSinger.Data.Models;
using YourSinger.Data.Repositories;
using YourSinger.Process.Processing.Audio.Candidates;

namespace YourSinger.Process.Tests;

// { "責務": "AudioCandidateManifestTests: 記録されたパス、リンク、作業領域の複製を検証する" }
public sealed partial class AudioCandidateManifestTests
{
    [Fact]
    public async Task LinkChainThatLeavesTheWorkspaceIsRejected()
    {
        var manifest = Manifest();
        Candidate(manifest, "cleaned/a.wav", 48_000, 48_000);
        using var outside = new TestProject();
        var root = project.Workspace.RootPath;
        var directory = Path.Combine(root, "cleaned");
        var moved = Path.Combine(outside.Workspace.RootPath, "sub");
        Directory.Move(directory, moved);
        var middle = Path.Combine(root, "middle");
        CandidateLinkFixture.LinkDirectory(middle, outside.Workspace.RootPath);
        CandidateLinkFixture.LinkDirectory(directory, Path.Combine(middle, "sub"));
        try
        {
            Assert.Equal(["link_outside_workspace"], Assert.Single(await Validate(manifest)).InvalidReasons);
        }
        finally
        {
            CandidateLinkFixture.Remove(directory);
            CandidateLinkFixture.Remove(middle);
        }
    }

    [Fact]
    public async Task LinkLoopAndInvalidCharactersAreReportedPerCandidate()
    {
        var manifest = Manifest();
        var candidate = Candidate(manifest, "cleaned/a.wav", 48_000, 48_000);
        var first = Path.Combine(project.Workspace.RootPath, "loop-a");
        var second = Path.Combine(project.Workspace.RootPath, "loop-b");
        CandidateLinkFixture.LinkDirectory(first, second);
        CandidateLinkFixture.LinkDirectory(second, first);
        try
        {
            manifest.Candidates[0] = candidate with { AudioPath = "loop-a/a.wav" };
            Assert.Equal(["unreadable"], Assert.Single(await Validate(manifest)).InvalidReasons);
            manifest.Candidates[0] = candidate with { AudioPath = "cleaned/a\0.wav" };
            Assert.Equal(["path_invalid"], Assert.Single(await Validate(manifest)).InvalidReasons);
        }
        finally
        {
            CandidateLinkFixture.Remove(first);
            CandidateLinkFixture.Remove(second);
        }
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
            CandidateLinkFixture.Remove(directory);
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
            CandidateLinkFixture.Remove(directory);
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

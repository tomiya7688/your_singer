using System.Security.Cryptography;
using System.Text;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Audio;

namespace YourSinger.Process.Tests;

// 音声候補manifestの保存・検証・時間変換・候補IDの決定性を確認する。音声の内容は扱わない。
public sealed class AudioCandidateManifestTests : IDisposable
{
    private readonly string _root = Path.Combine(Path.GetTempPath(), "ys-candidates-" + Guid.NewGuid().ToString("N"));

    public AudioCandidateManifestTests() => Directory.CreateDirectory(Path.Combine(_root, "extracted"));

    public void Dispose()
    {
        if (Directory.Exists(_root)) Directory.Delete(_root, recursive: true);
    }

    // {
    //   責務: [WriteAudio: テスト用の音声ファイルを書き、そのhashを返す]
    //   引数: [relative: ワークスペース相対パス, content: 内容]
    //   戻り値: [sha256: 16進小文字のhash]
    // }
    private string WriteAudio(string relative, string content)
    {
        var full = Path.Combine(_root, relative);
        Directory.CreateDirectory(Path.GetDirectoryName(full)!);
        var bytes = Encoding.UTF8.GetBytes(content);
        File.WriteAllBytes(full, bytes);
        return Convert.ToHexStringLower(SHA256.HashData(bytes));
    }

    // {
    //   責務: [BuildValid: 原音1つと分離候補1つを持つ有効なmanifestを作る]
    // }
    private AudioCandidateManifest BuildValid()
    {
        var rawHash = WriteAudio("extracted/a.wav", "raw");
        var sepHash = WriteAudio("separated/a-A.wav", "separated");
        return new AudioCandidateManifest
        {
            SourceId = "src_a",
            SourceSha256 = rawHash,
            CanonicalAudio = new AudioCanonicalAudio { Path = "extracted/a.wav", SampleRate = 44100 },
            Candidates =
            [
                new AudioCandidate { CandidateId = "raw-0", Method = "decode", AudioPath = "extracted/a.wav", AudioSha256 = rawHash, SampleRate = 44100 },
                new AudioCandidate
                {
                    CandidateId = "sep-A", ParentCandidateId = "raw-0", Method = "vocal_separation", ModelId = "separator-A",
                    ModelRevision = "locked-sha", AudioPath = "separated/a-A.wav", AudioSha256 = sepHash, SampleRate = 44100,
                },
            ],
            TaskDecisions = new Dictionary<string, AudioTaskDecision>
            {
                ["asr"] = new() { CandidateId = "sep-A", Decision = "needs_comparison", Reasons = ["music_present"] },
            },
        };
    }

    // {
    //   責務: [test_round_trip_keeps_fields_and_uses_snake_case: 保存と読込で内容が変わらず、キーがsnake_caseになる]
    // }
    [Fact]
    public async Task RoundTrip_KeepsFields_AndUsesSnakeCase()
    {
        var manifest = BuildValid();
        var path = Path.Combine(_root, "metadata", "audio-candidates", "src_a.json");
        await AudioCandidateManifestService.SaveAsync(path, manifest, _root, TestContext.Current.CancellationToken);
        var text = await File.ReadAllTextAsync(path, TestContext.Current.CancellationToken);
        Assert.Contains("\"candidate_id\"", text);
        Assert.Contains("\"time_transform\"", text);

        var loaded = await AudioCandidateManifestService.TryLoadAsync(path, TestContext.Current.CancellationToken);
        Assert.NotNull(loaded);
        Assert.Equal("sep-A", loaded!.Candidates[1].CandidateId);
        Assert.Equal("raw-0", loaded.Candidates[1].ParentCandidateId);
        Assert.Equal("needs_comparison", loaded.TaskDecisions["asr"].Decision);
        Assert.Empty(AudioCandidateManifestService.Validate(loaded, _root));
    }

    // {
    //   責務: [test_missing_manifest_is_null_for_legacy_projects: 旧プロジェクトはmanifestが無くても例外にならない]
    // }
    [Fact]
    public async Task MissingManifest_IsNull_ForLegacyProjects()
    {
        var loaded = await AudioCandidateManifestService.TryLoadAsync(Path.Combine(_root, "none.json"), TestContext.Current.CancellationToken);
        Assert.Null(loaded);
    }

    // {
    //   責務: [test_candidate_id_is_deterministic_and_depends_on_inputs: 候補IDは入力だけで決まり、設定が違えば別になる]
    // }
    [Fact]
    public void CandidateId_IsDeterministic_AndChangesWithSettings()
    {
        var first = AudioCandidateManifestService.DeriveCandidateId("src_a", "abc", "vocal_separation", "v1", "s1");
        var again = AudioCandidateManifestService.DeriveCandidateId("src_a", "abc", "vocal_separation", "v1", "s1");
        var otherSettings = AudioCandidateManifestService.DeriveCandidateId("src_a", "abc", "vocal_separation", "v1", "s2");
        Assert.Equal(first, again);
        Assert.NotEqual(first, otherSettings);
        Assert.StartsWith("c-", first);
    }

    // {
    //   責務: [test_tampered_audio_is_invalid: 内容を書き換えた音声はhash不一致として無効になる]
    // }
    [Fact]
    public void TamperedAudio_IsReportedAsHashMismatch()
    {
        var manifest = BuildValid();
        WriteAudio("separated/a-A.wav", "tampered");
        var reasons = AudioCandidateManifestService.Validate(manifest, _root);
        Assert.True(reasons.ContainsKey("sep-A"));
        Assert.Contains(reasons["sep-A"], r => r.Contains("hash"));
        Assert.False(reasons.ContainsKey("raw-0"));
    }

    // {
    //   責務: [test_paths_outside_the_workspace_and_missing_files_are_invalid: 範囲外パスと存在しない音声を理由付きで無効にする]
    // }
    [Fact]
    public void EscapingPaths_AndMissingFiles_AreInvalidWithReasons()
    {
        var manifest = BuildValid();
        manifest.Candidates[1] = new AudioCandidate
        {
            CandidateId = "sep-A", ParentCandidateId = "raw-0", Method = "vocal_separation",
            AudioPath = "../outside.wav", AudioSha256 = "00", SampleRate = 44100,
        };
        var reasons = AudioCandidateManifestService.Validate(manifest, _root);
        Assert.Contains(reasons["sep-A"], r => r.Contains("ワークスペースの外"));

        manifest.Candidates[1] = new AudioCandidate
        {
            CandidateId = "sep-A", ParentCandidateId = "raw-0", Method = "vocal_separation",
            AudioPath = "separated/none.wav", AudioSha256 = "00", SampleRate = 44100,
        };
        reasons = AudioCandidateManifestService.Validate(manifest, _root);
        Assert.Contains(reasons["sep-A"], r => r.Contains("ありません"));
    }

    // {
    //   責務: [test_duplicate_ids_bad_parents_and_reversed_time_are_invalid: 重複ID・存在しない親・逆転する時間変換を無効にする]
    // }
    [Fact]
    public void DuplicateIds_MissingParent_AndReversedTime_AreInvalid()
    {
        var manifest = BuildValid();
        manifest.Candidates[1] = new AudioCandidate
        {
            CandidateId = "raw-0", ParentCandidateId = "ghost", Method = "decode", AudioPath = "extracted/a.wav",
            AudioSha256 = manifest.Candidates[0].AudioSha256, SampleRate = 44100,
            TimeTransform = new AudioTimeTransform { ScaleNum = -1 },
        };
        var reasons = AudioCandidateManifestService.Validate(manifest, _root);
        Assert.Contains(reasons["raw-0"], r => r.Contains("重複"));
        Assert.Contains(reasons["raw-0"], r => r.Contains("親候補"));
        Assert.Contains(reasons["raw-0"], r => r.Contains("逆転"));
    }

    // {
    //   責務: [test_time_mapping_returns_to_canonical_position: 44.1kHzの原音と16kHzの候補の位置が一致して戻る]
    // }
    [Fact]
    public void TimeMapping_ReturnsToTheCanonicalPosition()
    {
        var candidate = new AudioCandidate
        {
            CandidateId = "res-16k", Method = "resample", AudioPath = "x", AudioSha256 = "00", SampleRate = 16000,
            TimeTransform = new AudioTimeTransform { ScaleNum = 441, ScaleDen = 160 },
        };
        // 候補の1秒(16000サンプル)は、基準の1秒(44100サンプル)へ戻る
        Assert.Equal(44100, AudioCandidateManifestService.MapToCanonicalSample(candidate, 16000));
        Assert.Equal(0, AudioCandidateManifestService.MapToCanonicalSample(candidate, 0));
    }

    // {
    //   責務: [test_unknown_task_candidate_is_invalid: タスクが存在しない候補を選んだら無効として報告する]
    // }
    [Fact]
    public void TaskDecision_PointingToUnknownCandidate_IsReported()
    {
        var manifest = BuildValid();
        manifest.TaskDecisions["f0"] = new AudioTaskDecision { CandidateId = "ghost", Decision = "unknown" };
        var reasons = AudioCandidateManifestService.Validate(manifest, _root);
        Assert.Contains(reasons, r => r.Value.Any(x => x.Contains("選択先の候補が存在しません")));
    }
}

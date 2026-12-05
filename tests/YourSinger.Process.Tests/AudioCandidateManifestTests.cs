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

    // {
    //   責務: [InvalidCandidate_CannotBeChosenByTaskDecision: 無効になった候補を用途の採用先にできないことを確認する]
    //   処理: [1: 分離候補を invalid にする 2: その候補を採用先にした判定が理由つきで報告されることを確認する]
    // }
    [Fact]
    public void InvalidCandidate_CannotBeChosenByTaskDecision()
    {
        var manifest = BuildValid();
        manifest.Candidates[1].Status = "invalid";
        var reasons = AudioCandidateManifestService.Validate(manifest, _root);
        Assert.Contains(reasons, r => r.Value.Any(x => x.Contains("無効な候補は採用できません")));
    }

    // {
    //   責務: [InvalidCandidate_IsAllowedWhenDecisionIsUnknown: 採用せず不明とする判定では無効候補を指せることを確認する]
    //   処理: [1: 分離候補を invalid にし unknown の判定で指す 2: 採用ではないため報告されないことを確認する]
    // }
    [Fact]
    public void InvalidCandidate_IsAllowedWhenDecisionIsUnknown()
    {
        var manifest = BuildValid();
        manifest.Candidates[1].Status = "invalid";
        manifest.TaskDecisions["asr"] = new AudioTaskDecision { CandidateId = "sep-A", Decision = "unknown" };
        var reasons = AudioCandidateManifestService.Validate(manifest, _root);
        Assert.DoesNotContain(reasons, r => r.Value.Any(x => x.Contains("無効な候補は採用できません")));
    }

    // {
    //   責務: [UnknownDecisionName_IsReported: 定義されていない判定名を黙って受け入れないことを確認する]
    //   処理: [1: 判定名を未定義の値にする 2: 判定名の理由が報告されることを確認する]
    // }
    [Fact]
    public void UnknownDecisionName_IsReported()
    {
        var manifest = BuildValid();
        manifest.TaskDecisions["asr"] = new AudioTaskDecision { CandidateId = "raw-0", Decision = "maybe" };
        var reasons = AudioCandidateManifestService.Validate(manifest, _root);
        Assert.Contains(reasons, r => r.Value.Any(x => x.Contains("判定の値が不正です")));
    }

    // {
    //   責務: [SecondBest_MustExistAndDiffer: 第2候補と代替候補が存在し、採用候補と別であることを確認する]
    //   処理: [1: 第2候補を採用候補と同じIDにする 2: 存在しない代替候補IDも加える 3: それぞれ報告されることを確認する]
    // }
    [Fact]
    public void SecondBest_MustExistAndDiffer()
    {
        var manifest = BuildValid();
        manifest.TaskDecisions["asr"] = new AudioTaskDecision
        {
            CandidateId = "sep-A",
            Decision = "needs_comparison",
            SecondBestCandidateId = "sep-A",
            AlternativeCandidateIds = ["ghost"],
        };
        var reasons = AudioCandidateManifestService.Validate(manifest, _root);
        Assert.Contains(reasons, r => r.Value.Any(x => x.Contains("第2候補が採用候補と同じか存在しません")));
        Assert.Contains(reasons, r => r.Value.Any(x => x.Contains("代替候補が存在しないか")));
    }

    // {
    //   責務: [SelectionFields_AreSavedInSnakeCase: 比較の結果・規則版・無効理由が保存形式に残ることを確認する]
    //   処理: [1: 新しい項目を入れて保存する 2: snake_caseの項目名で書かれ、読み直しても同じ値になることを確認する]
    // }
    [Fact]
    public async Task SelectionFields_AreSavedInSnakeCase()
    {
        var manifest = BuildValid();
        manifest.Candidates[1].InvalidReason = null;
        manifest.TaskDecisions["asr"] = new AudioTaskDecision
        {
            CandidateId = "raw-0",
            Decision = "needs_comparison",
            Reasons = ["score_margin_small"],
            SecondBestCandidateId = "sep-A",
            AlternativeCandidateIds = ["sep-A"],
            RuleVersion = "q04-provisional-1",
        };
        var path = Path.Combine(_root, "metadata", "audio-candidates", "src_a.json");
        await AudioCandidateManifestService.SaveAsync(path, manifest, _root, TestContext.Current.CancellationToken);

        var text = File.ReadAllText(path);
        Assert.Contains("\"second_best_candidate_id\"", text);
        Assert.Contains("\"alternative_candidate_ids\"", text);
        Assert.Contains("\"rule_version\": \"q04-provisional-1\"", text);

        var loaded = await AudioCandidateManifestService.TryLoadAsync(path, TestContext.Current.CancellationToken);
        Assert.Equal("sep-A", loaded!.TaskDecisions["asr"].SecondBestCandidateId);
        Assert.Equal(["sep-A"], loaded.TaskDecisions["asr"].AlternativeCandidateIds);
    }
}

using System.Text;
using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Audio;

namespace YourSinger.Process.Tests;

// 前処理結果から候補manifestを組み立てる処理を確認する。実音声は使わず、合成したWAVヘッダで検証する。
public sealed class AudioCandidateManifestBuilderTests : IDisposable
{
    private readonly string _root = Path.Combine(Path.GetTempPath(), "ys-builder-" + Guid.NewGuid().ToString("N"));

    public AudioCandidateManifestBuilderTests() => Directory.CreateDirectory(_root);

    public void Dispose()
    {
        if (Directory.Exists(_root)) Directory.Delete(_root, recursive: true);
    }

    // {
    //   責務: [WriteWav: サンプルレートを指定した最小のWAVファイルを作る。extraChunkを置けばfmtの前に挿入する]
    //   引数: [relative: 作業フォルダ内の相対パス, sampleRate: サンプルレート, extraChunk: fmtの前に入れる追加チャンク]
    // }
    private void WriteWav(string relative, int sampleRate, bool extraChunk = false)
    {
        var full = Path.Combine(_root, relative);
        Directory.CreateDirectory(Path.GetDirectoryName(full)!);
        using var stream = File.Create(full);
        using var writer = new BinaryWriter(stream);
        var dataBytes = new byte[sampleRate / 100 * 2];
        var extra = extraChunk ? BuildChunk("LIST", Encoding.ASCII.GetBytes("INFOtest")) : [];
        var fmt = BuildChunk("fmt ", [1, 0, 1, 0, .. BitConverter.GetBytes(sampleRate), .. BitConverter.GetBytes(sampleRate * 2), 2, 0, 16, 0]);
        var data = BuildChunk("data", dataBytes);
        var bodyLength = 4 + extra.Length + fmt.Length + data.Length;
        writer.Write(Encoding.ASCII.GetBytes("RIFF"));
        writer.Write(bodyLength);
        writer.Write(Encoding.ASCII.GetBytes("WAVE"));
        writer.Write(extra);
        writer.Write(fmt);
        writer.Write(data);
    }

    // {
    //   責務: [BuildChunk: ID・サイズ・本体を並べたRIFFチャンクを作る]
    //   引数: [id: 4文字のID, body: 本体]
    //   戻り値: [chunk: バイト列]
    // }
    private static byte[] BuildChunk(string id, byte[] body)
    {
        var chunk = new List<byte>(Encoding.ASCII.GetBytes(id));
        chunk.AddRange(BitConverter.GetBytes(body.Length));
        chunk.AddRange(body);
        if (body.Length % 2 == 1) chunk.Add(0);
        return chunk.ToArray();
    }

    // {
    //   責務: [test_build_creates_a_parent_chain_with_reduced_time_transform: 原音→分離→整音の親子と、16kHz候補の時間変換を確認する]
    // }
    [Fact]
    public void Build_CreatesAParentChain_WithReducedTimeTransform()
    {
        WriteWav("extracted/a.wav", 44100);
        WriteWav("separated/a.wav", 16000, extraChunk: true);
        WriteWav("cleaned/a.wav", 44100);
        var record = new AudioPreprocessingRecord
        {
            SourceId = "src_a",
            StageVersion = "test",
            RawAudioPath = "extracted/a.wav",
            SeparatedAudioPath = "separated/a.wav",
            CleanedAudioPath = "cleaned/a.wav",
        };

        var manifest = AudioCandidateManifestBuilder.Build("src_a", _root, record, "test");

        Assert.Equal(3, manifest.Candidates.Count);
        var raw = manifest.Candidates[0];
        var sep = manifest.Candidates[1];
        var clean = manifest.Candidates[2];
        Assert.Null(raw.ParentCandidateId);
        Assert.Equal(raw.CandidateId, sep.ParentCandidateId);
        Assert.Equal(sep.CandidateId, clean.ParentCandidateId);
        Assert.Equal(44100, manifest.CanonicalAudio.SampleRate);
        // 16kHz→44.1kHzは441/160倍。既約分数になっていること
        Assert.Equal(441, sep.TimeTransform.ScaleNum);
        Assert.Equal(160, sep.TimeTransform.ScaleDen);
        Assert.Equal(1, clean.TimeTransform.ScaleNum);
        Assert.Equal(1, clean.TimeTransform.ScaleDen);
        Assert.Empty(AudioCandidateManifestService.Validate(manifest, _root));
    }

    // {
    //   責務: [test_build_is_deterministic_for_the_same_inputs: 同じ入力から同じ候補IDになる]
    // }
    [Fact]
    public void Build_IsDeterministic_ForTheSameInputs()
    {
        WriteWav("extracted/a.wav", 44100);
        var record = new AudioPreprocessingRecord { SourceId = "src_a", StageVersion = "test", RawAudioPath = "extracted/a.wav" };
        var first = AudioCandidateManifestBuilder.Build("src_a", _root, record, "test");
        var again = AudioCandidateManifestBuilder.Build("src_a", _root, record, "test");
        Assert.Equal(first.Candidates[0].CandidateId, again.Candidates[0].CandidateId);
        Assert.Equal(first.SourceSha256, again.SourceSha256);
    }

    // {
    //   責務: [test_missing_or_non_wav_inputs_fail_instead_of_guessing: 存在しない音声・WAVでないファイルを既定値で通さない]
    // }
    [Fact]
    public void MissingOrNonWavInputs_FailInsteadOfGuessing()
    {
        var missing = new AudioPreprocessingRecord { SourceId = "src_a", StageVersion = "test", RawAudioPath = "extracted/none.wav" };
        Assert.ThrowsAny<IOException>(() => AudioCandidateManifestBuilder.Build("src_a", _root, missing, "test"));

        Directory.CreateDirectory(Path.Combine(_root, "extracted"));
        File.WriteAllText(Path.Combine(_root, "extracted", "bad.wav"), "not a wav file at all");
        var bad = new AudioPreprocessingRecord { SourceId = "src_a", StageVersion = "test", RawAudioPath = "extracted/bad.wav" };
        Assert.Throws<InvalidDataException>(() => AudioCandidateManifestBuilder.Build("src_a", _root, bad, "test"));
    }

    // {
    //   責務: [test_read_sample_rate_skips_unknown_chunks: fmtの前にある追加チャンクを読み飛ばしてサンプルレートを得る]
    // }
    [Fact]
    public void ReadSampleRate_SkipsUnknownChunks()
    {
        WriteWav("extracted/x.wav", 22050, extraChunk: true);
        Assert.Equal(22050, AudioCandidateManifestBuilder.ReadWavSampleRate(Path.Combine(_root, "extracted", "x.wav")));
    }

    // {
    //   責務: [Build_SpeechLikeWithoutSeparation_RecordsSupportedRoutingAndValidates: 会話寄りの素材は分離を省き、原音と軽整音の2候補と経路の判断を残す]
    // }
    [Fact]
    public void Build_SpeechLikeWithoutSeparation_RecordsSupportedRoutingAndValidates()
    {
        WriteWav("extracted/s.wav", 44100);
        WriteWav("cleaned/s.wav", 44100);
        var record = new AudioPreprocessingRecord
        {
            SourceId = "src_s",
            StageVersion = "test",
            RawAudioPath = "extracted/s.wav",
            CleanedAudioPath = "cleaned/s.wav",
            Diagnosis = new AudioDiagnosis { Kind = "speech_like" },
            CandidatePlan = new AudioCandidatePlan { Candidates = ["raw", "light_cleaned"], Reason = "speech_like", OriginalKept = true },
        };

        var manifest = AudioCandidateManifestBuilder.Build("src_s", _root, record, "test");

        Assert.Equal(2, manifest.Candidates.Count);
        Assert.DoesNotContain(manifest.Candidates, x => x.Method == "vocal_separation");
        Assert.True(manifest.TaskDecisions.TryGetValue("routing", out var routing));
        Assert.Equal(manifest.Candidates[0].CandidateId, routing!.CandidateId);
        Assert.Equal("supported", routing.Decision);
        Assert.Equal(["diagnosis:speech_like", "plan:speech_like"], routing.Reasons);
        Assert.Empty(AudioCandidateManifestService.Validate(manifest, _root));
    }

    // {
    //   責務: [Build_MusicWithSeparation_RecordsComparisonAndKeepsChain: 伴奏混入の素材は分離を含む3候補の親子鎖と比較待ちの判断を残す]
    // }
    [Fact]
    public void Build_MusicWithSeparation_RecordsComparisonAndKeepsChain()
    {
        WriteWav("extracted/m.wav", 44100);
        WriteWav("separated/m.wav", 16000, extraChunk: true);
        WriteWav("cleaned/m.wav", 44100);
        var record = new AudioPreprocessingRecord
        {
            SourceId = "src_m",
            StageVersion = "test",
            RawAudioPath = "extracted/m.wav",
            SeparatedAudioPath = "separated/m.wav",
            CleanedAudioPath = "cleaned/m.wav",
            Diagnosis = new AudioDiagnosis { Kind = "music_present", TonalFraction = 0.8 },
            CandidatePlan = new AudioCandidatePlan { Candidates = ["raw", "separated"], Reason = "music_present", OriginalKept = true },
        };

        var manifest = AudioCandidateManifestBuilder.Build("src_m", _root, record, "test");

        Assert.Equal(3, manifest.Candidates.Count);
        Assert.Equal(manifest.Candidates[0].CandidateId, manifest.Candidates[1].ParentCandidateId);
        Assert.Equal(manifest.Candidates[1].CandidateId, manifest.Candidates[2].ParentCandidateId);
        Assert.True(manifest.TaskDecisions.TryGetValue("routing", out var routing));
        Assert.Equal("needs_comparison", routing!.Decision);
        Assert.Equal(manifest.Candidates[0].CandidateId, routing.CandidateId);
        Assert.Equal(["diagnosis:music_present", "plan:music_present"], routing.Reasons);
        Assert.Empty(AudioCandidateManifestService.Validate(manifest, _root));
    }

    // {
    //   責務: [TryLoad_OldManifestWithoutTaskDecisions_Loads: TaskDecisionsの無い旧manifestを読めて、判断は空になる]
    // }
    [Fact]
    public async Task TryLoad_OldManifestWithoutTaskDecisions_Loads()
    {
        var path = Path.Combine(_root, "metadata", "audio-candidates", "src_old.json");
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        const string oldJson = """
        {
          "schema_version": "1",
          "source_id": "src_old",
          "source_sha256": "abc",
          "canonical_audio": { "path": "extracted/old.wav", "sample_rate": 44100 },
          "candidates": [
            {
              "candidate_id": "c-0123456789abcdef",
              "method": "decode",
              "audio_path": "extracted/old.wav",
              "audio_sha256": "abc",
              "sample_rate": 44100
            }
          ]
        }
        """;
        await File.WriteAllTextAsync(path, oldJson, TestContext.Current.CancellationToken);

        var loaded = await AudioCandidateManifestService.TryLoadAsync(path, TestContext.Current.CancellationToken);

        Assert.NotNull(loaded);
        Assert.Equal("src_old", loaded.SourceId);
        Assert.Single(loaded.Candidates);
        Assert.Empty(loaded.TaskDecisions);
        Assert.Equal("valid", loaded.Candidates[0].Status);
    }

    // {
    //   責務: [PreprocessingRecord_DeserializesWithAndWithoutNewFields: 診断と計画の有無で前処理記録が読め、無い場合は null になる]
    // }
    [Fact]
    public void PreprocessingRecord_DeserializesWithAndWithoutNewFields()
    {
        var options = new JsonSerializerOptions
        {
            PropertyNameCaseInsensitive = true,
            PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower,
        };
        const string legacy = """{ "source_id": "s", "stage_version": "v", "raw_audio_path": "r.wav", "cleaned_audio_path": "c.wav" }""";
        const string withNew = """
        {
          "source_id": "s", "stage_version": "v", "raw_audio_path": "r.wav", "separated_audio_path": null,
          "cleaned_audio_path": "c.wav",
          "diagnosis": { "kind": "speech_like", "duration_sec": 3.5, "silence_ratio": 0.1, "tonal_fraction": 0.02, "reasons": ["会話寄り"] },
          "candidate_plan": { "candidates": ["raw", "light_cleaned"], "reason": "speech_like", "original_kept": true }
        }
        """;

        var old = JsonSerializer.Deserialize<AudioPreprocessingRecord>(legacy, options)!;
        Assert.Null(old.Diagnosis);
        Assert.Null(old.CandidatePlan);
        Assert.Equal("c.wav", old.CleanedAudioPath);

        var current = JsonSerializer.Deserialize<AudioPreprocessingRecord>(withNew, options)!;
        Assert.Null(current.SeparatedAudioPath);
        Assert.NotNull(current.Diagnosis);
        Assert.Equal("speech_like", current.Diagnosis.Kind);
        Assert.Equal(3.5, current.Diagnosis.DurationSec);
        Assert.Equal(["会話寄り"], current.Diagnosis.Reasons);
        Assert.NotNull(current.CandidatePlan);
        Assert.Equal(["raw", "light_cleaned"], current.CandidatePlan.Candidates);
        Assert.True(current.CandidatePlan.OriginalKept);
    }
}

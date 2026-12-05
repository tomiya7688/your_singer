using YourSinger.Data.Models;
using YourSinger.Data.Processing;
using YourSinger.Data.Repositories;
using YourSinger.Process.Processing.Audio;
using YourSinger.Process.Processing.Audio.Candidates;
using YourSinger.Process.Processing.Ml.Bridge;

namespace YourSinger.Process.Tests;

// {
//   "責務": "AudioCandidateRecordingTests: 前処理の実行と再利用が候補の記録を作り、検証結果を保つことを確認する",
//   "フィールド": ["_root: 一時の作業領域"]
// }
public sealed class AudioCandidateRecordingTests : IDisposable
{
    private readonly string _root = Path.Combine(Path.GetTempPath(), "ys-candidates-" + Guid.NewGuid().ToString("N"));
    private static CancellationToken Token => TestContext.Current.CancellationToken;
    private ProjectWorkspace Workspace => new(_root);
    private static SourceRecord Source => new()
    {
        SourceId = "src_a",
        Path = "a.wav",
        MediaType = MediaType.Audio,
        ContentHash = "h",
        AnalysisVersion = "v",
        ExtractedAudioPath = "extracted/src_a.wav"
    };

    public void Dispose()
    {
        if (Directory.Exists(_root)) Directory.Delete(_root, true);
    }

    [Fact]
    public async Task CachedRecordBuildsManifestWithoutWorkerAndKeepsUnknownRevision()
    {
        await SeedCacheAsync();
        var messages = await ProcessCachedAsync();
        var manifest = await LoadAsync();
        Assert.All(manifest.Candidates, x => Assert.Equal(CandidateStatus.Valid, x.Status));
        var separation = manifest.Candidates[1];
        Assert.Equal(("demucs-v4", null, ModelRevisionStatus.LegacyUnknown),
            (separation.ModelId, separation.ModelRevision, separation.RevisionStatus));
        Assert.Equal(manifest.Candidates[0].CandidateId, separation.ParentCandidateId);
        Assert.Equal(separation.CandidateId, manifest.Candidates[2].ParentCandidateId);
        Assert.Equal("separated/src_a.wav", separation.AudioPath);
        Assert.Equal("前処理済み成果物を再利用しました", Assert.Single(messages));
    }

    [Theory]
    [InlineData("cleaned/src_a.wav", 4800)]
    [InlineData("extracted/src_a.wav", 4800)]
    public async Task ChangedAudioDiscardsCacheAndRunsWorkerAgain(string changed, int frames)
    {
        await SeedCacheAsync();
        await ProcessCachedAsync();
        Write(changed, 48000, frames);
        var error = await Record.ExceptionAsync(ProcessCachedAsync);
        // 再利用せずworkerを起動しようとするため、起動できない設定では失敗する。
        Assert.NotNull(error);
        Assert.NotNull((await new AudioPreprocessingRepository().LoadAsync(Workspace, "src_a", Token))!.ErrorMessage);
    }

    [Fact]
    public async Task MissingInputKeepsCachedRecordAndReports()
    {
        await SeedCacheAsync();
        await ProcessCachedAsync();
        File.Delete(Path.Combine(_root, "extracted", "src_a.wav"));
        var messages = await ProcessCachedAsync();
        Assert.Contains("検証に通らない候補が2件", Assert.Single(messages));
    }

    [Fact]
    public async Task BrokenManifestDoesNotFailPreprocessingAndIsNotOverwritten()
    {
        await SeedCacheAsync();
        var path = Path.Combine(_root, "metadata", "audio-candidates", "src_a.json");
        Directory.CreateDirectory(Path.GetDirectoryName(path)!);
        await File.WriteAllTextAsync(path, "{", Token);
        var messages = await ProcessCachedAsync();
        Assert.Contains("候補の記録を更新できませんでした", Assert.Single(messages));
        Assert.Equal("{", await File.ReadAllTextAsync(path, Token));
    }

    [Fact]
    public async Task RebuildReplacesCurrentCandidatesAndKeepsStaleOnesAsInvalid()
    {
        var record = await SeedCacheAsync();
        var recorder = new AudioCandidateRecorder();
        await recorder.RecordAsync(Workspace, record, true, new SeparationModel("htdemucs", "rev-1"), Token);
        Write("separated/src_a.wav", 44100, 44100, 1);
        var manifest = await recorder.RecordAsync(Workspace, record, true, new SeparationModel("htdemucs", "rev-2"), Token);
        Assert.Equal(5, manifest.Candidates.Count);
        Assert.Equal(3, manifest.Candidates.Count(x => x.Status == CandidateStatus.Valid));
        Assert.Equal("rev-2", manifest.Candidates.Single(
            x => x.Status == CandidateStatus.Valid && x.Method == "vocal_separation").ModelRevision);
    }

    // {
    //   "責務": "WorkerResultModelIsRecorded: workerが報告した分離モデルの版が記録へ入ることを確認する",
    //   "処理": ["1: 固定の結果を返す偽workerで前処理する", "2: 記録の版を確認する"],
    //   "引数": [],
    //   "戻り値": []
    // }
    [Fact]
    public async Task WorkerResultModelIsRecorded()
    {
        WriteAudio();
        const string code = "import sys,json;r=json.loads(sys.stdin.readline());" +
            "print(json.dumps({'request_id':r['request_id'],'status':'ok','result':{'source_id':'src_a'," +
            "'stage_version':r['payload']['stage_version'],'raw_audio_path':'extracted/src_a.wav'," +
            "'separated_audio_path':'separated/src_a.wav','cleaned_audio_path':'cleaned/src_a.wav'," +
            "'separation_model':{'model_id':'htdemucs','model_revision':'rev-1'}}}))";
        var python = Environment.GetEnvironmentVariable("YOURSINGER_TEST_PYTHON") ?? "python";
        var service = new AudioPreprocessingService(new MlWorkerClient(python, ["-c", code]), new AudioPreprocessingRepository());
        await service.ProcessAsync(Workspace, Source, cancellationToken: Token);
        var separation = (await LoadAsync()).Candidates[1];
        Assert.Equal(("htdemucs", "rev-1", ModelRevisionStatus.Recorded, CandidateStatus.Valid),
            (separation.ModelId, separation.ModelRevision, separation.RevisionStatus, separation.Status));
    }

    // {
    //   "責務": "FailedSeparationKeepsRawCandidatesAndReason: 分離が失敗しても原音側の候補と理由が残ることを確認する",
    //   "処理": ["1: 分離の失敗を返す偽workerで前処理する", "2: 失敗の送出と記録を確認する"],
    //   "引数": [],
    //   "戻り値": []
    // }
    [Fact]
    public async Task FailedSeparationKeepsRawCandidatesAndReason()
    {
        WriteAudio();
        Write("cleaned_raw/src_a.wav", 48000, 48000);
        var error = await Assert.ThrowsAsync<InvalidOperationException>(() => RunFakeWorkerAsync(
            "'error_message':'分離に失敗','history':[" + HistoryEntry("denoise_normalize_raw", "cleaned_raw/src_a.wav") + "]"));
        Assert.Contains("分離に失敗", error.Message);
        var manifest = await LoadAsync();
        Assert.Equal(["raw", "raw_denoise_normalize"], manifest.Candidates.Select(x => x.Method));
        Assert.All(manifest.Candidates, x => Assert.Equal(CandidateStatus.Valid, x.Status));
        Assert.Equal(manifest.Candidates[0].CandidateId, manifest.Candidates[1].ParentCandidateId);
        var saved = await new AudioPreprocessingRepository().LoadAsync(Workspace, "src_a", Token);
        Assert.Equal(("分離に失敗", null, null), (saved!.ErrorMessage, saved.SeparatedAudioPath, saved.CleanedAudioPath));
    }

    // {
    //   "責務": "SilentSeparationIsInvalidAndOriginalStaysValid: 音のある原音から無音の分離が出た場合に分離候補だけを無効にする",
    //   "処理": ["1: 原音に音を書き、分離は無音のままにする", "2: 失敗を返す偽workerで前処理する", "3: 状態と理由を確認する"],
    //   "引数": [],
    //   "戻り値": []
    // }
    [Fact]
    public async Task SilentSeparationIsInvalidAndOriginalStaysValid()
    {
        WriteAudio();
        var path = Path.Combine(_root, "extracted", "src_a.wav");
        var bytes = await File.ReadAllBytesAsync(path, Token);
        bytes[^1] = 0x10;
        await File.WriteAllBytesAsync(path, bytes, Token);
        await Assert.ThrowsAsync<InvalidOperationException>(() => RunFakeWorkerAsync(
            "'error_message':'無音','history':[" + HistoryEntry("separation", "separated/src_a.wav") + "]"));
        var candidates = (await LoadAsync()).Candidates;
        Assert.Equal(CandidateStatus.Valid, candidates[0].Status);
        Assert.Equal(["digital_silence"], candidates[1].InvalidReasons);
    }

    private static string HistoryEntry(string stage, string path) =>
        "{'stage':'" + stage + "','version':'t','completed_at':'2026-01-01T00:00:00+00:00','output_path':'" + path + "'}";

    // {
    //   "責務": "RunFakeWorkerAsync: 固定の結果を返す偽workerで前処理する",
    //   "処理": ["1: 結果の追加項目を埋め込んだPythonを起動する"],
    //   "引数": ["fields: 結果へ追加するPythonの辞書項目"],
    //   "戻り値": ["record: 前処理の記録"],
    //   "エラー": ["前処理の失敗を送出する"]
    // }
    private Task<AudioPreprocessingRecord> RunFakeWorkerAsync(string fields)
    {
        var code = "import sys,json;r=json.loads(sys.stdin.readline());" +
            "print(json.dumps({'request_id':r['request_id'],'status':'ok','result':{'source_id':'src_a'," +
            "'stage_version':r['payload']['stage_version'],'raw_audio_path':'extracted/src_a.wav'," + fields + "}}))";
        var python = Environment.GetEnvironmentVariable("YOURSINGER_TEST_PYTHON") ?? "python";
        var service = new AudioPreprocessingService(new MlWorkerClient(python, ["-c", code]), new AudioPreprocessingRepository());
        return service.ProcessAsync(Workspace, Source, cancellationToken: Token);
    }

    private async Task<AudioCandidateManifest> LoadAsync() =>
        (await new AudioCandidateManifestRepository().LoadAsync(Workspace, "src_a", Token))!;

    private void Write(string name, int rate, int frames, int channels = 1) =>
        CandidateWavFixture.Write(_root, name, new WavHeader(rate, channels, frames), 16, 1, false, 0);

    private void WriteAudio()
    {
        Write("extracted/src_a.wav", 48000, 48000);
        Write("separated/src_a.wav", 44100, 44100, 2);
        Write("cleaned/src_a.wav", 48000, 48000);
    }

    private async Task<AudioPreprocessingRecord> SeedCacheAsync()
    {
        WriteAudio();
        var record = new AudioPreprocessingRecord
        {
            SourceId = "src_a",
            StageVersion = AudioPreprocessingService.StageVersion,
            RawAudioPath = "extracted/src_a.wav",
            SeparatedAudioPath = "separated/src_a.wav",
            CleanedAudioPath = "cleaned/src_a.wav",
            History =
            {
                new() { Stage = "separation", Version = "demucs-v4", CompletedAt = DateTimeOffset.UnixEpoch, OutputPath = "separated/src_a.wav" }
            }
        };
        await new AudioPreprocessingRepository().SaveAsync(Workspace, record, Token);
        return record;
    }

    // {
    //   "責務": "ProcessCachedAsync: workerを起動できない設定で前処理し、通知文を集める",
    //   "処理": ["1: 同期の通知先を渡して実行する"],
    //   "引数": [],
    //   "戻り値": ["messages: 通知文"]
    // }
    private async Task<List<string>> ProcessCachedAsync()
    {
        var messages = new List<string>();
        var service = new AudioPreprocessingService(
            new MlWorkerClient("worker-that-must-not-start", []), new AudioPreprocessingRepository());
        await service.ProcessAsync(Workspace, Source, new Collector(messages), Token);
        return messages;
    }

    // { "責務": "Collector: 進捗の文言を呼出し順に同期で集める", "フィールド": ["messages: 保存先"] }
    private sealed class Collector(List<string> messages) : IProgress<AudioPreprocessingProgress>
    {
        public void Report(AudioPreprocessingProgress value) => messages.Add(value.Message);
    }
}

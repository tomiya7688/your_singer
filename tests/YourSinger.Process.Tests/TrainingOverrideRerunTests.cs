using YourSinger.Data.Models;
using YourSinger.Data.Repositories;
using YourSinger.Process.Processing.Dataset;
using YourSinger.Process.Processing.Ml.Bridge;
using YourSinger.Process.Processing.Speaker;

namespace YourSinger.Process.Tests;

// {
//   責務: [TrainingOverrideRerunTests: 素材の差し替え・話者の手動除外・歌詞の手動修正の後に、再実行される段が必要な範囲だけであることを確認する]
//   補足: [特徴抽出のワーカーは合成の代替。実モデル・実GPUの結果を主張しない。段の再実行は、ワーカー呼出の記録(区間ごとの回数)と学習入力の指紋で観測する]
// }
public sealed class TrainingOverrideRerunTests
{
    // { 責務: [SourceAndManualOverridesRerunOnlyTheNeededStages: 段ごとの再実行を記録し、必要な後段だけが変わり不要な段が動かないことを確かめる] }
    [Fact]
    public async Task SourceAndManualOverridesRerunOnlyTheNeededStages()
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("keep", source: "src_a"), p.Segment("exclude", source: "src_a"),
            p.Segment("edited", source: "src_b"));
        var sources = new[] { Source("src_a"), Source("src_b") };
        var service = CreateFeatureService(p);
        var calls = Path.Combine(p.Workspace.RootPath, "feature-calls.txt");

        // 段1: 特徴抽出(区間ごとのワーカー呼出)。初回は全区間を抽出する。
        await service.BuildAsync(p.Workspace, sources, TestProject.Token);
        var first = await Observe(p, calls);
        Assert.Equal(new Dictionary<string, int> { ["keep"] = 1, ["exclude"] = 1, ["edited"] = 1 }, first.Calls);

        // 段2: 素材の差し替え(keepの音声を変える)。その区間だけ抽出し直し、学習入力の指紋は変わる。
        TestProject.WriteWave(Path.Combine(p.Workspace.RootPath, "segments", "keep.wav"), 0.2);
        await service.BuildAsync(p.Workspace, sources, TestProject.Token);
        var source = await Observe(p, calls);
        Assert.Equal(2, source.Calls["keep"]);
        Assert.Equal(1, source.Calls["exclude"]);
        Assert.Equal(1, source.Calls["edited"]);
        Assert.NotEqual(first.Fingerprint, source.Fingerprint);

        // 段3: 話者の手動除外。特徴抽出は呼ばれず(指紋の入力ではない)、学習入力の指紋だけが変わる。
        await new SpeakerOverrideService(p.Speakers).ExcludeSegmentAsync(p.Workspace, "exclude", true, TestProject.Token);
        await service.BuildAsync(p.Workspace, sources, TestProject.Token);
        var excluded = await Observe(p, calls);
        Assert.Equal(source.Calls, excluded.Calls);
        Assert.NotEqual(source.Fingerprint, excluded.Fingerprint);

        // 段4: 歌詞の手動修正。その区間の特徴だけを抽出し直し、他の区間は呼ばない。
        await new UniversalFeatureOverrideService(p.DatasetRepository)
            .SetTranscriptAsync(p.Workspace, "edited", "修正した歌詞", TestProject.Token);
        await service.BuildAsync(p.Workspace, sources, TestProject.Token);
        var transcript = await Observe(p, calls);
        Assert.Equal(new Dictionary<string, int> { ["keep"] = 2, ["exclude"] = 1, ["edited"] = 2 }, transcript.Calls);
        Assert.NotEqual(excluded.Fingerprint, transcript.Fingerprint);

        // 段5: 何も変えずに再実行する。どの区間も抽出し直さず、指紋も変わらない(不要な再実行がない)。
        await service.BuildAsync(p.Workspace, sources, TestProject.Token);
        var unchanged = await Observe(p, calls);
        Assert.Equal(transcript.Calls, unchanged.Calls);
        Assert.Equal(transcript.Fingerprint, unchanged.Fingerprint);
    }

    // { 責務: [Ledger: 特徴抽出の呼出回数と学習入力の指紋を1回分の記録にする] }
    private sealed record Ledger(Dictionary<string, int> Calls, string Fingerprint);

    // {
    //   責務: [Observe: 区間ごとのワーカー呼出回数と、現在の学習入力(補正後)の指紋を読む]
    //   処理: [1: 呼出の記録ファイルを区間ごとに数える 2: 補正後の学習入力の指紋を計算する]
    //   引数: [p: 試験用の作業領域, calls: 呼出の記録ファイルのパス]
    //   戻り値: [ledger: 区間ごとの呼出回数と指紋]
    // }
    private static async Task<Ledger> Observe(TestProject p, string calls)
    {
        var counts = new Dictionary<string, int>(StringComparer.Ordinal);
        if (File.Exists(calls))
            foreach (var line in await File.ReadAllLinesAsync(calls, TestProject.Token))
                counts[line] = counts.GetValueOrDefault(line) + 1;
        var fingerprint = (await p.Correction().BuildAsync(p.Workspace, false, TestProject.Token)).Fingerprint;
        return new Ledger(counts, fingerprint);
    }

    // { 責務: [Source: 前処理済みの音声ソースの記録を作る] }
    private static SourceRecord Source(string sourceId) => new()
    {
        SourceId = sourceId,
        Path = $"{sourceId}.wav",
        MediaType = MediaType.Audio,
        ContentHash = "fixture",
        AnalysisVersion = "fixture"
    };

    // {
    //   責務: [CreateFeatureService: 区間ごとの呼出を記録し、要求された修正歌詞を返す合成ワーカーでサービスを組み立てる]
    //   処理: [1: 呼出した区間IDを記録する 2: 架空の実測形式の特徴を返す]
    //   引数: [project: 合成素材とリポジトリ]
    //   戻り値: [service: 実モデルを使わない特徴抽出サービス]
    // }
    private static UniversalVoiceDatasetService CreateFeatureService(TestProject project)
    {
        var python = Environment.GetEnvironmentVariable("YOURSINGER_TEST_PYTHON") ?? "python";
        var code = """
            import hashlib,json,sys,wave
            from pathlib import Path
            request=json.loads(sys.stdin.readline()); payload=request['payload']
            root=Path(payload['workspace_path']); audio=Path(payload['audio_path']); sid=payload['segment_id']
            with (root/'feature-calls.txt').open('a',encoding='utf-8') as calls:
                calls.write(sid+'\n')
            with wave.open(str(audio),'rb') as wav:
                duration=wav.getnframes()/wav.getframerate()
            audio_hash=hashlib.sha256(audio.read_bytes()).hexdigest()
            phones=[dict(phoneme='a',start_sec=0.0,end_sec=0.1,confidence=0.95)]
            record=dict(schema_version=1,audio_sha256=audio_hash,duration_sec=duration,phonemes=phones,
                mfa_intervals=[dict(start_sec=0.0,end_sec=0.1,label='a')],
                conditions=dict(alignment_method='mfa-japanese-phone-forced-alignment-v1',mfa_version='3.4.2',
                    model_sha256='85928ffb1024486872a677a92e1fa94d2f997462d0b84c73a58aa9bb0e35179a'),
                confidence_calibrated=False,breath_classification_run=False)
            record_bytes=json.dumps(record).encode(); relative='alignment/measurements/'+sid+'.json'
            record_path=root/relative; record_path.parent.mkdir(parents=True,exist_ok=True); record_path.write_bytes(record_bytes)
            feature=dict(segment_id=sid,source_id=payload['source_id'],audio_path=str(audio.relative_to(root)),
                alignment_measurement=dict(path=relative,sha256=hashlib.sha256(record_bytes).hexdigest(),audio_sha256=audio_hash),
                cache_key=payload['cache_key'],transcript=payload['transcript_override'] or 'あいうえお',asr_confidence=0.95,
                phonemes=phones,alignment_confidence=0.95,
                alignment_method='mfa-japanese-phone-forced-alignment-v1',f0_feature_path='features/'+sid+'-f0.json',
                energy_feature_path='features/'+sid+'-energy.json',voicing_feature_path='features/'+sid+'-voicing.json')
            print(json.dumps(dict(request_id=request['request_id'],status='ok',result=feature),ensure_ascii=False))
            """;
        return new UniversalVoiceDatasetService(new MlWorkerClient(python, ["-u", "-c", code]),
            new AudioPreprocessingRepository(), project.Speakers, project.Classifications,
            project.DatasetRepository, new FeatureCacheKeyService());
    }
}

using System.Security.Cryptography;
using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Repositories;
using YourSinger.Process.Processing.Dataset;
using YourSinger.Process.Processing.Dataset.Completion;

namespace YourSinger.Process.Tests;

// 生成会話の補完候補が、自動補正前の観測データと、無声化母音をまとめた音素で再検証されることを確認する。
// 生成器・認識器はテスト用の差し替えで、実モデルの品質は検証しない。
public sealed class PhonemeSupplementBasisTests
{
    private static CancellationToken Token => TestProject.Token;

    // {
    //   責務: [Service: 指定した検証結果を返す補完サービスを作る]
    //   処理: [1: 出力WAVを書く 2: 指定の版と音素列で検証結果JSONを返す]
    //   引数: [version: 生成器版, expected: 指定文の音素列, recognized: 再認識の音素列, missing: 未録音音素, weak: 少数観測音素]
    //   戻り値: [差し替えワーカーを持つ PhonemeSupplementService]
    // }
    private static PhonemeSupplementService Service(string version, string[] expected, string[] recognized,
        string[] missing, string[] weak) => new(async (_, payload, token) =>
    {
        var input = JsonSerializer.SerializeToElement(payload);
        var path = input.GetProperty("output_path").GetString()!;
        TestProject.WriteWave(path);
        var reference = input.GetProperty("reference_audio_path").GetString()!;
        return JsonSerializer.SerializeToElement(new
        {
            generator_version = version,
            model_fingerprint = new string('a', 64),
            reference_sha256 = Convert.ToHexStringLower(SHA256.HashData(await File.ReadAllBytesAsync(reference, token))),
            audio_sha256 = Convert.ToHexStringLower(SHA256.HashData(await File.ReadAllBytesAsync(path, token))),
            recognized_text = "か",
            expected_phonemes = expected,
            recognized_phonemes = recognized,
            missing_phonemes = missing,
            weak_observed_phonemes = weak,
            speaker_similarity = 0.95,
            asr_avg_logprob = -0.1,
            no_speech_probability = 0.01,
            duration_sec = 3,
            rms = 0.1,
            clipping_ratio = 0,
            silence_ratio = 0.1,
            machine_passed = true,
            reasons = Array.Empty<string>()
        });
    });

    private static PhonemeSupplementService Plain() =>
        Service(PhonemeSupplementService.GeneratorVersion, ["k", "a"], ["k", "a"], ["k"], ["a"]);

    private static async Task<PhonemeSupplementCandidate> Accept(TestProject p, PhonemeSupplementService service)
    {
        var candidate = await service.GenerateAsync(
            p.Workspace, "spk_a", "reference", p.Workspace.RootPath, "話者A", "か", Token);
        await service.SetAcceptedAsync(p.Workspace, candidate.CandidateId, true, Token);
        return candidate;
    }

    [Fact]
    public async Task AcceptedCandidateSurvivesTranscriptCorrectionOfAnotherSegment()
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("reference"), p.Segment("weak", confidence: 0.50));
        var candidate = await Accept(p, Plain());
        var transcript = new TranscriptCorrectionService(
            (_, _, _) => Task.FromResult(JsonSerializer.SerializeToElement(new
            {
                review_version = TranscriptCorrectionService.ReviewVersion,
                candidate_transcript = "かき",
                candidate_phonemes = new[] { "k", "a", "k", "i" },
                confidence = 0.90,
                duration_sec = 2.0,
                changed = true,
                machine_passed = true,
                reasons = Array.Empty<string>()
            })),
            () => true);

        var view = await new AutoCorrectionService(p.DatasetRepository, new AutoCorrectionRepository(), transcript)
            .BuildAsync(p.Workspace, true, Token);

        Assert.Equal("かき", Assert.Single(view.Segments, x => x.SegmentId == "weak").Transcript);
        Assert.Contains(view.Segments, x => x.SegmentId == "generated_" + candidate.CandidateId);
    }

    [Fact]
    public async Task ManualEditDuringBuildDoesNotMixDatasetVersions()
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("reference"), p.Segment("weak", confidence: 0.50));
        var candidate = await Accept(p, Plain());
        // 補正の途中で参照区間の編集が保存される状況を作る。投影と候補の再検証は開始時の同じ版を使う。
        var transcript = new TranscriptCorrectionService(
            async (_, _, _) =>
            {
                var edited = p.Segment("reference");
                edited.Transcript = "き";
                await p.SeedAsync(edited, p.Segment("weak", confidence: 0.50));
                return JsonSerializer.SerializeToElement(new
                {
                    review_version = TranscriptCorrectionService.ReviewVersion,
                    candidate_transcript = "かき",
                    candidate_phonemes = new[] { "k", "a", "k", "i" },
                    confidence = 0.90,
                    duration_sec = 2.0,
                    changed = true,
                    machine_passed = true,
                    reasons = Array.Empty<string>()
                });
            },
            () => true);

        var view = await new AutoCorrectionService(p.DatasetRepository, new AutoCorrectionRepository(), transcript)
            .BuildAsync(p.Workspace, true, Token);

        Assert.NotEqual("き", Assert.Single(view.Segments, x => x.SegmentId == "reference").Transcript);
        Assert.Contains(view.Segments, x => x.SegmentId == "generated_" + candidate.CandidateId);
    }

    [Fact]
    public async Task DevoicedVowelsAreCountedWithTheirVoicedVowels()
    {
        using var p = new TestProject();
        var reference = p.Segment("reference");
        foreach (var phone in new[] { "U", "u", "I" })
            reference.Phonemes.Add(new() { Phoneme = phone, StartSec = 0, EndSec = 1, Confidence = 0.95 });
        await p.SeedAsync(reference);

        var counts = PhonemeSupplementService.ObservedPhoneCounts(
            (await p.DatasetRepository.LoadAsync(p.Workspace, Token))!, "spk_a");

        Assert.Equal(2, counts["u"]);
        Assert.Equal(1, counts["i"]);
        Assert.False(counts.ContainsKey("U"));
        Assert.False(counts.ContainsKey("I"));
    }

    [Fact]
    public async Task CurrentCandidateMatchesDevoicedAndVoicedVowels()
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("reference"));
        var service = Service(PhonemeSupplementService.GeneratorVersion, ["s", "U"], ["s", "u"], ["s", "u"], []);
        var candidate = await Accept(p, service);

        var view = await p.Correction().BuildAsync(p.Workspace, true, Token);

        Assert.Contains(view.Segments, x => x.SegmentId == "generated_" + candidate.CandidateId);
    }

    [Fact]
    public async Task VersionTwoCandidateKeepsItsRawPhonemeRule()
    {
        using var p = new TestProject();
        var reference = p.Segment("reference");
        reference.Phonemes.Add(new() { Phoneme = "u", StartSec = 0, EndSec = 1, Confidence = 0.95 });
        await p.SeedAsync(reference);
        // 旧版2は U を u と別の音素として数え、U を未録音として記録していた。
        var service = Service(PhonemeSupplementService.RawPhoneGeneratorVersion,
            ["U", "a"], ["U", "a"], ["U"], ["a"]);
        var candidate = await Accept(p, service);

        var view = await p.Correction().BuildAsync(p.Workspace, true, Token);

        Assert.Contains(view.Segments, x => x.SegmentId == "generated_" + candidate.CandidateId);
    }

    [Fact]
    public async Task NullHashInStoredCandidateIsReportedAsInvalidData()
    {
        using var p = new TestProject();
        await p.SeedAsync(p.Segment("reference"));
        var service = Plain();
        var candidate = await service.GenerateAsync(
            p.Workspace, "spk_a", "reference", p.Workspace.RootPath, "話者A", "か", Token);
        var path = Path.Combine(
            p.Workspace.FeaturesPath, "phoneme-supplements", candidate.CandidateId, "candidate.json");
        var json = await File.ReadAllTextAsync(path, Token);
        await File.WriteAllTextAsync(path, json.Replace('"' + new string('a', 64) + '"', "null"), Token);

        await Assert.ThrowsAsync<InvalidDataException>(() =>
            service.SetAcceptedAsync(p.Workspace, candidate.CandidateId, true, Token));
    }
}

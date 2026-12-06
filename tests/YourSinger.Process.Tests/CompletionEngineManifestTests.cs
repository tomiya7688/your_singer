using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Data.Processing;

namespace YourSinger.Process.Tests;

// Python worker の補完・補正の結果（snake_case JSON）を読み、契約の語彙と不変条件を確認する。架空の合成データだけを使う。
public sealed class CompletionEngineManifestTests
{
    private const string Digest = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef";

    private const string OnManifest = """
    {"enabled":__ENABLED__,"engine_version":"completion-engine-v1","input_fingerprint":"__DIGEST__","dataset_fingerprint":"__DIGEST__",
     "segments":[
       {"segment_id":"s1","speaker_id":"spk","domain":"talk","generated":false,"state":"corrected","method":"robust-outlier-correction","application_status":"applied","weight_factor":0.75,"usable":true,"exclusion_reason":null,"reason_codes":["outlier_corrected:f0_median_hz"],
        "records":[{"segment_id":"s1","speaker_id":"spk","phoneme":null,"state":"corrected","method":"robust-outlier-correction","application_status":"applied","reason":"outlier_corrected:f0_median_hz","weight_factor":0.75,"original_value":290.0,"corrected_value":260.0,"estimated_value":null,"result_values":null,"confidence":{"value":0.8,"score_kind":"robust_z_excess","calibration_status":"uncalibrated"},"support_count":null}],
        "projected":{"f0_median_hz":260.0,"duration_s":0.5},"speaker_embedding":null},
       {"segment_id":"s2","speaker_id":"spk","domain":"talk","generated":false,"state":"rejected","method":"hard-exclusion","application_status":"applied","weight_factor":0.0,"usable":false,"exclusion_reason":"wrong_speaker","reason_codes":["wrong_speaker"],
        "records":[{"segment_id":"s2","speaker_id":"spk","phoneme":null,"state":"rejected","method":"hard-exclusion","application_status":"applied","reason":"wrong_speaker","weight_factor":0.0,"original_value":null,"corrected_value":null,"estimated_value":null,"result_values":null,"confidence":null,"support_count":null}],
        "projected":{},"speaker_embedding":null}
     ],
     "training_items":[{"segment_id":"s1","speaker_id":"spk","domain":"talk","state":"corrected","weight_factor":0.75,"projected":{"f0_median_hz":260.0,"duration_s":0.5},"speaker_embedding":null}],
     "estimates":[],
     "summary":{"states":{"observed":0,"weak_observed":0,"estimated":0,"corrected":1,"rejected":1},"exclusions":{"wrong_speaker":1},"speakers":{"spk":{"usable_segments":1,"sample_status":"small"}},"estimate_count":0}}
    """;

    // {
    //   責務: [Read: 文字列のJSONを worker 契約の型へ読む]
    //   引数: [json: 結果のJSON]
    //   戻り値: [manifest: 読み込んだ結果]
    // }
    private static CompletionEngineManifest Read(string json) =>
        JsonSerializer.Deserialize<CompletionEngineManifest>(json, new JsonSerializerOptions
        {
            PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower
        }) ?? throw new InvalidOperationException("読み込めませんでした。");

    // {
    //   責務: [Fixture: 指紋と ON/OFF を埋めた結果JSONを作る]
    //   引数: [enabled: ON(true)/OFF(false)]
    //   戻り値: [json: 結果のJSON]
    // }
    private static string Fixture(bool enabled = true) =>
        OnManifest.Replace("__DIGEST__", Digest).Replace("__ENABLED__", enabled ? "true" : "false");

    // {
    //   責務: [Valid_manifest_is_accepted: 正しいONの結果を読み、語彙と不変条件を満たすと確認する]
    // }
    [Fact]
    public void Valid_manifest_is_accepted()
    {
        var manifest = Read(Fixture());

        CompletionEngineManifestValidator.Validate(manifest);
        Assert.Equal(2, manifest.Segments.Count);
        Assert.Equal("uncalibrated", manifest.Segments[0].Records[0].Confidence!.CalibrationStatus);
        Assert.Equal(260.0, manifest.Segments[0].Projected["f0_median_hz"]);
    }

    // {
    //   責務: [Unknown_state_is_rejected: 語彙に無い状態を拒否する]
    // }
    [Fact]
    public void Unknown_state_is_rejected()
    {
        var json = Fixture().Replace("\"state\":\"corrected\"", "\"state\":\"bogus\"");

        Assert.Throws<InvalidDataException>(() => CompletionEngineManifestValidator.Validate(Read(json)));
    }

    // {
    //   責務: [Rejected_but_usable_is_rejected: 除外された区間が使用可能になっている結果を拒否する]
    // }
    [Fact]
    public void Rejected_but_usable_is_rejected()
    {
        var json = Fixture().Replace("\"usable\":false", "\"usable\":true");

        Assert.Throws<InvalidDataException>(() => CompletionEngineManifestValidator.Validate(Read(json)));
    }

    // {
    //   責務: [Training_items_must_match_usable_segments: 学習候補が使用可能な区間と一致しない結果を拒否する]
    // }
    [Fact]
    public void Training_items_must_match_usable_segments()
    {
        var json = Fixture().Replace("\"training_items\":[{\"segment_id\":\"s1\"", "\"training_items\":[{\"segment_id\":\"zz\"");

        Assert.Throws<InvalidDataException>(() => CompletionEngineManifestValidator.Validate(Read(json)));
    }

    // {
    //   責務: [Off_must_not_contain_corrections: OFFの結果に補正された区間があれば拒否する]
    // }
    [Fact]
    public void Off_must_not_contain_corrections()
    {
        Assert.Throws<InvalidDataException>(() => CompletionEngineManifestValidator.Validate(Read(Fixture(enabled: false))));
    }
}

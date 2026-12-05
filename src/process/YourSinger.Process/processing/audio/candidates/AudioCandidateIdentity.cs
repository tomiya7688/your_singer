using System.Security.Cryptography;
using System.Text.Json;
using YourSinger.Data.Models;

namespace YourSinger.Process.Processing.Audio.Candidates;

// {
//   "責務": "AudioCandidateIdentity: 保存順や表示順に依存しない候補IDと時間対応を決める",
//   "フィールド": []
// }
public static class AudioCandidateIdentity
{
    // {
    //   "責務": "CreateId: 元素材・親音声・生成方法・モデル版・設定・時間対応から候補IDを作る",
    //   "処理": ["1: 値を決まった順の配列にしてSHA-256を取る"],
    //   "引数": ["sourceId: 元素材ID", "sourceSha256: 基準音声hash", "candidate: 生成条件を持つ候補"],
    //   "戻り値": ["id: cand- で始まる識別子"]
    // }
    public static string CreateId(string sourceId, string sourceSha256, AudioCandidate candidate)
    {
        var transform = candidate.TimeTransform;
        object?[] parts =
        [
            sourceId, candidate.ParentAudioSha256 ?? sourceSha256, candidate.Method, candidate.ModelId,
            candidate.ModelRevision, candidate.SettingsSha256, transform.OffsetSamples, transform.ScaleNum, transform.ScaleDen
        ];
        var hash = SHA256.HashData(JsonSerializer.SerializeToUtf8Bytes(parts));
        return "cand-" + Convert.ToHexStringLower(hash)[..32];
    }

    // {
    //   "責務": "CreateTransform: 基準音声と候補の標本化周波数から約分した時間対応を作る",
    //   "処理": ["1: 基準÷候補の比を約分する"],
    //   "引数": ["canonicalRate: 基準の標本化周波数", "candidateRate: 候補の標本化周波数", "offsetSamples: 候補の先頭に当たる基準標本位置"],
    //   "戻り値": ["transform: 時間対応"],
    //   "エラー": ["周波数が正でないか開始位置が負の場合にArgumentOutOfRangeExceptionを送出する"]
    // }
    public static TimeTransform CreateTransform(int canonicalRate, int candidateRate, long offsetSamples = 0)
    {
        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(canonicalRate);
        ArgumentOutOfRangeException.ThrowIfNegativeOrZero(candidateRate);
        ArgumentOutOfRangeException.ThrowIfNegative(offsetSamples);
        var (a, b) = (canonicalRate, candidateRate);
        while (b != 0) (a, b) = (b, a % b);
        return new TimeTransform(offsetSamples, canonicalRate / a, candidateRate / a);
    }

    // {
    //   "責務": "ToCanonicalSample: 候補の標本位置を基準音声の標本位置へ戻す",
    //   "処理": ["1: 比を掛けて開始位置を足す"],
    //   "引数": ["transform: 時間対応", "candidateSample: 候補の標本位置"],
    //   "戻り値": ["sample: 基準の標本位置"]
    // }
    public static double ToCanonicalSample(TimeTransform transform, long candidateSample) =>
        transform.OffsetSamples + (double)candidateSample * transform.ScaleNum / transform.ScaleDen;
}

namespace YourSinger.Process.Processing.Singing;

// { 責務: [SingingEmotionDecision: 歌唱の感情(曲全体の強さ)を使うかの判定。Applied=false のとき Reason は使えない理由(使わない指定なら null)] }
public sealed record SingingEmotionDecision(bool Applied, double Strength, string? Reason);

// {
//   責務: [SingingEmotionGate: 曲全体で1本の「感情の強さ」を、書き出したDiffSingerモデルに適用できるか判定する]
//   処理: [1: 強さを0〜1で検査 2: 0・未指定なら従来どおり 3: 強さがあるのに variance(dsvariance)が無ければ、使えない理由を返す]
//   補足: [決定(2026-12-02): 歌唱の最初の形は、CeVIO AIのソングと同じ曲全体で1本の強さバー。感情の名前・感情別カーブは持たない。
//     強さを variance 曲線へどう写すかは聴き比べで決める(未実装・仮の値は作らない)。実モデルでの効果は未確認。設計: docs/design/v1-training/emotion-expression.md]
// }
public static class SingingEmotionGate
{
    // {
    //   責務: [Decide: 強さと書き出し済みモデルから、感情を使えるか決める]
    //   引数: [modelRoot: 書き出したDiffSingerモデルのフォルダ, strength: 曲全体の強さ(0〜1、null可)]
    //   戻り値: [判定。使わない指定(null・0)ではフォルダを調べず Applied=false・Reason=null]
    //   エラー: [強さが0〜1の範囲外・非有限のとき ArgumentOutOfRangeException]
    // }
    public static SingingEmotionDecision Decide(string modelRoot, double? strength)
    {
        if (strength is not { } value) return new(false, 0, null);
        if (!double.IsFinite(value) || value is < 0 or > 1)
            throw new ArgumentOutOfRangeException(nameof(strength), "感情の強さは0〜1にしてください。");
        if (value == 0) return new(false, 0, null);
        var variance = Path.Combine(modelRoot, "dsvariance");
        if (!Directory.Exists(variance) || !Directory.EnumerateFileSystemEntries(variance).Any())
            return new(false, value, "このモデルは感情表現の曲線(variance)を持たないため、感情の強さは使えません。強さを0にするか、varianceを含むモデルを使ってください。");
        return new(true, value, null);
    }
}

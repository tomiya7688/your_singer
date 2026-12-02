namespace YourSinger.Process.Processing.Singing;

// { 責務: [SingingEmotionDecision: 歌唱の感情(曲全体の強さ)を使うかの判定。Applied=false のとき Reason は使えない理由(使わない指定なら null)] }
public sealed record SingingEmotionDecision(bool Applied, double Strength, string? Reason);

// {
//   責務: [SingingEmotionGate: 曲全体で1本の「感情の強さ」を、書き出したDiffSingerモデルに適用できるか判定する]
//   処理: [1: 強さを0〜1で検査 2: 0・未指定なら従来どおり 3: 強さがあるのに variance(dsvariance)が無ければ、使えない理由を返す 4: 感情別カーブはバーと併用でき、感情名がモデルに無ければ置き換えず理由を返す]
//   補足: [決定(2026-12-02, 2026-12-03更新): 曲全体で1本の強さバー(CeVIO AIのソング型)と感情別カーブの両方を使えるようにする。
//     強さ・カーブを variance 曲線へどう写すか、同じ瞬間の重なり方は聴き比べで決める(未実装・仮の値は作らない)。実モデルでの効果は未確認。設計: docs/design/v1-training/emotion-expression.md]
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

    // {
    //   責務: [Decide: 曲全体のバーと感情別カーブの指定が、書き出し済みモデルに使えるか決める]
    //   引数: [modelRoot: 書き出したDiffSingerモデルのフォルダ, spec: 感情指定(null可), presetEmotions: モデルが感情カーブに対応できる感情名(未定義なら空)]
    //   戻り値: [判定。Strength は曲全体の強さ(無ければ0)。指定が全く無い場合はフォルダを調べず Applied=false・Reason=null]
    //   エラー: [強さが0〜1の範囲外・非有限、カーブの感情名が空・重複、点が無い、時刻が負・非有限・昇順でないとき例外。
    //     感情名が presetEmotions に無いときは別の感情へ置き換えず、理由つきで Applied=false]
    // }
    public static SingingEmotionDecision Decide(
        string modelRoot, SingingEmotionSpec? spec, IReadOnlyCollection<string> presetEmotions)
    {
        ArgumentNullException.ThrowIfNull(presetEmotions);
        var curves = spec?.Curves ?? [];
        ValidateCurves(curves);
        var bar = Decide(modelRoot, spec?.Overall);
        // 強さが0より大きい点を持つカーブだけが、実際に感情を使う指定になる。
        var active = curves.Where(c => c.Points.Any(p => p.Strength > 0)).ToList();
        if (active.Count == 0) return bar;
        var variance = Decide(modelRoot, 1);
        if (!variance.Applied) return new(false, bar.Strength, variance.Reason);
        var unknown = active
            .Select(c => c.Emotion)
            .FirstOrDefault(e => !presetEmotions.Contains(e, StringComparer.Ordinal));
        if (unknown is not null)
            return new(false, bar.Strength,
                $"このモデルには感情「{unknown}」の曲線がありません。別の感情へは置き換えず、使わないことにしました。");
        return new(true, bar.Strength, null);
    }

    // 感情別カーブの形(感情名・点・時刻の昇順・強さの範囲)を検査する。
    private static void ValidateCurves(IReadOnlyList<SingingEmotionCurve> curves)
    {
        var names = new HashSet<string>(StringComparer.Ordinal);
        foreach (var curve in curves)
        {
            if (string.IsNullOrWhiteSpace(curve.Emotion))
                throw new ArgumentException("感情カーブの感情名が空です。", nameof(curves));
            if (!names.Add(curve.Emotion))
                throw new ArgumentException($"感情「{curve.Emotion}」のカーブが重複しています。", nameof(curves));
            if (curve.Points.Count == 0)
                throw new ArgumentException($"感情「{curve.Emotion}」のカーブに点がありません。", nameof(curves));
            var previous = double.NegativeInfinity;
            foreach (var point in curve.Points)
            {
                if (!double.IsFinite(point.Seconds) || point.Seconds < 0 || point.Seconds <= previous)
                    throw new ArgumentException($"感情「{curve.Emotion}」の時刻は0以上の昇順にしてください。", nameof(curves));
                if (!double.IsFinite(point.Strength) || point.Strength is < 0 or > 1)
                    throw new ArgumentOutOfRangeException(nameof(curves), "感情の強さは0〜1にしてください。");
                previous = point.Seconds;
            }
        }
    }
}

namespace YourSinger.Process.Processing.Talk;

// { 責務: [EmotionRequest: 合成時に文や区間へ指定する感情と強さ] }
public sealed record EmotionRequest(string? Emotion, double? Strength);

// { 責務: [EmotionStyleSelection: 合成に使うスタイル名と重み。Applied=false は感情を使わず従来どおりの合成] }
public sealed record EmotionStyleSelection(bool Applied, string? StyleName, double Weight);

// {
//   責務: [EmotionStyleSelector: 「感情+強さ」の指定を、モデルが持つスタイルの選択と重みに決める]
//   処理: [1: 指定なし・強さ0なら感情を使わない 2: 強さを0〜1で検査 3: 感情名がモデルに無ければ置き換えず失敗にする]
//   補足: [設計の決定(2026-11-29): 感情+強さの組で指定し、比率の正規化はしない。強さ0は従来と同じ結果。設計: docs/design/v1-training/emotion-expression.md]
// }
public static class EmotionStyleSelector
{
    public static readonly EmotionStyleSelection NotApplied = new(false, null, 0);

    // {
    //   責務: [Select: 指定された感情と強さから、使うスタイルと重みを決める]
    //   引数: [availableEmotions: そのモデルが持つ感情別スタイル名, request: 指定(null・感情なし・強さ0・強さ未指定は「使わない」)]
    //   戻り値: [選択結果。使わない場合は Applied=false]
    //   エラー: [強さが0〜1の範囲外・非有限のとき ArgumentOutOfRangeException。感情名がモデルに無いとき InvalidOperationException(近い別の感情へは置き換えない)]
    // }
    public static EmotionStyleSelection Select(IReadOnlyCollection<string> availableEmotions, EmotionRequest? request)
    {
        ArgumentNullException.ThrowIfNull(availableEmotions);
        if (request is null || string.IsNullOrWhiteSpace(request.Emotion)) return NotApplied;
        if (request.Strength is not { } strength) return NotApplied;
        if (!double.IsFinite(strength) || strength is < 0 or > 1)
            throw new ArgumentOutOfRangeException(nameof(request), "感情の強さは0〜1にしてください。");
        if (strength == 0) return NotApplied;
        if (!availableEmotions.Contains(request.Emotion, StringComparer.Ordinal))
            throw new InvalidOperationException(
                $"このモデルには感情「{request.Emotion}」がありません。別の感情へは置き換えず、合成を止めました。");
        return new(true, request.Emotion, strength);
    }
}

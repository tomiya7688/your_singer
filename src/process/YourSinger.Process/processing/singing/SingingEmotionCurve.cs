namespace YourSinger.Process.Processing.Singing;

// { 責務: [SingingEmotionPoint: 感情カーブの1点。時刻(秒)と、その時点の強さ(0〜1)] }
public sealed record SingingEmotionPoint(double Seconds, double Strength);

// { 責務: [SingingEmotionCurve: 1つの感情の強さが時間とともに変わる様子。点は時刻の昇順で、点の間は直線でつなぐ] }
public sealed record SingingEmotionCurve(string Emotion, IReadOnlyList<SingingEmotionPoint> Points);

// {
//   責務: [SingingEmotionSpec: 歌唱の感情指定。曲全体の1本のバー(Overall)と、感情別カーブ(Curves)のどちらも、または両方を持てる]
//   フィールド: [Overall: 曲全体の強さ(0〜1、null=指定なし), Curves: 感情別カーブ(空=指定なし)]
//   補足: [決定(2026-12-03): バーとカーブの両方を使えるようにする。同じ瞬間の合成規則(重なり方)は聴き比べで決めるため、ここでは検査と受け渡しだけを行う]
// }
public sealed record SingingEmotionSpec(double? Overall = null, IReadOnlyList<SingingEmotionCurve>? Curves = null);

using YourSinger.Process.Processing.Singing;

namespace YourSinger.Process.Tests;

// 歌唱の感情別カーブ(曲全体のバーと併用できる)の判定を確認する。実モデルでの効果は別(未確認)。
public sealed class SingingEmotionCurveGateTests : IDisposable
{
    private static readonly string[] Presets = ["嬉しい"];
    private readonly string _root = Directory.CreateTempSubdirectory("ys-sing-curve-").FullName;

    public void Dispose() => Directory.Delete(_root, true);

    private void AddVariance()
    {
        var dir = Directory.CreateDirectory(Path.Combine(_root, "dsvariance")).FullName;
        File.WriteAllText(Path.Combine(dir, "variance.onnx"), "x");
    }

    private static SingingEmotionCurve Curve(string emotion, params (double t, double s)[] points) =>
        new(emotion, [.. points.Select(p => new SingingEmotionPoint(p.t, p.s))]);

    private SingingEmotionDecision Decide(SingingEmotionSpec? spec) => SingingEmotionGate.Decide(_root, spec, Presets);

    [Fact]
    public void BarAndCurveTogether_AreApplied()
    {
        AddVariance();
        var spec = new SingingEmotionSpec(0.5, [Curve("嬉しい", (0, 0), (2, 1))]);
        Assert.Equal(new SingingEmotionDecision(true, 0.5, null), Decide(spec));
    }

    [Fact]
    public void CurveOnly_IsApplied_WithZeroBar()
    {
        AddVariance();
        Assert.Equal(new SingingEmotionDecision(true, 0, null), Decide(new(null, [Curve("嬉しい", (0, 0.2))])));
    }

    [Fact]
    public void CurveWithoutVariance_ExplainsWhy()
    {
        var decision = Decide(new(null, [Curve("嬉しい", (0, 1))]));
        Assert.False(decision.Applied);
        Assert.Contains("variance", decision.Reason);
    }

    [Fact]
    public void UnknownEmotion_IsNotSubstituted()
    {
        AddVariance();
        var decision = Decide(new(null, [Curve("怒り", (0, 1))]));
        Assert.False(decision.Applied);
        Assert.Contains("怒り", decision.Reason);
    }

    [Fact]
    public void AllZeroCurve_IsNoEmotion_AndDoesNotTouchTheFolder() =>
        Assert.Equal(new SingingEmotionDecision(false, 0, null), Decide(new(null, [Curve("怒り", (0, 0), (1, 0))])));

    [Fact]
    public void NullSpec_MeansNoEmotion() =>
        Assert.Equal(new SingingEmotionDecision(false, 0, null), Decide(null));

    [Fact]
    public void BarOnly_UsesTheBarRule()
    {
        AddVariance();
        Assert.Equal(new SingingEmotionDecision(true, 0.3, null), Decide(new SingingEmotionSpec(0.3)));
    }

    [Fact]
    public void InvalidCurves_AreRejected()
    {
        Assert.Throws<ArgumentException>(() => Decide(new(null, [Curve("", (0, 1))])));
        Assert.Throws<ArgumentException>(() => Decide(new(null, [Curve("嬉しい", (0, 1)), Curve("嬉しい", (0, 1))])));
        Assert.Throws<ArgumentException>(() => Decide(new(null, [new("嬉しい", [])])));
        Assert.Throws<ArgumentException>(() => Decide(new(null, [Curve("嬉しい", (1, 0), (1, 1))])));
        Assert.Throws<ArgumentException>(() => Decide(new(null, [Curve("嬉しい", (-1, 0))])));
        Assert.Throws<ArgumentOutOfRangeException>(() => Decide(new(null, [Curve("嬉しい", (0, 1.5))])));
    }
}

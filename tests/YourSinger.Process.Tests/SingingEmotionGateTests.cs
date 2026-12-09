using YourSinger.Process.Processing.Singing;

namespace YourSinger.Process.Tests;

// 歌唱の感情(曲全体の強さ)を使えるかの判定を確認する。実モデルでの効果は別(未確認)。
public sealed class SingingEmotionGateTests : IDisposable
{
    private readonly string _root = Directory.CreateTempSubdirectory("ys-sing-emo-").FullName;

    public void Dispose() => Directory.Delete(_root, true);

    private void AddVariance()
    {
        var dir = Directory.CreateDirectory(Path.Combine(_root, "dsvariance")).FullName;
        File.WriteAllText(Path.Combine(dir, "variance.onnx"), "x");
    }

    [Fact]
    public void NoStrengthOrZero_IsNotAppliedWithoutReason_AndDoesNotTouchTheFolder()
    {
        var missing = Path.Combine(_root, "none");
        Assert.Equal(new SingingEmotionDecision(false, 0, null), SingingEmotionGate.Decide(missing, null));
        Assert.Equal(new SingingEmotionDecision(false, 0, null), SingingEmotionGate.Decide(missing, 0));
    }

    [Fact]
    public void StrengthWithVariance_IsApplied()
    {
        AddVariance();
        Assert.Equal(new SingingEmotionDecision(true, 0.4, null), SingingEmotionGate.Decide(_root, 0.4));
    }

    [Fact]
    public void StrengthWithoutVariance_ExplainsWhy()
    {
        var decision = SingingEmotionGate.Decide(_root, 0.4);
        Assert.False(decision.Applied);
        Assert.Contains("variance", decision.Reason);
    }

    [Fact]
    public void EmptyVarianceFolder_CountsAsMissing()
    {
        Directory.CreateDirectory(Path.Combine(_root, "dsvariance"));
        Assert.False(SingingEmotionGate.Decide(_root, 1).Applied);
    }

    [Theory]
    [InlineData(-0.1)]
    [InlineData(1.1)]
    [InlineData(double.NaN)]
    public void OutOfRange_Throws(double strength) =>
        Assert.Throws<ArgumentOutOfRangeException>(() => SingingEmotionGate.Decide(_root, strength));
}

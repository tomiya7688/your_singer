using YourSinger.Process.Processing.Talk;

namespace YourSinger.Process.Tests;

// 感情+強さの指定からスタイルを選ぶ規則を確認する。実際の音声の変化は未評価。
public sealed class EmotionStyleSelectorTests
{
    private static readonly string[] Available = ["嬉しい", "怒り"];

    [Fact]
    public void NoRequest_EmptyEmotion_MissingOrZeroStrength_MeanNotApplied()
    {
        Assert.False(EmotionStyleSelector.Select(Available, null).Applied);
        Assert.False(EmotionStyleSelector.Select(Available, new(null, 0.8)).Applied);
        Assert.False(EmotionStyleSelector.Select(Available, new(" ", 0.8)).Applied);
        Assert.False(EmotionStyleSelector.Select(Available, new("嬉しい", null)).Applied);
        Assert.False(EmotionStyleSelector.Select(Available, new("嬉しい", 0)).Applied);
    }

    [Fact]
    public void ZeroStrength_DoesNotRequireTheEmotionToExist()
    {
        // 強さ0は感情を使わない指定なので、未登録の感情名でも従来どおりの合成になる。
        Assert.False(EmotionStyleSelector.Select(Available, new("驚き", 0)).Applied);
    }

    [Fact]
    public void ValidRequest_SelectsTheStyleWithTheStrengthAsWeight()
    {
        var selection = EmotionStyleSelector.Select(Available, new("怒り", 0.6));
        Assert.True(selection.Applied);
        Assert.Equal("怒り", selection.StyleName);
        Assert.Equal(0.6, selection.Weight);
    }

    [Fact]
    public void UnknownEmotion_IsRefusedNotSubstituted()
    {
        var error = Assert.Throws<InvalidOperationException>(() => EmotionStyleSelector.Select(Available, new("驚き", 0.5)));
        Assert.Contains("置き換えず", error.Message);
    }

    [Theory]
    [InlineData(-0.1)]
    [InlineData(1.1)]
    [InlineData(double.NaN)]
    [InlineData(double.PositiveInfinity)]
    public void StrengthOutsideZeroToOne_IsRejected(double strength)
    {
        Assert.Throws<ArgumentOutOfRangeException>(() => EmotionStyleSelector.Select(Available, new("嬉しい", strength)));
    }
}

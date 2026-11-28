using YourSinger.Data.Processing;
using YourSinger.Process.Processing.Talk;

namespace YourSinger.Process.Tests;

// 感情別スタイルの指定をTrainerへ渡す形に解決する部分を確認する。Trainer側のスタイル作成は未実装。
public sealed class EmotionStylePayloadTests
{
    private static readonly string Root = Path.Combine(Path.GetTempPath(), "ys-emotion-payload");

    private static EmotionStylePlan Plan(params string[] audio) =>
        new([new("嬉しい", [.. audio.Select((_, i) => $"s{i}")], audio)], [new("怒り", 1, "足りません")], 0);

    [Fact]
    public void Styles_AreResolvedInsideTheWorkspace_AndSkippedEmotionsAreNotSent()
    {
        var resolved = StyleBertVits2TrainerService.ResolveEmotionStyles(new ProjectWorkspace(Root), Plan("segments/a.wav"));
        var style = Assert.Single(resolved);
        Assert.Equal("嬉しい", style.name);
        Assert.Equal([Path.Combine(Path.GetFullPath(Root), "segments", "a.wav")], style.audio_paths);
    }

    [Fact]
    public void NoPlan_MeansNothingIsSent()
    {
        Assert.Empty(StyleBertVits2TrainerService.ResolveEmotionStyles(new ProjectWorkspace(Root), null));
    }

    [Fact]
    public void AudioOutsideTheWorkspace_IsRejected()
    {
        Assert.Throws<InvalidOperationException>(() =>
            StyleBertVits2TrainerService.ResolveEmotionStyles(new ProjectWorkspace(Root), Plan("../outside/a.wav")));
    }
}

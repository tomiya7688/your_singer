using YourSinger.Process.Processing.Dataset;

namespace YourSinger.Process.Tests;

// 自動補完・補正のON/OFF説明文が、ONとOFFを区別でき、効果を断定しないことを確認する。架空の文字列だけを使う。
public sealed class AutoCorrectionDescriptionTests
{
    // {
    //   責務: [On_and_off_descriptions_are_distinct: ONとOFFの説明文が異なり、どちらも自動補完・補正に触れる]
    // }
    [Fact]
    public void On_and_off_descriptions_are_distinct()
    {
        Assert.NotEqual(
            AutoCorrectionDescriptionPresenter.OnDescription,
            AutoCorrectionDescriptionPresenter.OffDescription
        );
        Assert.Contains("自動補完・補正", AutoCorrectionDescriptionPresenter.Describe(true));
        Assert.Contains("自動補完・補正", AutoCorrectionDescriptionPresenter.Describe(false));
    }

    // {
    //   責務: [Descriptions_do_not_assert_simple_superiority: 「本人らしさが下がる」「必ず本人に近い」などの断定を含まない]
    // }
    [Fact]
    public void Descriptions_do_not_assert_simple_superiority()
    {
        string[] forbidden = ["本人らしさが下がる", "必ず本人に近い", "必ず良くなる", "必ず悪くなる", "必ず劣化する"];
        foreach (var description in Descriptions())
            foreach (var word in forbidden)
                Assert.DoesNotContain(word, description);
    }

    // {
    //   責務: [On_description_explains_estimation_and_difference: ONの説明が、補正・推定と録音との違いに触れる]
    // }
    [Fact]
    public void On_description_explains_estimation_and_difference()
    {
        var description = AutoCorrectionDescriptionPresenter.Describe(true);

        Assert.Contains("補正", description);
        Assert.Contains("推定", description);
        Assert.Contains("録音", description);
    }

    // {
    //   責務: [Off_description_explains_observed_first: OFFの説明が、観測データを優先して補正・推定を含めないと書く]
    // }
    [Fact]
    public void Off_description_explains_observed_first()
    {
        var description = AutoCorrectionDescriptionPresenter.Describe(false);

        Assert.Contains("観測データを優先", description);
        Assert.Contains("補正や推定を含めません", description);
    }

    // {
    //   責務: [Descriptions_tell_that_source_is_not_rewritten: ON/OFFのどちらでも、もとの録音を書き換えないと伝える]
    // }
    [Fact]
    public void Descriptions_tell_that_source_is_not_rewritten()
    {
        foreach (var description in Descriptions())
            Assert.Contains("もとの録音ファイルは書き換えません", description);
    }

    // {
    //   責務: [_descriptions: ONとOFFの両方の説明文を返す]
    //   戻り値: [descriptions: 画面に出す2つの説明文]
    // }
    private static string[] Descriptions() =>
        [AutoCorrectionDescriptionPresenter.Describe(true), AutoCorrectionDescriptionPresenter.Describe(false)];
}

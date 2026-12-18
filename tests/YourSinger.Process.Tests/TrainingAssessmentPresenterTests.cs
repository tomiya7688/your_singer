using YourSinger.Data.Models;
using YourSinger.Process.Processing.Dataset;

namespace YourSinger.Process.Tests;

// { 責務: [TrainingAssessmentPresenterTests: 4区分の件数・未計測を0%と見せない表示・理由の日本語化を確認する] }
public sealed class TrainingAssessmentPresenterTests
{
    private static TrainingAssessmentItem Item(string id, string eligibility, double? q, string qStatus, double weight,
        params string[] reasons) => new()
        {
            SegmentId = id,
            Eligibility = eligibility,
            ReasonCodes = [.. reasons],
            Quality = new TrainingQualityAssessment { Value = q, Status = qStatus, Components = [] },
            Utility = new TrainingUtilityAssessment { Value = null, Status = ConfidenceStatus.Unavailable, ReasonCodes = [] },
            RawWeight = weight,
            TrainingWeight = weight
        };

    // {
    //   責務: [ItemWithUtility: 品質と有用度を指定できる区間評価を作る(テスト用)]
    //   引数: [id: SegmentId, eligibility: 適格性, q/qStatus: 品質の値と状態, u/uStatus: 有用度の値と状態, weight: 学習重み, reasons: reason_codes]
    //   戻り値: [item: 区間評価]
    // }
    private static TrainingAssessmentItem ItemWithUtility(string id, string eligibility, double? q, string qStatus,
        double? u, string uStatus, double weight, params string[] reasons) => new()
        {
            SegmentId = id,
            Eligibility = eligibility,
            ReasonCodes = [.. reasons],
            Quality = new TrainingQualityAssessment { Value = q, Status = qStatus, Components = [] },
            Utility = new TrainingUtilityAssessment { Value = u, Status = uStatus, ReasonCodes = [] },
            RawWeight = weight,
            TrainingWeight = weight
        };

    private static TrainingAssessmentRecord Record(params TrainingAssessmentItem[] items) => RecordFor("singing", items);

    // {
    //   責務: [RecordFor: 用途(talk/singing)を指定して区間評価のレコードを作る(テスト用)]
    //   引数: [target: 用途, items: 区間評価の並び]
    //   戻り値: [record: 評価レコード]
    // }
    private static TrainingAssessmentRecord RecordFor(string target, params TrainingAssessmentItem[] items) => new()
    {
        SchemaVersion = "1",
        PolicyVersion = "p",
        JobId = "j",
        SpeakerId = "s",
        Target = target,
        SourceDatasetFingerprint = "fp",
        Items = [.. items]
    };

    [Fact]
    public void ItemsAreCountedIntoFourCategoriesAndLowQualityIsNotExcluded()
    {
        var counts = TrainingAssessmentPresenter.Count(Record(
            Item("a", "eligible", 0.9, ConfidenceStatus.Measured, 1.2),
            Item("b", "eligible", 0.2, ConfidenceStatus.Measured, 0.4),
            Item("c", "eligible", null, ConfidenceStatus.Unavailable, 0.8),
            Item("d", "needs_review", 0.9, ConfidenceStatus.Measured, 0, "speaker_unconfirmed"),
            Item("e", "excluded", 0.9, ConfidenceStatus.Measured, 0, "user_excluded")));
        Assert.Equal(new TrainingAssessmentCounts("singing", 2, 1, 1, 1), counts);
        Assert.Equal("歌唱: 採用 2件 / 低品質だが採用 1件 / 要確認 1件 / 除外 1件", TrainingAssessmentPresenter.Summarize(counts));
    }

    [Fact]
    public void UnmeasuredValuesAreNeverShownAsZeroPercentAndReasonsAreJapanese()
    {
        var unmeasured = TrainingAssessmentPresenter.Describe(Item("c", "eligible", null, ConfidenceStatus.Unavailable, 0.8));
        Assert.Contains("品質 未計測", unmeasured);
        Assert.DoesNotContain("0%", unmeasured);
        Assert.Contains("品質 未校正", TrainingAssessmentPresenter.Describe(Item("u", "eligible", 0.7, ConfidenceStatus.Uncalibrated, 1)));
        var low = TrainingAssessmentPresenter.Describe(Item("b", "eligible", 0.2, ConfidenceStatus.Measured, 0.4, "rare_phoneme"));
        Assert.Contains("低品質だが採用", low);
        Assert.Contains("品質 スコア 0.20", low);
        Assert.Contains("重み 0.40", low);
        Assert.Contains("理由: 珍しい音素を含む", low);
    }

    [Fact]
    public void LowQualityButHighUtilityStaysAdoptedWithPositiveWeight()
    {
        // 品質は低いが有用度が高い区間は、除外せず重みを持って低品質採用に数える。
        var item = ItemWithUtility("h", "eligible", 0.1, ConfidenceStatus.Measured, 0.95, ConfidenceStatus.Measured, 0.7);
        var counts = TrainingAssessmentPresenter.Count(Record(item));
        Assert.Equal(new TrainingAssessmentCounts("singing", 0, 1, 0, 0), counts);
        var line = TrainingAssessmentPresenter.Describe(item);
        Assert.Contains("低品質だが採用", line);
        Assert.Contains("有用度 スコア 0.95", line);
        Assert.Contains("重み 0.70", line);
        Assert.DoesNotContain("除外", line);
    }

    [Fact]
    public void MeasuredZeroQualityIsLowQualityButUncalibratedLowValueIsNot()
    {
        // 測定済みの0は低品質として扱う。未校正の値は低品質の判定に使わない。
        var measuredZero = Item("z", "eligible", 0.0, ConfidenceStatus.Measured, 0.3);
        var uncalibrated = Item("u", "eligible", 0.05, ConfidenceStatus.Uncalibrated, 1.0);
        var counts = TrainingAssessmentPresenter.Count(Record(measuredZero, uncalibrated));
        Assert.Equal(new TrainingAssessmentCounts("singing", 1, 1, 0, 0), counts);
        Assert.Contains("品質 スコア 0.00", TrainingAssessmentPresenter.Describe(measuredZero));
        var line = TrainingAssessmentPresenter.Describe(uncalibrated);
        Assert.Contains(": 採用 /", line);
        Assert.Contains("品質 未校正", line);
        Assert.DoesNotContain("低品質だが採用", line);
    }

    [Fact]
    public void LegacyUnknownQualityIsShownAsUnknownNotAsPercentage()
    {
        // 旧形式で品質が不明な区間は、値があっても数値を出さず「旧形式(不明)」と示す。
        var item = Item("l", "eligible", 0.1, ConfidenceStatus.LegacyUnknown, 1.0, "rare_phoneme");
        Assert.Equal(new TrainingAssessmentCounts("singing", 1, 0, 0, 0), TrainingAssessmentPresenter.Count(Record(item)));
        var line = TrainingAssessmentPresenter.Describe(item);
        Assert.Contains("品質 旧形式(不明)", line);
        Assert.DoesNotContain("10%", line);
    }

    [Fact]
    public void NeedsReviewAndUserExclusionAreSeparatedWithJapaneseReasons()
    {
        // 要確認は採用に数えず、利用者が除外した区間は「利用者が除外」の理由を出す。
        var review = Item("r", "needs_review", 0.9, ConfidenceStatus.Measured, 0, "speaker_unconfirmed");
        var overridden = ItemWithUtility("o", "excluded", 0.9, ConfidenceStatus.Measured, 0.8, ConfidenceStatus.Measured, 0, "user_excluded");
        Assert.Equal(new TrainingAssessmentCounts("singing", 0, 0, 1, 1), TrainingAssessmentPresenter.Count(Record(review, overridden)));
        Assert.Contains("要確認", TrainingAssessmentPresenter.Describe(review));
        Assert.Contains("理由: 話者が未確認", TrainingAssessmentPresenter.Describe(review));
        var line = TrainingAssessmentPresenter.Describe(overridden);
        Assert.Contains("o: 除外", line);
        Assert.Contains("理由: 利用者が除外", line);
    }

    [Fact]
    public void TalkAndSingingAreCountedPerTargetWithSeparateLabels()
    {
        // 用途ごとに件数を分け、要約の先頭ラベルを talk は「トーク」、singing は「歌唱」にする。
        var talk = RecordFor("talk",
            Item("t1", "eligible", 0.9, ConfidenceStatus.Measured, 1.0),
            Item("t2", "eligible", 0.3, ConfidenceStatus.Measured, 0.5),
            Item("t3", "excluded", 0.9, ConfidenceStatus.Measured, 0, "wrong_speaker"));
        var singing = RecordFor("singing",
            Item("s1", "needs_review", 0.9, ConfidenceStatus.Measured, 0, "alignment_required"));

        var talkCounts = TrainingAssessmentPresenter.Count(talk);
        var singingCounts = TrainingAssessmentPresenter.Count(singing);
        Assert.Equal(new TrainingAssessmentCounts("talk", 1, 1, 0, 1), talkCounts);
        Assert.Equal(new TrainingAssessmentCounts("singing", 0, 0, 1, 0), singingCounts);
        Assert.Equal("トーク: 採用 1件 / 低品質だが採用 1件 / 要確認 0件 / 除外 1件", TrainingAssessmentPresenter.Summarize(talkCounts));
        Assert.Equal("歌唱: 採用 0件 / 低品質だが採用 0件 / 要確認 1件 / 除外 0件", TrainingAssessmentPresenter.Summarize(singingCounts));
    }
}

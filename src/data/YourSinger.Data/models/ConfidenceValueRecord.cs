namespace YourSinger.Data.Models;

// {
//   責務: [ConfidenceValue: 一つの信頼度を raw値・score_kind・校正状態・版・校正データと結んで保持する]
//   フィールド: [
//     RawScore: モデルの生スコア(未計測はnull。測定済の0とは別物),
//     ScoreKind: スコアの種類(異種比較の禁止に使う),
//     CalibrationStatus: ConfidenceStatus の一つ(measured は校正済み、D-20),
//     ModelRevision: 生成モデルまたは資源の版(不明はnull),
//     CalibrationDatasetId: 校正に使ったデータID(measured の時だけ必須),
//     CalibrationDomain: 校正が対象とした領域(歌唱・発話など)
//   ]
//   補足: [Python側 confidence_contract.ConfidenceValue と同じ組合せ規則。確率と名乗るのは校正済みの時だけ。]
// }
public sealed class ConfidenceValue
{
    public double? RawScore { get; init; }
    public required string ScoreKind { get; init; }
    public required string CalibrationStatus { get; init; }
    public string? ModelRevision { get; init; }
    public string? CalibrationDatasetId { get; init; }
    public string? CalibrationDomain { get; init; }

    // 旧形式の信頼度状態を学習側の語彙へ変換する対応表(D-20)。calibrated は measured と同じ意味。
    private static readonly IReadOnlyDictionary<string, string> LegacyStatusMap =
        new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["calibrated"] = ConfidenceStatus.Measured,
            [ConfidenceStatus.Measured] = ConfidenceStatus.Measured,
            [ConfidenceStatus.Uncalibrated] = ConfidenceStatus.Uncalibrated,
            [ConfidenceStatus.Unavailable] = ConfidenceStatus.Unavailable
        };

    // {
    //   責務: [Create: 値・状態・校正データIDの組合せが矛盾しないことを確かめて信頼度を作る]
    //   処理: [
    //     1: 校正状態の語彙と score_kind の有無を確認する
    //     2: raw値が有限か確認する
    //     3: 値の有無と状態の組合せを照合する(未計測は unavailable か legacy_unknown)
    //     4: 測定済(校正済)には校正データIDを要求する
    //   ]
    //   引数: [
    //     rawScore: 生スコア(未計測はnull),
    //     scoreKind: スコアの種類,
    //     calibrationStatus: ConfidenceStatus の一つ,
    //     modelRevision: モデル版(不明はnull),
    //     calibrationDatasetId: 校正データID(measured の時は必須),
    //     calibrationDomain: 校正領域(無ければnull)
    //   ]
    //   戻り値: [value: 検証済みの信頼度]
    //   エラー: [矛盾する組合せは ArgumentException で拒否する]
    // }
    public static ConfidenceValue Create(
        double? rawScore, string scoreKind, string calibrationStatus,
        string? modelRevision = null, string? calibrationDatasetId = null, string? calibrationDomain = null)
    {
        if (!TrainingAssessmentVocabulary.Statuses.Contains(calibrationStatus))
            throw new ArgumentException($"校正状態の語彙に無い値です: {calibrationStatus}", nameof(calibrationStatus));
        if (string.IsNullOrWhiteSpace(scoreKind))
            throw new ArgumentException("score_kind が空です。", nameof(scoreKind));
        if (rawScore is { } raw)
        {
            if (!double.IsFinite(raw))
                throw new ArgumentException("raw_score は有限の数値である必要があります。", nameof(rawScore));
            if (calibrationStatus is ConfidenceStatus.Unavailable or ConfidenceStatus.Invalid)
                throw new ArgumentException("算出不可・無効の状態に数値を持たせることはできません。", nameof(rawScore));
        }
        else if (calibrationStatus is not (ConfidenceStatus.Unavailable or ConfidenceStatus.LegacyUnknown))
        {
            throw new ArgumentException("未計測の値は unavailable または legacy_unknown として扱います。", nameof(rawScore));
        }
        if (calibrationStatus == ConfidenceStatus.Measured && string.IsNullOrWhiteSpace(calibrationDatasetId))
            throw new ArgumentException("測定済（校正済）の値には校正データIDが必要です。", nameof(calibrationDatasetId));

        return new ConfidenceValue
        {
            RawScore = rawScore,
            ScoreKind = scoreKind,
            CalibrationStatus = calibrationStatus,
            ModelRevision = modelRevision,
            CalibrationDatasetId = calibrationDatasetId,
            CalibrationDomain = calibrationDomain
        };
    }

    // {
    //   責務: [MapLegacyStatus: 旧形式の信頼度状態を学習側の語彙へ変換する]
    //   処理: [
    //     1: 対応表にあればその語彙を返す
    //     2: 欠落は判別不能として legacy_unknown にする
    //     3: 未知の値は invalid にする
    //   ]
    //   引数: [legacy: 旧記録の状態文字列(無ければnull)]
    //   戻り値: [status: ConfidenceStatus の一つ]
    // }
    public static string MapLegacyStatus(string? legacy)
    {
        if (legacy is null) return ConfidenceStatus.LegacyUnknown;
        return LegacyStatusMap.TryGetValue(legacy, out var status) ? status : ConfidenceStatus.Invalid;
    }

    // {
    //   責務: [FromLegacy: 旧記録を判別不能な状態として読み、欠けた項目で落とさない]
    //   処理: [
    //     1: 旧い状態名を語彙へ変換する
    //     2: 生スコアが無いのに invalid なら legacy_unknown にする
    //     3: score_kind が無ければ unknown とする
    //   ]
    //   引数: [
    //     rawScore: 旧記録の生スコア(無ければnull),
    //     scoreKind: 旧記録の score_kind(無ければnull),
    //     legacyStatus: 旧記録の状態(無ければnull)
    //   ]
    //   戻り値: [value: 旧記録を表す信頼度]
    //   エラー: [組合せが矛盾する場合は ArgumentException]
    // }
    public static ConfidenceValue FromLegacy(double? rawScore, string? scoreKind, string? legacyStatus)
    {
        var status = MapLegacyStatus(legacyStatus);
        if (rawScore is null && status == ConfidenceStatus.Invalid) status = ConfidenceStatus.LegacyUnknown;
        if (rawScore is not null && status == ConfidenceStatus.Unavailable) status = ConfidenceStatus.LegacyUnknown;
        return Create(rawScore, string.IsNullOrWhiteSpace(scoreKind) ? "unknown" : scoreKind, status);
    }

    // {
    //   責務: [CompareScores: 同じ score_kind の値だけを大小比較する]
    //   処理: [
    //     1: score_kind が異なれば拒否する
    //     2: 未計測の値があれば拒否する
    //     3: 同じ種類なら比較結果を返す
    //   ]
    //   引数: [left: 比較元, right: 比較先]
    //   戻り値: [order: 左が大きければ1、等しければ0、小さければ-1]
    //   エラー: [score_kind が異なる、または未計測の値がある場合は ArgumentException]
    // }
    public static int CompareScores(ConfidenceValue left, ConfidenceValue right)
    {
        ArgumentNullException.ThrowIfNull(left);
        ArgumentNullException.ThrowIfNull(right);
        if (left.ScoreKind != right.ScoreKind)
            throw new ArgumentException("score_kind が異なるスコアは比較できません。", nameof(right));
        if (left.RawScore is not { } l || right.RawScore is not { } r)
            throw new ArgumentException("未計測の値は比較できません。", nameof(right));
        return l.CompareTo(r);
    }

    // {
    //   責務: [QualityInputForWeight: 学習重みの品質へ渡せる値だけを返し、未校正0を低品質として扱わない]
    //   処理: [1: 測定済で生スコアがある時だけ値を返す 2: 未校正・未計測・旧形式は null を返す]
    //   戻り値: [quality: 測定済の生スコア。使えない場合は null]
    //   補足: [null は 0 ではない。未計測を低品質と誤判定しないため、呼出元が別の根拠で扱う]
    // }
    public double? QualityInputForWeight() =>
        CalibrationStatus == ConfidenceStatus.Measured && RawScore is { } raw ? raw : null;

    // {
    //   責務: [UiLabel: 画面に出す信頼度の表示を状態に応じて決め、未校正を正解率に見せない]
    //   処理: [
    //     1: 未計測は「未計測」と表示する
    //     2: 未校正はスコアとだけ表示し確率を名乗らない
    //     3: 校正済のみ「校正済スコア」と表示する
    //   ]
    //   戻り値: [label: 日本語の表示文]
    // }
    public string UiLabel()
    {
        if (RawScore is null || CalibrationStatus == ConfidenceStatus.Unavailable) return "未計測";
        if (CalibrationStatus == ConfidenceStatus.Measured) return "校正済スコア";
        if (CalibrationStatus == ConfidenceStatus.LegacyUnknown) return "校正状態不明のスコア";
        return "未校正スコア";
    }

    // {
    //   責務: [ApplyDomain: 校正時と違う領域へ使う時に、校正済みの名乗りを外す]
    //   処理: [
    //     1: 校正済でない、または校正領域が対象と同じならそのまま返す
    //     2: 違えば未校正にし、校正データIDを外す
    //   ]
    //   引数: [domain: 今回の対象領域]
    //   戻り値: [value: 領域に応じた新しい信頼度(元の値は変えない)]
    // }
    public ConfidenceValue ApplyDomain(string domain)
    {
        if (CalibrationStatus != ConfidenceStatus.Measured || CalibrationDomain == domain) return this;
        return new ConfidenceValue
        {
            RawScore = RawScore,
            ScoreKind = ScoreKind,
            CalibrationStatus = ConfidenceStatus.Uncalibrated,
            ModelRevision = ModelRevision,
            CalibrationDatasetId = null,
            CalibrationDomain = CalibrationDomain
        };
    }
}

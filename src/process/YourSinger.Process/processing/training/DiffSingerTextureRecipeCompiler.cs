using System.Security.Cryptography;
using System.Text;
using System.Text.Json;

namespace YourSinger.Process.Processing.Training;

// DiffSinger v2.5.1 固定版の学習設定を作るための検証済み候補。
// これはTrainerを実行しない。モデルの学習・出力・OpenUtauでの品質確認は別の責務。
public sealed record DiffSingerTextureFeatureEvidence(
    bool BreathinessMeasured,
    bool VoicingMeasured,
    bool TensionMeasured,
    bool NoteTeacherMeasured,
    bool HasVarianceTrainer,
    bool HasVarianceExporter,
    bool HasCompatibleVocoder,
    bool HasDurationModel,
    bool HasAcousticTrainer,
    bool HasOpenUtauExporter);

public sealed record DiffSingerTextureRecipe(
    string RecipeId,
    string RecipeVersion,
    string PresetId,
    string Status,
    IReadOnlyDictionary<string, bool> AcousticEmbeddings,
    IReadOnlyDictionary<string, bool> VariancePredictors,
    IReadOnlyList<string> RequiredStages,
    IReadOnlyList<string> MissingRequirements,
    string OptionsSha256)
{
    // config_ready は実学習の可否を意味しない。実際のジョブ開始には追加のPreflightが必要。
    public bool ConfigReady => Status == "config_ready";
}

// 本クラスは実装済みTrainer能力を偽装しない。設定だけの段階では実学習成功としない。
public static class DiffSingerTextureRecipeCompiler
{
    private const string Version = "1";

    // 設計で定めた組込プリセットのみ。未知のModプリセットをnaturalへ勝手に置換しない。
    private static readonly IReadOnlyDictionary<string, string> PresetFamilies =
        new Dictionary<string, string>(StringComparer.Ordinal)
        {
            ["builtin.classic_synthetic"] = "classic",
            ["builtin.clean_controlled"] = "clean",
            ["builtin.natural"] = "natural",
            ["builtin.expressive_complex"] = "expressive",
            ["builtin.soft_breathy"] = "breathy",
            ["builtin.powerful"] = "powerful",
            ["builtin.characterized"] = "character",
            ["builtin.reference_match"] = "reference"
        };

    public static DiffSingerTextureRecipe Compile(string presetId, DiffSingerTextureFeatureEvidence evidence)
    {
        ArgumentException.ThrowIfNullOrWhiteSpace(presetId);
        ArgumentNullException.ThrowIfNull(evidence);
        if (!PresetFamilies.TryGetValue(presetId, out var family))
            throw new ArgumentException($"固定DiffSinger用の学習レシピが未登録です: {presetId}", nameof(presetId));

        var expressive = family == "expressive";
        var breathy = family == "breathy";
        var powerful = family == "powerful";
        var breath = expressive || breathy;
        var voice = expressive || breathy || powerful;
        var tension = expressive || powerful;
        var needsVariance = breath || voice || tension;

        var acoustic = new SortedDictionary<string, bool>(StringComparer.Ordinal)
        {
            ["use_energy_embed"] = false,
            ["use_breathiness_embed"] = breath && evidence.BreathinessMeasured,
            ["use_voicing_embed"] = voice && evidence.VoicingMeasured,
            ["use_tension_embed"] = tension && evidence.TensionMeasured,
            ["use_key_shift_embed"] = false,
            ["use_speed_embed"] = false
        };
        var variance = new SortedDictionary<string, bool>(StringComparer.Ordinal)
        {
            ["predict_dur"] = false,
            ["predict_pitch"] = false,
            ["predict_energy"] = false,
            ["predict_breathiness"] = acoustic["use_breathiness_embed"],
            ["predict_voicing"] = acoustic["use_voicing_embed"],
            ["predict_tension"] = acoustic["use_tension_embed"]
        };
        var missing = new List<string>();
        if (breath && !evidence.BreathinessMeasured)
            missing.Add("Breathinessの実測教師がありません。");
        if (voice && !evidence.VoicingMeasured)
            missing.Add("Voicingの実測教師がありません。");
        if (tension && !evidence.TensionMeasured)
            missing.Add("Tensionの実測教師がありません。");
        if (needsVariance && !evidence.HasVarianceTrainer)
            missing.Add("Varianceの学習入口が未提供です。");
        if (needsVariance && !evidence.HasVarianceExporter)
            missing.Add("VarianceのOpenUtau出力が未提供です。");
        if (!evidence.HasDurationModel)
            missing.Add("Durationモデルが未提供です。");
        if (!evidence.HasAcousticTrainer)
            missing.Add("Acousticの学習入口が未提供です。");
        if (!evidence.HasOpenUtauExporter)
            missing.Add("OpenUtauの出力が未提供です。");
        if (!evidence.HasCompatibleVocoder)
            missing.Add("互換性・利用条件を確認済みのVocoderがありません。");

        // 追加のPitch教師が無い場合、F0を正解Noteと偽装してpredict_pitchを有効化しない。
        // Duration・Pitchは別stageの責務であり、現行Acousticのみで声庫完成としない。
        var stages = needsVariance
            ? new[] { "acoustic", "duration", "variance", "export", "verify" }
            : new[] { "acoustic", "duration", "export", "verify" };
        var id = $"diffsinger-v2.5.1-{family}";
        var options = new
        {
            recipe_id = id,
            recipe_version = Version,
            preset_id = presetId,
            acoustic,
            variance,
            stages
        };
        var canonical = JsonSerializer.Serialize(options);
        var hash = Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(canonical)));
        return new DiffSingerTextureRecipe(
            id, Version, presetId, missing.Count == 0 ? "config_ready" : "missing_requirements",
            acoustic, variance, stages, missing, hash);
    }
}

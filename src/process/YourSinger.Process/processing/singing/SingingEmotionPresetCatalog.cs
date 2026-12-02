using System.Text.Json;

namespace YourSinger.Process.Processing.Singing;

// {
//   責務: [SingingEmotionPresetCatalog: 書き出したDiffSingerモデルが感情カーブに対応する感情名を、モデルのフォルダから読む]
//   処理: [1: モデル直下の emotion_presets.json を探す 2: {"emotions": [名前...]} を検査して名前の一覧にする]
//   補足: [決定(2026-12-04): モデルは emotion_presets.json で対応する感情名を宣言する。ファイルが無いモデルは「感情名の対応なし」(空)で、感情カーブは使えない(曲全体のバーは別規則)。
//     曲線の中身はここに持たず、聴き比べで決める。実モデルでの生成・検証は未確認]
// }
public static class SingingEmotionPresetCatalog
{
    public const string FileName = "emotion_presets.json";

    // {
    //   責務: [Read: モデルが対応する感情名の一覧を返す]
    //   引数: [modelRoot: 書き出したDiffSingerモデルのフォルダ]
    //   戻り値: [感情名(宣言順)。ファイルが無ければ空]
    //   エラー: [JSONが不正・emotions が文字列の配列でない・名前が空または重複のとき InvalidOperationException]
    // }
    public static IReadOnlyList<string> Read(string modelRoot)
    {
        var path = Path.Combine(modelRoot, FileName);
        if (!File.Exists(path)) return [];
        try
        {
            using var document = JsonDocument.Parse(File.ReadAllText(path));
            if (document.RootElement.ValueKind != JsonValueKind.Object ||
                !document.RootElement.TryGetProperty("emotions", out var emotions) ||
                emotions.ValueKind != JsonValueKind.Array)
                throw new InvalidOperationException($"{FileName}に emotions の配列がありません。");
            var names = new List<string>();
            foreach (var item in emotions.EnumerateArray())
            {
                var name = item.ValueKind == JsonValueKind.String ? item.GetString() : null;
                if (string.IsNullOrWhiteSpace(name))
                    throw new InvalidOperationException($"{FileName}の感情名は空でない文字列にしてください。");
                if (names.Contains(name, StringComparer.Ordinal))
                    throw new InvalidOperationException($"{FileName}の感情「{name}」が重複しています。");
                names.Add(name);
            }

            return names;
        }
        catch (JsonException ex)
        {
            throw new InvalidOperationException($"{FileName}を解析できません: {ex.Message}", ex);
        }
    }

    // {
    //   責務: [Decide: モデルのフォルダの宣言を読み、バーとカーブの指定が使えるか判定する]
    //   引数: [modelRoot: 書き出したモデルのフォルダ, spec: 感情指定(null可)]
    //   戻り値: [SingingEmotionGate.Decide の判定。指定が無ければフォルダの宣言を読まない]
    //   エラー: [Read と SingingEmotionGate.Decide に同じ]
    // }
    public static SingingEmotionDecision Decide(string modelRoot, SingingEmotionSpec? spec)
    {
        var hasCurves = spec?.Curves is { Count: > 0 };
        return SingingEmotionGate.Decide(modelRoot, spec, hasCurves ? Read(modelRoot) : []);
    }
}

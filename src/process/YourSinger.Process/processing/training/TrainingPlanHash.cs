using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Nodes;
using YourSinger.Data.Models;

namespace YourSinger.Process.Processing.Training;

// {
//   責務: [TrainingPlanHash: 解決済み学習計画の正規JSON(キーを昇順に並べた形)のsha256を計算する。D-35の plan_hash]
//   処理: [1: 計画を JSON に変換する 2: 計算の対象外(PlanHash自身・ResolvedAt)を除く 3: 全オブジェクトのキーを昇順に並べ直す 4: 圧縮形の UTF-8 の sha256 を小文字16進で返す]
//   補足: [
//     ResolvedAt は解決時刻で計画の内容ではないため除く。配列の順序は意味を持つので並べ替えない。
//     同じ内容の計画は、プロパティの宣言順や保存時の並びに関係なく同じhashになる。
//   ]
// }
public static class TrainingPlanHash
{
    // 計算対象外のプロパティ名(計画の内容ではない項目)。
    private static readonly string[] Excluded = [nameof(TrainingResolvedPlanRecord.PlanHash), nameof(TrainingResolvedPlanRecord.ResolvedAt)];

    // {
    //   責務: [Compute: 解決済み計画から plan_hash を決定的に求める]
    //   引数: [plan: 解決済み学習計画(保存前でもよい。PlanHash の値は計算に含めない)]
    //   戻り値: [hash: 正規JSONのsha256(小文字16進64文字)]
    //   エラー: [plan が null のとき ArgumentNullException]
    // }
    public static string Compute(TrainingResolvedPlanRecord plan)
    {
        ArgumentNullException.ThrowIfNull(plan);
        var root = JsonSerializer.SerializeToNode(plan) as JsonObject
            ?? throw new InvalidOperationException("学習計画をJSONに変換できませんでした。");
        foreach (var name in Excluded) root.Remove(name);
        var canonical = Canonicalize(root);
        return Convert.ToHexStringLower(SHA256.HashData(Encoding.UTF8.GetBytes(canonical!.ToJsonString())));
    }

    // {
    //   責務: [Canonicalize: JSONの木を、全オブジェクトのキーを昇順にした新しい木へ作り直す]
    //   引数: [node: 元の木(変更しない)]
    //   戻り値: [result: 親を持たない新しい木。null はそのまま null]
    //   補足: [JsonNode は親を一つしか持てないため、葉も含めて複製して返す]
    // }
    private static JsonNode? Canonicalize(JsonNode? node) => node switch
    {
        null => null,
        JsonObject obj => new JsonObject(obj.OrderBy(p => p.Key, StringComparer.Ordinal)
            .Select(p => KeyValuePair.Create(p.Key, Canonicalize(p.Value)))),
        JsonArray arr => new JsonArray(arr.Select(Canonicalize).ToArray()),
        _ => node.DeepClone()
    };
}

using System.Text.Json;
using System.Text.Json.Nodes;

namespace YourSinger.Process.Processing.Training;

// {
//   責務: [TrainingWorkerPayload: 学習Workerへ渡すpayloadへ、ジョブ単位の任意項目を指定があるときだけ加える]
//   処理: [1: 既存payloadをJSONオブジェクトへ変換する 2: CPUスレッド数が指定されていれば cpu_threads を加える]
// }
public static class TrainingWorkerPayload
{
    // {
    //   責務: [WithCpuThreads: 匿名payloadへ cpu_threads を、指定があるときだけ加えたJSONオブジェクトを返す]
    //   引数: [payload: 既存のpayload(匿名型など), cpuThreads: ジョブのCpuThreads。null は全コアとしてキーを入れない]
    //   戻り値: [JsonObject: payloadの全キーと、指定があれば cpu_threads]
    //   エラー: [payloadがJSONオブジェクトにならない場合は InvalidOperationException]
    //   補足: [範囲チェックは Worker 側(resolve_cpu_threads)に任せ、ここでは既定値へ戻さない]
    // }
    public static JsonObject WithCpuThreads(object payload, int? cpuThreads)
    {
        // 既存の payload と同じ既定の JSON 変換で、キーの値をそのまま保つ。
        var node = JsonSerializer.SerializeToNode(payload) as JsonObject
            ?? throw new InvalidOperationException("学習payloadはJSONオブジェクトである必要があります。");
        if (cpuThreads is { } threads)
            node["cpu_threads"] = threads;
        return node;
    }
}

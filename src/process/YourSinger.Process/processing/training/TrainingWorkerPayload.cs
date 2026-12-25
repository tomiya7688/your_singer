using System.Text.Json;
using System.Text.Json.Nodes;
using YourSinger.Data.Processing;
using YourSinger.Data.Repositories;

namespace YourSinger.Process.Processing.Training;

// {
//   責務: [TrainingWorkerPayload: 学習系Workerのpayloadへ、利用者が保存したCPUコア数を指定がある時だけ加える]
//   処理: [1: 保存済みのCPUコア数指定を読む 2: 指定があるときだけ cpu_threads を加える]
//   補足: [既定へ黙って戻さない。範囲外の値もそのままWorkerへ渡し、WorkerのValueErrorを利用者へ返す]
// }
public static class TrainingWorkerPayload
{
    // Workerのpayloadで使うCPUスレッド数の項目名。
    public const string CpuThreadsKey = "cpu_threads";

    // {
    //   責務: [LoadCpuThreadsAsync: プロジェクトに保存されたCPUコア数の指定を読む]
    //   引数: [workspace: 作業領域, cancellationToken: 取消]
    //   戻り値: [cpuThreads: 指定があればその値、未設定(全コア既定)なら null]
    //   副作用: [なし(読み取りのみ)]
    //   補足: [project.json が無い場合は未設定として扱う]
    // }
    public static async Task<int?> LoadCpuThreadsAsync(
        ProjectWorkspace workspace,
        CancellationToken cancellationToken = default)
    {
        var manifest = await new ProjectRepository().LoadAsync(workspace, cancellationToken);
        return manifest?.TrainingCpuCores;
    }

    // {
    //   責務: [WithCpuThreads: 既存のpayloadへ cpu_threads を、指定がある時だけ加える]
    //   引数: [payload: 既存のpayload(匿名型など), cpuThreads: 利用者の指定値(null なら項目を作らない)]
    //   戻り値: [payload: cpu_threads を指定時だけ含むJSONオブジェクト]
    //   エラー: [payload がJSONオブジェクトにならない場合は InvalidOperationException]
    // }
    public static JsonObject WithCpuThreads(object payload, int? cpuThreads)
    {
        var node = JsonSerializer.SerializeToNode(payload) as JsonObject
            ?? throw new InvalidOperationException("Worker payloadがJSONオブジェクトになりません。");
        if (cpuThreads is { } threads)
            node[CpuThreadsKey] = threads;
        return node;
    }
}

using System.Security.Cryptography;
using System.Text.Json;
using YourSinger.Data.Models;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Processing.Ml.Bridge;

public sealed record PluginArtifact(string Path, string Sha256);

public sealed record PluginExecutionResult(string ProviderId, string OperationId, IReadOnlyList<PluginArtifact> Artifacts);

// {
//   責務: [PluginRequestContext: 1回の要求の識別情報(job_id・plan_hash)と、実行前に照合する入力artifactを保持する]
//   フィールド: [JobId: 対象ジョブのID(要求の job_id に送り、応答と一致を確認する), PlanHash: 計画のhash(要求の plan_hash に送り、応答と一致を確認する),
//     InputDirectory: 入力artifactの基準ディレクトリ(Providerルートではなくジョブの入力側), InputArtifacts: 入力artifactの相対パスとsha256の一覧,
//     StoredPlanHash: ジョブに保存済みのplan_hash(null は照合しない。値があれば PlanHash と一致しないとWorkerを起動しない)]
//   補足: [入力artifactのsha256が一致しない場合、Workerを起動せず InvalidDataException にする(呼び出し側のジョブが既存の Failed として保存する)]
// }
public sealed record PluginRequestContext(string JobId, string PlanHash, string InputDirectory, IReadOnlyList<PluginArtifact> InputArtifacts,
    string? StoredPlanHash = null);

// {
//   責務: [PluginWorkerAdapter: 有効化された第三者Providerの宣言済みoperation・段階だけを、既存のMlWorkerClient経由で実行する]
//   フィールド: [_registry: 登録簿, _timeout: 1回の実行の上限, _clientFactory: 実行ファイルからクライアントを作る関数]
//   処理: [1: 版・有効化・operation宣言・段階(verb)宣言・内容の不変を確認 2: job_id・plan_hash・入力artifactのsha256を確認(不一致はWorkerを起動しない) 3: 1起動1要求で実行 4: 応答の版・job_id・plan_hash・operation・出力ファイルのhash・未宣言ファイル・書込み権限を検証]
//   補足: [
//     OS の sandbox は提供しない。要求権限は宣言との照合のみで、プロセスの権限を制限するものではない。
//     取消・子プロセス回収は MlWorkerClient の共通実装(プロセスツリーのKill)を使う。
//     MlWorkerClient の request 形式(request_id/command/payload)を再利用し、command に段階(verb)、payload に operation_id・job_id・plan_hash を入れる。
//     段階は provider.json の verbs で宣言されたものだけ送る。execute 以外の段階の結果(能力情報など)は本Adapterでは保持しない。
//     plan_hash の算出方法と呼び出し元(永続化)は未決。本Adapterは受け取った値を照合するだけである。
//   ]
// }
public sealed class PluginWorkerAdapter(
    TrainingProviderRegistry registry, TimeSpan timeout, Func<string, MlWorkerClient>? clientFactory = null)
{
    private readonly Func<string, MlWorkerClient> _clientFactory = clientFactory ?? (path => new MlWorkerClient(path));

    // {
    //   責務: [ExecuteAsync: 宣言済みの execute 段階で operation を実行し、出力ファイルを検証して返す]
    //   引数: [providerRef: ジョブが保存した参照, context: job_id・plan_hash・入力artifact, operationId: 宣言済みのoperation, jobOutputDirectory: ジョブの出力先, input: operationへの入力]
    //   戻り値: [result: 検証済みの出力ファイル一覧]
    //   エラー: [InvokeAsync と同じ]
    // }
    public Task<PluginExecutionResult> ExecuteAsync(
        TrainingStrategyReference providerRef, PluginRequestContext context, string operationId, string jobOutputDirectory, object input,
        CancellationToken cancellationToken = default) =>
        InvokeAsync(providerRef, context, operationId, "execute", jobOutputDirectory, input, cancellationToken);

    // {
    //   責務: [InvokeAsync: 宣言済みの段階(probe/plan/execute/verify)でoperationを1回呼び、応答を検証して返す]
    //   引数: [providerRef: ジョブが保存した参照, context: job_id・plan_hash・入力artifact, operationId: 宣言済みのoperation, verb: 段階名, jobOutputDirectory: ジョブの出力先, input: operationへの入力]
    //   戻り値: [result: 検証済みの出力ファイル一覧(probe/plan では空になる)]
    //   副作用: [入力確認に通ったときだけ jobOutputDirectory を作成し、Workerが書いた出力ファイルを読む]
    //   エラー: [未登録・内容の変化・未有効化・未宣言operation/段階・job_id/plan_hashの欠落・入力artifactのhash不一致・タイムアウト・応答の不正・job_id/plan_hashの不一致・hash不一致・未宣言ファイル・書込み権限なしの出力で例外(成功扱いにしない)。入力確認の失敗はWorkerを起動しない]
    //   補足: [キャンセルは呼出し元のtokenをそのまま送出する。タイムアウトだけ TimeoutException にする]
    // }
    public async Task<PluginExecutionResult> InvokeAsync(
        TrainingStrategyReference providerRef, PluginRequestContext context, string operationId, string verb, string jobOutputDirectory, object input,
        CancellationToken cancellationToken = default)
    {
        var (entry, operation) = Authorize(providerRef, operationId, verb);
        var providerId = entry.Provider.ProviderId;
        VerifyInputs(providerId, context);

        Directory.CreateDirectory(jobOutputDirectory);
        // 実行前の出力一覧。終了後の増分だけを宣言済みの出力と照合する。
        var before = ListFiles(jobOutputDirectory);
        using var timeoutSource = CancellationTokenSource.CreateLinkedTokenSource(cancellationToken);
        timeoutSource.CancelAfter(timeout);
        JsonElement response;
        try
        {
            response = await _clientFactory(entry.EntryPath).SendAsync(verb, new
            {
                protocol_version = TrainingProviderDescriptor.CurrentProtocolVersion,
                provider_id = providerId,
                operation_id = operationId,
                operation_version = operation.Version,
                job_id = context.JobId,
                plan_hash = context.PlanHash,
                permissions = entry.Provider.PermissionsRequested,
                job_output_dir = Path.GetFullPath(jobOutputDirectory),
                input
            }, timeoutSource.Token);
        }
        catch (OperationCanceledException) when (!cancellationToken.IsCancellationRequested)
        {
            throw new TimeoutException($"Provider {providerId} の operation {operationId}({verb}) が {timeout.TotalSeconds:0}秒以内に終わりませんでした。");
        }
        return Verify(entry, context, operationId, jobOutputDirectory, before, response);
    }

    // {
    //   責務: [VerifyInputs: Workerを起動する前に、job_id・plan_hashの有無と入力artifactのsha256を確認する]
    //   引数: [providerId: 対象Providerの名前(エラー表示用), context: job_id・plan_hash・入力artifact]
    //   副作用: [入力artifactのファイルを読んでhashを計算する]
    //   エラー: [job_id・plan_hashが空、保存済みplan_hashと要求のplan_hashが違う、入力が基準ディレクトリの外、入力ファイルがない、sha256が一致しないときInvalidDataException(Workerを起動しない)]
    // }
    private static void VerifyInputs(string providerId, PluginRequestContext context)
    {
        if (string.IsNullOrWhiteSpace(context.JobId))
            throw new InvalidDataException($"Provider {providerId} の要求にjob_idがありません。");
        if (string.IsNullOrWhiteSpace(context.PlanHash))
            throw new InvalidDataException($"Provider {providerId} の要求にplan_hashがありません。");
        // 保存済みのplan_hashがある場合は、要求の値と一致しなければ計画が変わっているので起動しない(D-35)。
        if (context.StoredPlanHash is not null && context.StoredPlanHash != context.PlanHash)
            throw new InvalidDataException($"Provider {providerId} の要求のplan_hashが保存済みの計画と一致しません。Workerは起動しません。");
        foreach (var input in context.InputArtifacts)
        {
            var full = TrainingProviderValidator.Contain(context.InputDirectory, input.Path);
            if (!File.Exists(full)) throw new InvalidDataException($"入力artifactがありません: {input.Path}");
            if (Convert.ToHexStringLower(SHA256.HashData(File.ReadAllBytes(full))) != input.Sha256.ToLowerInvariant())
                throw new InvalidDataException($"入力artifactのhashが一致しません: {input.Path}");
        }
    }

    // {
    //   責務: [Authorize: 実行前に、版・有効化・operation・段階の宣言・内容の不変を順に確認する]
    //   引数: [providerRef: ジョブの参照, operationId: 要求operation, verb: 要求段階]
    //   戻り値: [entry: 登録済みProvider, operation: 宣言されたoperation]
    //   エラー: [いずれかの確認に失敗すると InvalidOperationException(Workerを起動しない)]
    // }
    private (TrainingProviderEntry Entry, TrainingProviderOperation Operation) Authorize(
        TrainingStrategyReference providerRef, string operationId, string verb)
    {
        if (!TrainingProviderDescriptor.AllowedVerbs.Contains(verb))
            throw new InvalidOperationException($"未対応の段階(verb)です: {verb}");
        var providerId = providerRef.ProviderId
            ?? throw new InvalidOperationException("この戦略参照にはProviderがありません。");
        var entry = registry.Resolve(providerId, providerRef.ProviderVersion
            ?? throw new InvalidOperationException("Providerのversionがありません。"), providerRef.ProviderHash
            ?? throw new InvalidOperationException("Providerのhashがありません。"));
        if (!entry.Enabled)
            throw new InvalidOperationException($"Provider {providerId} は有効化されていません。出所を確認して有効にしてください。");
        var operation = entry.Provider.Operations.FirstOrDefault(x => x.OperationId == operationId)
            ?? throw new InvalidOperationException($"Provider {providerId} は operation {operationId} を宣言していません。");
        if (!operation.Verbs.Contains(verb))
            throw new InvalidOperationException($"Provider {providerId} の operation {operationId} は段階 {verb} を宣言していません。");
        TrainingProviderRegistry.EnsureUnchanged(entry);
        return (entry, operation);
    }

    // {
    //   責務: [Verify: Workerの応答と出力ファイルを、宣言と照合して成功として受け入れてよいか判定する]
    //   引数: [entry: 登録済みProvider, context: 要求のjob_id・plan_hash, operationId: 要求operation, jobOutputDirectory: 出力先, before: 実行前の出力一覧, response: Workerの結果]
    //   戻り値: [result: 検証済みの出力一覧]
    //   副作用: [出力ファイルを読んでhashを計算する]
    //   エラー: [版・operation不一致、job_id・plan_hashの欠落または不一致、artifacts形式不正、書込み権限なしの出力、宣言外のファイル、hash不一致で InvalidDataException]
    //   補足: [出力0件は正当な応答(probe/plan 等)として扱う]
    // }
    private static PluginExecutionResult Verify(
        TrainingProviderEntry entry, PluginRequestContext context, string operationId, string jobOutputDirectory, HashSet<string> before, JsonElement response)
    {
        var providerId = entry.Provider.ProviderId;
        if (response.ValueKind != JsonValueKind.Object ||
            !response.TryGetProperty("protocol_version", out var protocol) || protocol.GetString() != TrainingProviderDescriptor.CurrentProtocolVersion)
            throw new InvalidDataException($"Provider {providerId} の応答のprotocol_versionが一致しません。");
        if (!response.TryGetProperty("operation_id", out var op) || op.GetString() != operationId)
            throw new InvalidDataException($"Provider {providerId} の応答のoperation_idが一致しません。");
        if (!response.TryGetProperty("job_id", out var jobId) || jobId.GetString() != context.JobId)
            throw new InvalidDataException($"Provider {providerId} の応答のjob_idが一致しません。");
        if (!response.TryGetProperty("plan_hash", out var planHash) || planHash.GetString() != context.PlanHash)
            throw new InvalidDataException($"Provider {providerId} の応答のplan_hashが一致しません。");
        if (!response.TryGetProperty("artifacts", out var list) || list.ValueKind != JsonValueKind.Array)
            throw new InvalidDataException($"Provider {providerId} の応答にartifacts配列がありません。");

        var artifacts = new List<PluginArtifact>();
        foreach (var item in list.EnumerateArray())
        {
            if (item.ValueKind != JsonValueKind.Object || !item.TryGetProperty("path", out var path) || path.ValueKind != JsonValueKind.String ||
                !item.TryGetProperty("sha256", out var sha) || sha.ValueKind != JsonValueKind.String)
                throw new InvalidDataException($"Provider {providerId} のartifactの形式が不正です(path・sha256が必要)。");
            artifacts.Add(new PluginArtifact(path.GetString()!, sha.GetString()!.ToLowerInvariant()));
        }
        // 書込み権限を宣言していないProviderの出力は、内容に関係なく受け入れない。
        if (artifacts.Count > 0 && !entry.Provider.PermissionsRequested.Contains("write_job_artifacts"))
            throw new InvalidDataException($"Provider {providerId} は write_job_artifacts を要求していないのに出力を返しました。");

        var declared = new HashSet<string>(StringComparer.OrdinalIgnoreCase);
        foreach (var artifact in artifacts)
        {
            var full = TrainingProviderValidator.Contain(jobOutputDirectory, artifact.Path);
            if (!File.Exists(full)) throw new InvalidDataException($"宣言された出力ファイルがありません: {artifact.Path}");
            if (Convert.ToHexStringLower(SHA256.HashData(File.ReadAllBytes(full))) != artifact.Sha256)
                throw new InvalidDataException($"出力ファイルのhashが一致しません: {artifact.Path}");
            declared.Add(Path.GetFullPath(full));
        }
        var unexpected = ListFiles(jobOutputDirectory).Except(before, StringComparer.OrdinalIgnoreCase)
            .Except(declared, StringComparer.OrdinalIgnoreCase).Order(StringComparer.Ordinal).ToArray();
        if (unexpected.Length > 0)
            throw new InvalidDataException($"宣言されていない出力ファイルがあります: {string.Join(", ", unexpected.Select(Path.GetFileName))}");
        return new PluginExecutionResult(providerId, operationId, artifacts);
    }

    // {
    //   責務: [ListFiles: 出力先の下にあるファイルの完全パス一覧を返す]
    //   引数: [directory: 出力先]
    //   戻り値: [files: 完全パスの集合(大文字小文字を区別しない)]
    // }
    private static HashSet<string> ListFiles(string directory) => Directory.EnumerateFiles(directory, "*", SearchOption.AllDirectories)
        .Select(Path.GetFullPath).ToHashSet(StringComparer.OrdinalIgnoreCase);
}

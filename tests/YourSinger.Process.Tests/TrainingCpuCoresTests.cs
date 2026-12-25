using System.Text.Json.Nodes;
using YourSinger.Data.Models;
using YourSinger.Data.Repositories;
using YourSinger.Process.Processing.Training;

namespace YourSinger.Process.Tests;

public sealed class TrainingCpuCoresTests
{
    // { 責務: [SavedCpuCoresRoundTrip: 保存したCPUコア数の指定が読込で同じ値に戻り、未設定はnullのままになることを確認する] }
    [Fact]
    public async Task SavedCpuCoresRoundTrip()
    {
        using var project = new TestProject();
        var repository = new ProjectRepository();
        await repository.SaveAsync(project.Workspace, Manifest(3), TestProject.Token);
        Assert.Equal(3, (await repository.LoadAsync(project.Workspace, TestProject.Token))!.TrainingCpuCores);

        await repository.SaveAsync(project.Workspace, Manifest(null), TestProject.Token);
        Assert.Null((await repository.LoadAsync(project.Workspace, TestProject.Token))!.TrainingCpuCores);
    }

    // { 責務: [CpuCoresAreStoredUnderTheExistingManifestKey: 指定値はproject.jsonの既存ファイルの training_cpu_cores に入ることを確認する] }
    [Fact]
    public async Task CpuCoresAreStoredUnderTheExistingManifestKey()
    {
        using var project = new TestProject();
        await new ProjectRepository().SaveAsync(project.Workspace, Manifest(2), TestProject.Token);
        var json = JsonNode.Parse(await File.ReadAllTextAsync(project.Workspace.ManifestPath, TestProject.Token));
        Assert.Equal(2, json!["training_cpu_cores"]!.GetValue<int>());
    }

    // { 責務: [LoadCpuThreadsReturnsNullWhenUnset: プロジェクトが無い・指定が無い場合に cpu_threads の元になる値が null になることを確認する] }
    [Fact]
    public async Task LoadCpuThreadsReturnsNullWhenUnset()
    {
        using var project = new TestProject();
        Assert.Null(await TrainingWorkerPayload.LoadCpuThreadsAsync(project.Workspace, TestProject.Token));

        await new ProjectRepository().SaveAsync(project.Workspace, Manifest(null), TestProject.Token);
        Assert.Null(await TrainingWorkerPayload.LoadCpuThreadsAsync(project.Workspace, TestProject.Token));
    }

    // { 責務: [LoadCpuThreadsPassesSavedValueThrough: 保存値を範囲の検証なしでそのまま返し、既定へ黙って戻さないことを確認する] }
    [Fact]
    public async Task LoadCpuThreadsPassesSavedValueThrough()
    {
        using var project = new TestProject();
        await new ProjectRepository().SaveAsync(project.Workspace, Manifest(999), TestProject.Token);
        Assert.Equal(999, await TrainingWorkerPayload.LoadCpuThreadsAsync(project.Workspace, TestProject.Token));
    }

    // { 責務: [WithCpuThreadsOmitsKeyWhenUnset: 指定が無いときは payload に cpu_threads を入れず、既存の項目は残ることを確認する] }
    [Fact]
    public void WithCpuThreadsOmitsKeyWhenUnset()
    {
        var payload = TrainingWorkerPayload.WithCpuThreads(new { job_id = "j", seed = (int?)null }, null);
        Assert.False(payload.ContainsKey("cpu_threads"));
        Assert.Equal("j", payload["job_id"]!.GetValue<string>());
        Assert.True(payload.ContainsKey("seed"));
    }

    // { 責務: [WithCpuThreadsAddsKeyWhenSet: 指定があるときは payload に cpu_threads を入れることを確認する] }
    [Fact]
    public void WithCpuThreadsAddsKeyWhenSet()
    {
        var payload = TrainingWorkerPayload.WithCpuThreads(new { job_id = "j" }, 4);
        Assert.Equal(4, payload["cpu_threads"]!.GetValue<int>());
        Assert.Equal("j", payload["job_id"]!.GetValue<string>());
    }

    // { 責務: [Manifest: 設定テスト用の最小のプロジェクトを作る] 引数: [cores: 保存するCPUコア数の指定(null は未設定)] 戻り値: [ProjectManifest] }
    private static ProjectManifest Manifest(int? cores) =>
        new() { ProjectId = "p", Name = "テスト", AnalysisVersion = "v1", TrainingCpuCores = cores };
}

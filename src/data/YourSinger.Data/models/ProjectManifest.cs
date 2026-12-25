namespace YourSinger.Data.Models;

public sealed class ProjectManifest
{
    public const int CurrentSchemaVersion = 1;

    public int SchemaVersion { get; init; } = CurrentSchemaVersion;
    public required string ProjectId { get; init; }
    public required string Name { get; set; }
    public required string AnalysisVersion { get; set; }
    public DateTimeOffset CreatedAt { get; init; } = DateTimeOffset.UtcNow;
    public DateTimeOffset UpdatedAt { get; set; } = DateTimeOffset.UtcNow;
    public List<string> InputRoots { get; init; } = [];
    public List<SourceRecord> Sources { get; init; } = [];

    // {
    //   責務: [TrainingCpuCores: 学習に使うCPUコア数の利用者指定を保持する]
    //   フィールド: [null: 全コア(既定)で、学習payloadへ cpu_threads を入れない。値: 利用者が指定したコア数をそのままWorkerへ渡す(範囲の検証はWorkerが行う)]
    //   副作用: [ProjectRepository.SaveAsync で project.json の training_cpu_cores へ保存される]
    //   補足: [既定へ黙って戻さない。論理コア数の上限は画面の選択肢で制限する]
    // }
    public int? TrainingCpuCores { get; set; }
}

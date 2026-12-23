namespace YourSinger.Process.Processing.Training;

// {
//   責務: [TrainingPlanContext: 学習計画の表示・Preflight・Mod管理が共有する登録簿一式を1か所で持つ]
//   フィールド: [Presets: 質感プリセット登録簿, TalkStrategies/SingingStrategies: 用途別の学習戦略登録簿, Providers: Provider登録簿, Loader: Modの読込と登録]
//   処理: [1: 登録簿を1回だけ作る 2: Modの読込を同じ質感登録簿・トーク戦略登録簿・Provider登録簿へ向ける 3: 計画の表示と Preflight が同じ登録簿から計画する]
//   補足: [既定の場所では、Modの有効化の選択を保存ファイルへ残す。Modフォルダを再読込すると、同じ Presets を参照する計画表示と Preflight の両方に反映される。歌唱戦略へのMod登録は未接続(Loaderがトーク戦略登録簿だけを受け取る)]
// }
public sealed class TrainingPlanContext
{
    private static readonly Lazy<TrainingPlanContext> Shared = new(() => new TrainingPlanContext());

    // {
    //   責務: [TrainingPlanContext(ctor): 組み込みの登録簿と、Modフォルダを指す読込を作る]
    //   引数: [modsRoot: Modの配置先(null なら既定の場所)]
    // }
    public TrainingPlanContext(string? modsRoot = null)
    {
        Presets = new TexturePresetRegistry();
        TalkStrategies = BuiltInTalkStrategies.CreateRegistry();
        SingingStrategies = BuiltInSingingStrategies.CreateRegistry();
        Providers = new TrainingProviderRegistry();
        // 既定の場所を使うときだけ、有効化の選択を既定の保存先へ残す(指定された場所は一時的な検証として保存しない)。
        Loader = modsRoot is null
            ? new TrainingModPackLoader(TrainingModPackLoader.DefaultRoot(), Presets, TalkStrategies, Providers, TrainingModPackLoader.DefaultStateFile())
            : new TrainingModPackLoader(modsRoot, Presets, TalkStrategies, Providers);
        Talk = new TalkTrainingStrategyPlanner(TalkStrategies, Presets);
        Singing = new SingingTrainingStrategyPlanner(SingingStrategies, Presets);
    }

    public static TrainingPlanContext Current => Shared.Value;
    public TexturePresetRegistry Presets { get; }
    public TrainingStrategyRegistry TalkStrategies { get; }
    public TrainingStrategyRegistry SingingStrategies { get; }
    public TrainingProviderRegistry Providers { get; }
    public TrainingModPackLoader Loader { get; }
    public TalkTrainingStrategyPlanner Talk { get; }
    public SingingTrainingStrategyPlanner Singing { get; }
}

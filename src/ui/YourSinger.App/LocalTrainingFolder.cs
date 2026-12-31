using System.Text.Json;
using Avalonia.Platform.Storage;

namespace YourSinger.App;

// { 責務: [Git管理外のローカル設定から素材選択の初期フォルダを取得する] }
internal static class LocalTrainingFolder
{
    internal static async Task<IStorageFolder?> GetSuggestedAsync(IStorageProvider storage)
    {
        var settingsPath = Path.Combine(Environment.CurrentDirectory, "local-projects", "settings.json");
        try
        {
            if (!File.Exists(settingsPath))
                return null;

            using var settings = JsonDocument.Parse(await File.ReadAllTextAsync(settingsPath));
            if (settings.RootElement.ValueKind != JsonValueKind.Object ||
                !settings.RootElement.TryGetProperty("trainingFolder", out var value) ||
                value.ValueKind != JsonValueKind.String || value.GetString() is not { } path ||
                !Path.IsPathFullyQualified(path) || !Directory.Exists(path))
                return null;

            return await storage.TryGetFolderFromPathAsync(new Uri(path));
        }
        catch (Exception ex) when (ex is IOException or UnauthorizedAccessException or JsonException or
            ArgumentException or NotSupportedException or System.Security.SecurityException or UriFormatException)
        {
            return null;
        }
    }
}

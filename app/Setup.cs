using System.Diagnostics;
using System.IO;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace Porter;

/// <summary>Where the porter reads the game from and writes its generated catalogs.</summary>
internal sealed record PorterPaths(string Source, string Data, string Bundles)
{
    public const string BundleSubfolder = @"ROB RUN_Data\StreamingAssets\aa\StandaloneWindows64";
    const string Marker = "character_assets_.bundle";

    public static string? BundleFolder(string? folder)
    {
        if (string.IsNullOrWhiteSpace(folder))
            return null;
        foreach (var candidate in new[] { folder, Path.Combine(folder, BundleSubfolder) })
            if (File.Exists(Path.Combine(candidate, Marker)))
                return Path.GetFullPath(candidate);
        return null;
    }

    /// <summary>Rob Run in any Steam library on this PC.</summary>
    public static string? FindGame()
    {
        var steamRoots = new List<string>();
        try
        {
            using var key = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(@"Software\Valve\Steam");
            if (key?.GetValue("SteamPath") is string steam)
                steamRoots.Add(steam.Replace('/', '\\'));
        }
        catch (System.Security.SecurityException) { }
        steamRoots.Add(@"C:\Program Files (x86)\Steam");
        var libraries = new List<string>();
        foreach (var root in steamRoots.Distinct(StringComparer.OrdinalIgnoreCase))
        {
            libraries.Add(root);
            var vdf = Path.Combine(root, "steamapps", "libraryfolders.vdf");
            if (File.Exists(vdf))
                foreach (Match m in Regex.Matches(File.ReadAllText(vdf), "\"path\"\\s+\"([^\"]+)\""))
                    libraries.Add(m.Groups[1].Value.Replace(@"\\", @"\"));
        }
        foreach (var drive in DriveInfo.GetDrives().Where(d => d.DriveType == DriveType.Fixed))
            libraries.Add(Path.Combine(drive.Name, "SteamLibrary"));
        return libraries.Distinct(StringComparer.OrdinalIgnoreCase)
            .Select(lib => BundleFolder(Path.Combine(lib, "steamapps", "common", "Rob Run")))
            .FirstOrDefault(found => found != null);
    }

    public string SettingsFile => Path.Combine(Data, "settings.json");

    public static PorterPaths Resolve(string[] args)
    {
        var exe = AppContext.BaseDirectory;
        var source = Path.GetFullPath(Library.Option(args, "--source") ??
            new[] { Path.Combine(exe, "porter"), exe, Path.Combine(exe, ".."), Path.Combine(exe, "..", "..") }
                .FirstOrDefault(p => File.Exists(Path.Combine(p, "desktop_backend.py"))) ??
            throw new IOException("Keep the app beside its porter folder."));
        // Developer layout: catalogs beside the scripts and copied bundles one folder up.
        bool developer = Library.Option(args, "--data") == null && File.Exists(Path.Combine(source, "index.json")) &&
            !File.Exists(Path.Combine(exe, "porter", "desktop_backend.py"));
        var data = Path.GetFullPath(Library.Option(args, "--data") ?? (developer ? source : Path.Combine(exe, "data")));
        string? bundles = BundleFolder(Library.Option(args, "--game"));
        var settings = Path.Combine(data, "settings.json");
        if (bundles == null && File.Exists(settings))
        {
            try { bundles = BundleFolder(JsonDocument.Parse(File.ReadAllText(settings)).RootElement.GetProperty("game").GetString()); }
            catch (Exception error) when (error is JsonException or KeyNotFoundException or InvalidOperationException) { }
        }
        if (bundles == null && developer)
            bundles = BundleFolder(Path.Combine(source, "..", "bundles"));
        return new PorterPaths(source, data, bundles ?? FindGame() ?? "");
    }

    public void Save() => File.WriteAllText(SettingsFile, JsonSerializer.Serialize(new { game = Bundles }));

    /// <summary>True when the catalogs exist and were built from the game files now installed.</summary>
    public bool Ready(out string reason)
    {
        reason = "";
        if (!Directory.Exists(Bundles)) { reason = "Rob Run wasn’t found."; return false; }
        foreach (var file in new[] { "index.json", "parts.json", "clips.json", "cabmap.json" })
            if (!File.Exists(Path.Combine(Data, file)) && !(file == "cabmap.json" && File.Exists(Path.Combine(Data, "..", file)))) { reason = "First start: the porter needs to read your game files once."; return false; }
        var stamp = Path.Combine(Data, "setup.json");
        if (!File.Exists(stamp))
            return true; // developer data made by the older scripts
        try
        {
            var stampRoot = JsonDocument.Parse(File.ReadAllText(stamp)).RootElement;
            if (!stampRoot.TryGetProperty("version", out var version) || version.GetInt32() < 2)
            {
                reason = "This version of the app reads the game files a bit differently, so it needs to read them once more.";
                return false;
            }
            var game = stampRoot.GetProperty("game");
            var files = Directory.GetFiles(Bundles, "*.bundle").Select(f => new FileInfo(f)).ToArray();
            if (game.GetProperty("count").GetInt32() != files.Length || game.GetProperty("bytes").GetInt64() != files.Sum(f => f.Length))
            {
                reason = "Rob Run was updated. The porter needs to read the new game files.";
                return false;
            }
        }
        catch (Exception error) when (error is JsonException or KeyNotFoundException or IOException) { }
        return true;
    }
}

/// <summary>First start (or after a game update): pick the game folder and build the catalogs.</summary>
internal sealed class SetupWindow : Window
{
    PorterPaths paths;
    readonly TextBlock message = new() { TextWrapping = TextWrapping.Wrap, Margin = new Thickness(0, 0, 0, 14), FontSize = 14 };
    readonly TextBox folder = new() { IsReadOnly = true, Margin = new Thickness(0, 0, 8, 0), VerticalContentAlignment = VerticalAlignment.Center };
    readonly Button browse = new() { Content = "Change…", Padding = new Thickness(12, 4, 12, 4) };
    readonly Button start = new() { Content = "Read game files", Padding = new Thickness(16, 6, 16, 6), IsDefault = true };
    readonly ProgressBar bar = new() { Height = 10, Margin = new Thickness(0, 16, 0, 6), Maximum = 1 };
    readonly TextBlock step = new() { Foreground = new SolidColorBrush(Color.FromRgb(0xA2, 0xAC, 0xB7)), TextWrapping = TextWrapping.Wrap };
    readonly string python;
    Process? worker;
    public bool Done { get; private set; }

    public SetupWindow(PorterPaths paths, string reason, string python)
    {
        this.paths = paths;
        this.python = python;
        Title = "Rob The Run setup";
        Width = 620;
        SizeToContent = SizeToContent.Height;
        WindowStartupLocation = WindowStartupLocation.CenterScreen;
        ResizeMode = ResizeMode.NoResize;
        Background = new SolidColorBrush(Color.FromRgb(0x2B, 0x2E, 0x33));
        Foreground = new SolidColorBrush(Color.FromRgb(0xE4, 0xE7, 0xEB));
        message.Text = reason + "\n\nThe porter reads models straight from your own Rob Run install. It only reads the files; " +
            "it never changes the game. This takes a few minutes and happens again only after a game update.";
        var row = new DockPanel { LastChildFill = true };
        DockPanel.SetDock(browse, Dock.Right);
        row.Children.Add(browse);
        row.Children.Add(folder);
        var buttons = new StackPanel { Orientation = Orientation.Horizontal, HorizontalAlignment = HorizontalAlignment.Right, Margin = new Thickness(0, 16, 0, 0) };
        buttons.Children.Add(start);
        Content = new StackPanel
        {
            Margin = new Thickness(22),
            Children =
            {
                new TextBlock { Text = "Set up Rob The Run", FontSize = 20, FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 0, 10) },
                message,
                new TextBlock { Text = "Rob Run game folder", FontWeight = FontWeights.SemiBold, Margin = new Thickness(0, 0, 0, 4) },
                row, bar, step, buttons
            }
        };
        ShowFolder();
        browse.Click += (_, _) => PickFolder();
        start.Click += async (_, _) => await RunAsync();
        Closing += (_, _) => { try { if (worker is { HasExited: false }) worker.Kill(entireProcessTree: true); } catch (InvalidOperationException) { } };
    }

    void ShowFolder()
    {
        bool found = Directory.Exists(paths.Bundles);
        folder.Text = found ? paths.Bundles : "Not found. Click Change… and choose the Rob Run folder (the one with ROB RUN.exe).";
        start.IsEnabled = found;
    }

    void PickFolder()
    {
        var dialog = new Microsoft.Win32.OpenFolderDialog { Title = "Choose the Rob Run game folder (the one with ROB RUN.exe)" };
        if (dialog.ShowDialog(this) != true)
            return;
        var found = PorterPaths.BundleFolder(dialog.FolderName);
        if (found == null)
        {
            MessageBox.Show(this, "That folder doesn’t contain Rob Run’s game files. Choose the folder with ROB RUN.exe in it.",
                "Rob Run not found", MessageBoxButton.OK, MessageBoxImage.Warning);
            return;
        }
        paths = paths with { Bundles = found };
        ShowFolder();
    }

    async Task RunAsync()
    {
        start.IsEnabled = browse.IsEnabled = false;
        Directory.CreateDirectory(paths.Data);
        paths.Save();
        var info = new ProcessStartInfo(python)
        {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8, WorkingDirectory = paths.Data
        };
        foreach (var arg in new[] { "-IB", Path.Combine(paths.Source, "setup_data.py") })
            info.ArgumentList.Add(arg);
        info.Environment["PYTHONUTF8"] = "1";
        info.Environment["ROBRUN_BUNDLES"] = paths.Bundles;
        info.Environment["ROBRUN_DATA"] = paths.Data;
        var log = new StringBuilder();
        string? failure = null;
        using (worker = Process.Start(info)!)
        {
            worker.ErrorDataReceived += (_, e) => { if (e.Data != null) lock (log) log.AppendLine(e.Data); };
            worker.BeginErrorReadLine();
            while (await worker.StandardOutput.ReadLineAsync() is string line)
            {
                var m = Regex.Match(line, @"^PROGRESS (\d+) (\d+) (.*)$");
                if (m.Success)
                {
                    // Reading the bundles is most of the time; the last two steps share the rest.
                    double done = double.Parse(m.Groups[1].Value), total = Math.Max(1, double.Parse(m.Groups[2].Value));
                    bar.Value = m.Groups[3].Value.StartsWith("Reading") ? 0.8 * done / total : 0.8 + 0.2 * done / total;
                    step.Text = m.Groups[3].Value;
                }
                else if (line.StartsWith("ERROR "))
                    failure = line[6..];
            }
            await worker.WaitForExitAsync();
            if (worker.ExitCode != 0)
                failure ??= log.ToString().Trim().Split('\n').LastOrDefault() ?? $"Setup stopped with code {worker.ExitCode}.";
        }
        worker = null;
        if (failure != null)
        {
            File.WriteAllText(Path.Combine(paths.Data, "setup-error.log"), log.ToString());
            step.Text = "Setup failed: " + failure + "\nDetails are in data\\setup-error.log.";
            start.Content = "Try again";
            start.IsEnabled = browse.IsEnabled = true;
            return;
        }
        Done = true;
        DialogResult = true;
    }
}

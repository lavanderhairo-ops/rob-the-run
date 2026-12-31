using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Net.Sockets;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Windows.Media.Imaging;

namespace Porter;

internal sealed record Asset(string Path, string Name, string Bundle, string Cat, string Folder)
{
    public int Id { get; set; }
    public string Category => Cat switch
    {
        "equipement" => "Equipment",
        "weapon" or "weapons" => "Weapons",
        "vehicle" or "vehicles" => "Vehicles",
        "npc" => "NPCs",
        "scriptableobjects" => "Data assets",
        "inbuild" => "Built-in",
        _ => char.ToUpperInvariant(Cat[0]) + Cat[1..]
    };
    public string SearchText { get; private set; } = "";
    public void IndexSearchText() => SearchText = $"{Name} {Path} {Folder} {Category} {Library.Friendly(Name)}";
}

internal sealed record Part(string? Id, string Name, string Slot, string Gender);
internal sealed record Choice(string? Value, string Label, BitmapSource? Icon = null)
{
    public override string ToString() => Label;
}
internal sealed record CharacterJob(string Gender, string[] Parts, string? Gun, string? Anim, bool Whole, int? Frame = null, int? Strip = null,
    string? Skin = null, int[]? Tattoos = null, int? Mark = null, int? Makeup = null, int? Lips = null, int? Eyes = null);
internal sealed record SkinChoice(string? Key, string Label, System.Windows.Media.Brush Color);
internal sealed record Looks(SkinChoice[] Skins, Choice[] Tattoos, Choice[] Marks, Choice[] Makeup, SkinChoice[] Lips, SkinChoice[] Eyes);
internal sealed record Prepared(string? Folder, string? Preview, int Meshes, string? Error, int Frames = 0, string[]? Strip = null, int[]? Indices = null);

internal sealed partial class Library
{
    static readonly JsonSerializerOptions Json = new() { PropertyNamingPolicy = JsonNamingPolicy.CamelCase };
    readonly SemaphoreSlim worker = new(1);
    readonly CancellationTokenSource closing = new();
    readonly string source;
    readonly string cache;
    readonly string backend;
    readonly ZipArchive? iconPack, clipPack, heldPack;
    readonly Dictionary<string, BitmapSource?> icons = new();
    readonly Dictionary<(string Action, string Payload), Prepared> prepared = new();
    string? python;
    Process? characterPreview;
    Process? assetPreview;

    public IReadOnlyList<Asset> Assets { get; }
    public IReadOnlyList<Part> Parts { get; }
    public IReadOnlyList<string> Clips { get; }
    public IReadOnlyList<Asset> HeldItems { get; }

    readonly string data;
    public string CacheFolder => cache;
    static string bundlesFolder = "", dataFolder = "";

    public Library(string[] args, PorterPaths paths)
    {
        source = paths.Source;
        data = paths.Data;
        bundlesFolder = paths.Bundles;
        dataFolder = paths.Data;
        // Developer layout keeps its cache beside the scripts; a release keeps it beside the app.
        cache = Path.GetFullPath(Option(args, "--cache") ?? (data == source ? Path.Combine(source, "desktop-cache")
            : Path.Combine(AppContext.BaseDirectory, "cache")));
        backend = Path.GetFullPath(Option(args, "--backend") ?? Path.Combine(source, "desktop_backend.py"));
        if (!File.Exists(backend))
            throw new IOException("desktop_backend.py is missing from the porter folder.");
        iconPack = OpenPack(Option(args, "--icons") ?? Path.Combine(data, "wearable-icons.zip"));
        clipPack = OpenPack(Path.Combine(data, "clip-icons.zip"));
        heldPack = OpenPack(Path.Combine(data, "held-icons.zip"));
        using var catalog = JsonDocument.Parse(File.ReadAllText(Path.Combine(data, "index.json")));
        var assets = catalog.RootElement.GetProperty("items").Deserialize<Asset[]>(Json)!;
        for (int i = 0; i < assets.Length; i++)
        {
            assets[i].Id = i;
            assets[i].IndexSearchText();
        }
        Assets = assets;
        Parts = Read<Part[]>("parts.json").Where(p => p.Id != null && p.Slot != "other")
            .DistinctBy(p => (p.Slot, p.Gender, p.Name)).ToArray();
        Clips = Read<string[]>("clips.json");
        HeldItems = assets.Where(it => it.Path.EndsWith(".prefab", StringComparison.Ordinal) &&
            it.Path.StartsWith("Assets/Content/Equipment/", StringComparison.Ordinal) &&
            ((it.Path.StartsWith("Assets/Content/Equipment/Weapons/", StringComparison.Ordinal) &&
              !it.Path.Contains("/_", StringComparison.Ordinal)) || it.Name.Contains("InHand", StringComparison.Ordinal)))
            .OrderBy(it => it.Name, StringComparer.OrdinalIgnoreCase).ToArray();
    }

    T Read<T>(string file) => JsonSerializer.Deserialize<T>(File.ReadAllText(Path.Combine(data, file)), Json)!;

    public static string? Option(string[] args, string name)
    {
        int i = Array.IndexOf(args, name);
        return i >= 0 && i < args.Length - 1 ? args[i + 1] : null;
    }

    [GeneratedRegex(@"(?<=[a-z])(?=[A-Z])|_+")]
    private static partial Regex Words();

    public static string Friendly(string name) => Words().Replace(name, " ").Trim();
    public static bool Matches(string value, string query) => query.Split((char[]?)null, StringSplitOptions.RemoveEmptyEntries)
        .All(word => value.Contains(word, StringComparison.OrdinalIgnoreCase));

    public void Close()
    {
        closing.Cancel();
        StopCharacterPreview();
        iconPack?.Dispose();
        clipPack?.Dispose();
        heldPack?.Dispose();
    }

    static ZipArchive? OpenPack(string path)
    {
        if (!File.Exists(path))
            return null;
        try { return ZipFile.OpenRead(path); }
        catch (InvalidDataException) { }
        catch (IOException) { }
        return null;
    }

    public BitmapSource? WearableIcon(string? id) => PackIcon(iconPack, "w:", id);
    /// <summary>Middle-frame still of an animation clip (clip-icons.zip, build_clip_icons.py).</summary>
    public BitmapSource? ClipIcon(string? clip) => PackIcon(clipPack, "c:", clip);
    /// <summary>Picture of a held item, keyed by its asset path (held-icons.zip).</summary>
    public BitmapSource? HeldIcon(string? path) => PackIcon(heldPack, "h:", path);

    BitmapSource? PackIcon(ZipArchive? pack, string kind, string? id)
    {
        if (id == null || pack == null)
            return null;
        if (icons.TryGetValue(kind + id, out var cached))
            return cached;
        var hash = Convert.ToHexString(SHA256.HashData(Encoding.UTF8.GetBytes(id))).ToLowerInvariant();
        var entry = pack.GetEntry(hash[..16] + ".png");
        BitmapSource? image = null;
        if (entry != null)
        {
            try
            {
                using var contents = entry.Open();
                using var buffer = new MemoryStream();
                contents.CopyTo(buffer);
                buffer.Position = 0;
                image = BitmapFrame.Create(buffer, BitmapCreateOptions.None, BitmapCacheOption.OnLoad);
                if (image.CanFreeze)
                    image.Freeze();
            }
            catch (IOException) { }
            catch (NotSupportedException) { }
        }
        icons[kind + id] = image;
        return image;
    }

    public async Task<Prepared> PrepareAsync(string action, object data, CancellationToken queueCancellation)
    {
        using var queued = CancellationTokenSource.CreateLinkedTokenSource(queueCancellation, closing.Token);
        var payload = JsonSerializer.Serialize(data, Json);
        var key = (action, payload);
        Prepared? Existing() => prepared.TryGetValue(key, out var item) &&
            File.Exists(Path.Combine(item.Folder!, "scene.json")) &&
            (item.Preview == null || File.Exists(item.Preview)) ? item : null;
        queued.Token.ThrowIfCancellationRequested();
        if (Existing() is Prepared cached)
            return cached;
        await worker.WaitAsync(queued.Token);
        try
        {
            queued.Token.ThrowIfCancellationRequested();
            if (Existing() is Prepared completed)
                return completed;
            python ??= await LocatePythonAsync(source, closing.Token);
            queued.Token.ThrowIfCancellationRequested();
            string outText;
            string error = "";
            int code = 0;
            if (action == "character")
            {
                outText = await CharacterPreviewAsync(python, payload);
            }
            else if (action is "asset" or "map")
            {
                outText = await ServeAsync(python, "serve-asset", payload, TimeSpan.FromMinutes(10));
            }
            else
            {
                var start = BackendStart(python, action);
                using var timeout = CancellationTokenSource.CreateLinkedTokenSource(queued.Token);
                timeout.CancelAfter(TimeSpan.FromMinutes(30));
                (outText, error, code) = await ExecuteAsync(start, payload, timeout.Token);
            }
            Prepared? reply = null;
            try { reply = JsonSerializer.Deserialize<Prepared>(outText, Json); }
            catch (JsonException) { }
            if (code != 0 || reply?.Folder == null)
                throw new IOException(reply?.Error ?? (string.IsNullOrWhiteSpace(error) ?
                    "The model exporter returned no usable result." : error.Trim().Split('\n').Last()));
            if (prepared.Count >= 64)
                prepared.Remove(prepared.Keys.First());
            prepared[key] = reply;
            return reply;
        }
        finally
        {
            worker.Release();
        }
    }

    /// <summary>Start both preview workers in the background so the first click doesn’t pay for it.</summary>
    public async Task WarmUpAsync()
    {
        foreach (var mode in new[] { "serve-asset", "serve-character-fit" })
        {
            try
            {
                await worker.WaitAsync(closing.Token);
                try
                {
                    python ??= await LocatePythonAsync(source, closing.Token);
                    await ServeAsync(python, mode, "{\"warm\":true}", TimeSpan.FromMinutes(2));
                }
                finally
                {
                    worker.Release();
                }
            }
            catch (OperationCanceledException) { return; }
            catch (Exception error) when (error is IOException or InvalidOperationException or TimeoutException) { }
        }
    }

    /// <summary>Skin colours, tattoos, scars and makeup to pick from; the pictures come from the user's own game files.</summary>
    public async Task<Looks> LooksAsync()
    {
        var reply = await MapInfoAsync(new { looks = true }, CancellationToken.None);
        SkinChoice[] Colors(string list) => reply.GetProperty(list).EnumerateArray().Select(s =>
        {
            var brush = new System.Windows.Media.SolidColorBrush(
                (System.Windows.Media.Color)System.Windows.Media.ColorConverter.ConvertFromString(s.GetProperty("color").GetString()!));
            brush.Freeze();
            return new SkinChoice(s.GetProperty("key").GetString(), s.GetProperty("label").GetString()!, brush);
        }).ToArray();
        Choice[] Pictures(string list) => reply.GetProperty(list).EnumerateArray().Select(t =>
        {
            BitmapImage? icon = null;
            if (t.GetProperty("icon").GetString() is string file && File.Exists(file))
            {
                try
                {
                    icon = new BitmapImage();
                    icon.BeginInit();
                    icon.CacheOption = BitmapCacheOption.OnLoad;
                    icon.UriSource = new Uri(file);
                    icon.EndInit();
                    icon.Freeze();
                }
                catch (Exception problem) when (problem is IOException or NotSupportedException) { icon = null; }
            }
            return new Choice(t.GetProperty("key").GetString(), t.GetProperty("label").GetString()!, icon);
        }).ToArray();
        return new Looks(Colors("skins"), Pictures("tattoos"), Pictures("marks"), Pictures("makeup"), Colors("lips"), Colors("eyes"));
    }

    /// <summary>Map list and overview requests: answered by the same warm asset worker.</summary>
    public async Task<JsonElement> MapInfoAsync(object data, CancellationToken token)
    {
        using var queued = CancellationTokenSource.CreateLinkedTokenSource(token, closing.Token);
        await worker.WaitAsync(queued.Token);
        try
        {
            python ??= await LocatePythonAsync(source, closing.Token);
            var text = await ServeAsync(python, "serve-asset", JsonSerializer.Serialize(data, Json), TimeSpan.FromMinutes(10));
            var reply = JsonDocument.Parse(text).RootElement.Clone();
            if (reply.TryGetProperty("error", out var error))
                throw new IOException(error.GetString());
            return reply;
        }
        finally
        {
            worker.Release();
        }
    }

    ProcessStartInfo BackendStart(string executable, string action)
    {
        var start = StartInfo(executable, "-IB", backend, source, cache, action);
        start.RedirectStandardInput = true;
        start.StandardInputEncoding = new UTF8Encoding(encoderShouldEmitUTF8Identifier: false);
        return start;
    }

    Task<string> CharacterPreviewAsync(string executable, string payload) =>
        ServeAsync(executable, "serve-character-fit", payload, TimeSpan.FromSeconds(90));

    // One long-lived Python per mode keeps UnityPy imported and bundles warm between previews.
    async Task<string> ServeAsync(string executable, string mode, string payload, TimeSpan limit)
    {
        bool character = mode != "serve-asset";
        var process = character ? characterPreview : assetPreview;
        if (process == null || process.HasExited)
        {
            Stop(character);
            process = Process.Start(BackendStart(executable, mode)) ??
                throw new IOException("Couldn’t start the preview worker.");
            process.BeginErrorReadLine();
            process.StandardInput.AutoFlush = true;
            if (character) characterPreview = process; else assetPreview = process;
        }
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(closing.Token);
        timeout.CancelAfter(limit);
        try
        {
            // Let the active reply finish so the loaded bundles remain available to the latest selection.
            await process.StandardInput.WriteLineAsync(payload.AsMemory(), timeout.Token);
            return await process.StandardOutput.ReadLineAsync(timeout.Token) ??
                throw new IOException("The preview worker stopped. Retry to restart it.");
        }
        catch
        {
            Stop(character);
            throw;
        }
    }

    void StopCharacterPreview()
    {
        Stop(true);
        Stop(false);
    }

    void Stop(bool character)
    {
        var process = character ? characterPreview : assetPreview;
        if (process == null)
            return;
        if (character) characterPreview = null; else assetPreview = null;
        try { if (!process.HasExited) process.Kill(entireProcessTree: true); }
        catch (InvalidOperationException) { }
        catch (System.ComponentModel.Win32Exception) { }
        process.Dispose();
    }

    public static async Task<string> LocatePythonAsync(string source, CancellationToken closingToken)
    {
        var localAppData = Environment.GetEnvironmentVariable("LOCALAPPDATA") ??
            Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
        var profile = Environment.GetEnvironmentVariable("USERPROFILE") ??
            Environment.GetFolderPath(Environment.SpecialFolder.UserProfile);
        var managed = new[] { Path.Combine(localAppData, "Python"), Path.Combine(profile, "AppData", "Local", "Python") }
            .Distinct(StringComparer.OrdinalIgnoreCase)
            .Where(Directory.Exists)
            .SelectMany(local => Directory.EnumerateDirectories(local, "pythoncore-*").OrderDescending())
            .Select(path => Path.Combine(path, "python.exe"));
        var candidates = new[] { Environment.GetEnvironmentVariable("ROBRUN_PYTHON"),
            Path.Combine(AppContext.BaseDirectory, "python", "python.exe"),
            Path.Combine(source, ".venv", "Scripts", "python.exe") }
            .Concat(managed).Append("py.exe").Append("python.exe").OfType<string>().Distinct(StringComparer.OrdinalIgnoreCase);
        string? reason = null;
        foreach (var executable in candidates)
        {
            if (Path.IsPathRooted(executable) && !File.Exists(executable))
                continue;
            closingToken.ThrowIfCancellationRequested();
            using var timeout = CancellationTokenSource.CreateLinkedTokenSource(closingToken);
            timeout.CancelAfter(TimeSpan.FromSeconds(20));
            try
            {
                var (output, error, code) = await ExecuteAsync(StartInfo(executable, "-IB", "-c",
                    "import sys, UnityPy, numpy; print(sys.executable)"), null, timeout.Token);
                var path = output.Trim().Split('\n').Last().Trim();
                if (code == 0 && File.Exists(path))
                    return path;
                if (Path.IsPathRooted(executable))
                    reason ??= error.Trim().Split('\n').Last();
            }
            catch (System.ComponentModel.Win32Exception error)
            {
                if (Path.IsPathRooted(executable))
                    reason ??= error.Message;
            }
            catch (OperationCanceledException) when (!closingToken.IsCancellationRequested) { }
        }
        throw new IOException("Couldn’t start a Python with UnityPy and NumPy. Set ROBRUN_PYTHON to the original porter’s python.exe and reopen the app." +
            (string.IsNullOrWhiteSpace(reason) ? "" : $"\n{reason}"));
    }

    static ProcessStartInfo StartInfo(string executable, params string[] arguments)
    {
        var info = new ProcessStartInfo(executable)
        {
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8
        };
        info.Environment["PYTHONUTF8"] = "1";
        if (bundlesFolder.Length > 0) info.Environment["ROBRUN_BUNDLES"] = bundlesFolder;
        if (dataFolder.Length > 0) info.Environment["ROBRUN_DATA"] = dataFolder;
        foreach (var arg in arguments)
            info.ArgumentList.Add(arg);
        return info;
    }

    static async Task<(string Output, string Error, int Code)> ExecuteAsync(
        ProcessStartInfo info, string? input, CancellationToken token)
    {
        using var process = Process.Start(info) ?? throw new IOException("Couldn’t start the model exporter.");
        using var stop = token.Register(() =>
        {
            try { if (!process.HasExited) process.Kill(entireProcessTree: true); }
            catch (InvalidOperationException) { }
            catch (System.ComponentModel.Win32Exception) { }
        });
        var output = process.StandardOutput.ReadToEndAsync();
        var error = process.StandardError.ReadToEndAsync();
        try
        {
            if (input != null)
            {
                await process.StandardInput.WriteAsync(input.AsMemory(), token);
                process.StandardInput.Close();
            }
            await process.WaitForExitAsync(token);
        }
        catch (OperationCanceledException)
        {
            // The token killed the process tree. Wait for its exit before the next request can reuse the cache.
            await process.WaitForExitAsync();
            throw;
        }
        return (await output, await error, process.ExitCode);
    }

    /// <summary>Blender's add-on asks the app to edit a character it imported: {"edit": job, "rig": name}.</summary>
    public event Action<CharacterJob, string>? EditRequested;

    public void ListenForBlender()
    {
        _ = Task.Run(async () =>
        {
            TcpListener listener;
            try { listener = new TcpListener(IPAddress.Loopback, 38631); listener.Start(); }
            catch (SocketException) { return; }  // another copy of the app has the port
            using var stop = closing.Token.Register(listener.Stop);
            while (!closing.IsCancellationRequested)
            {
                try
                {
                    using var client = await listener.AcceptTcpClientAsync(closing.Token);
                    using var reader = new StreamReader(client.GetStream(), Encoding.UTF8);
                    using var doc = JsonDocument.Parse(await reader.ReadToEndAsync(closing.Token));
                    var root = doc.RootElement;
                    var job = root.GetProperty("edit").Deserialize<CharacterJob>(Json);
                    if (job != null)
                        EditRequested?.Invoke(job, root.GetProperty("rig").GetString() ?? "");
                }
                catch (OperationCanceledException) { return; }
                catch (Exception problem) when (problem is IOException or JsonException or SocketException
                    or KeyNotFoundException or InvalidOperationException) { }
            }
        });
    }

    public async Task SendAsync(string folder, string name, string? replace = null)
    {
        using var timeout = CancellationTokenSource.CreateLinkedTokenSource(closing.Token);
        timeout.CancelAfter(TimeSpan.FromSeconds(4));
        using var client = new TcpClient();
        try
        {
            await client.ConnectAsync("127.0.0.1", 38630, timeout.Token);
            await client.GetStream().WriteAsync(JsonSerializer.SerializeToUtf8Bytes(new { dir = folder, name, replace }, Json),
                timeout.Token);
            client.Client.Shutdown(SocketShutdown.Send);
        }
        catch (Exception problem) when (problem is SocketException or IOException or OperationCanceledException)
        {
            throw new IOException("Blender didn’t receive the export. Open Blender and enable the Rob The Run add-on, then retry.", problem);
        }
    }
}

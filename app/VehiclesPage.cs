using System.IO;
using System.Text.Json;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Media;

namespace Porter;

/// <summary>A vehicle model and the skins the game ships for it (SkinCenter_* for cars, Decor_* for helicopters).</summary>
internal sealed class Vehicle : System.ComponentModel.INotifyPropertyChanged
{
    public Vehicle(string label, Skin[] skins) { Label = label; Skins = skins; }
    public string Label { get; }
    public Skin[] Skins { get; }
    public System.Windows.Media.ImageSource? Thumb => Skins.Length > 0 ? Skins[0].Thumb : null;
    public void Changed() => PropertyChanged?.Invoke(this, new(nameof(Thumb)));
    public event System.ComponentModel.PropertyChangedEventHandler? PropertyChanged;
}
internal sealed class Skin : System.ComponentModel.INotifyPropertyChanged
{
    public Skin(Asset asset, string label, string shortLabel) { Asset = asset; Label = label; Short = shortLabel; }
    public Asset Asset { get; }
    public string Label { get; }
    public string Short { get; }
    System.Windows.Media.ImageSource? thumb;
    public System.Windows.Media.ImageSource? Thumb
    {
        get => thumb;
        set { thumb = value; PropertyChanged?.Invoke(this, new(nameof(Thumb))); PropertyChanged?.Invoke(this, new(nameof(Waiting))); }
    }
    public Visibility Waiting => thumb == null ? Visibility.Visible : Visibility.Collapsed;
    public event System.ComponentModel.PropertyChangedEventHandler? PropertyChanged;
}

public partial class MainWindow
{
    static readonly Regex VehicleSkin = new(@"^Assets/Content/Vehicles/(Cars|Helicopters)/([^/]+)/(?:SkinCenter|Decor)_\2(?:_(.+))?\.prefab$",
        RegexOptions.IgnoreCase);
    readonly CamRequest vehicleRequest = new();
    bool vehiclesVisible, sendingVehicle, vehiclesFilled;
    Prepared? currentVehicle;
    string vehicleStatus = "Pick a vehicle, then a skin.";

    void VehicleStatus(string text) { vehicleStatus = text; ShowStatus(); }

    void OpenVehicles()
    {
        if (vehiclesFilled)
            return;
        vehiclesFilled = true;
        var vehicles = library.Assets
            .Select(a => (Asset: a, Match: VehicleSkin.Match(a.Path)))
            .Where(x => x.Match.Success)
            .GroupBy(x => x.Match.Groups[2].Value, StringComparer.OrdinalIgnoreCase)
            .Select(g => new Vehicle(
                Library.Friendly(g.Key) + (g.First().Match.Groups[1].Value.Equals("Helicopters", StringComparison.OrdinalIgnoreCase) ? " (helicopter)" : ""),
                g.OrderBy(x => x.Match.Groups[3].Value, StringComparer.OrdinalIgnoreCase)
                 .Select(x => new Skin(x.Asset, SkinLabel(x.Match.Groups[3].Value), ShortLabel(x.Match.Groups[3].Value))).ToArray()))
            .OrderBy(v => v.Label, StringComparer.CurrentCultureIgnoreCase).ToArray();
        VehicleList.ItemsSource = vehicles;
        VehicleStatus(vehicles.Length == 0 ? "No vehicles in the library. Run the first-start setup again." :
            $"{vehicles.Length} vehicles. Pick one, then a skin.");
        if (vehicles.Length > 0)
            VehicleList.SelectedIndex = 0;
        _ = MakeThumbsAsync(vehicles);
    }

    static string ShortLabel(string id)
    {
        var label = SkinLabel(id);
        return label.StartsWith("Skin ", StringComparison.Ordinal) ? label[5..] : label;
    }

    // Pictures live outside the app folder so a new app version (unzipped elsewhere) keeps them.
    // The developer layout keeps them in its own cache. File names carry a version (.v1) for future look changes.
    string ThumbFolder => library.CacheFolder.EndsWith("desktop-cache", StringComparison.OrdinalIgnoreCase)
        ? Path.Combine(library.CacheFolder, "vehicle-thumbs")
        : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "RobTheRun", "vehicle-thumbs");

    /// <summary>Card pictures: one render per skin, made once from the game files and kept on disk.</summary>
    async Task MakeThumbsAsync(Vehicle[] vehicles)
    {
        Directory.CreateDirectory(ThumbFolder);
        var all = vehicles.SelectMany(v => v.Skins.Select(s => (v, s))).ToList();
        string File(Skin s) => Path.Combine(ThumbFolder, Regex.Replace(s.Asset.Name, @"[^A-Za-z0-9_.-]", "_") + ".v1.png");
        foreach (var (v, s) in all)
            if (System.IO.File.Exists(File(s)))
            {
                try { s.Thumb = LoadPng(File(s)); v.Changed(); } catch (Exception) { }
            }
        int done() => all.Count(x => x.s.Thumb != null);
        while (!closed)
        {
            if (!vehiclesVisible) { await Task.Delay(1000); continue; }  // only work while the tab is open
            ThumbProgress.Text = done() < all.Count ? $"making pictures {done()}/{all.Count}" : "";
            // the vehicle on screen first, then the first skin of every vehicle, then the rest
            var current = VehicleList.SelectedItem as Vehicle;
            var next = all.Where(x => x.s.Thumb == null)
                .OrderBy(x => x.v == current ? 0 : x.s == x.v.Skins[0] ? 1 : 2).Select(x => ((Vehicle, Skin)?)x).FirstOrDefault();
            if (next is not var (vehicle, skin))
                break;
            try
            {
                var result = await library.PrepareAsync("asset", skin.Asset.Id, CancellationToken.None);
                if (result.Preview == null) throw new IOException("no mesh");
                var model = await Task.Run(() => OrbitView.Read(result.Preview));
                var picture = OrbitView.Snapshot(model, 296, 168);
                SavePng(picture, File(skin));
                skin.Thumb = picture;
            }
            catch (Exception) when (!closed)
            {
                skin.Thumb = new System.Windows.Media.Imaging.WriteableBitmap(1, 1, 96, 96, PixelFormats.Pbgra32, null);
            }
            vehicle.Changed();
            await Task.Delay(50);
        }
        ThumbProgress.Text = "";
    }

    static System.Windows.Media.Imaging.BitmapSource LoadPng(string path)
    {
        var image = new System.Windows.Media.Imaging.BitmapImage();
        image.BeginInit();
        image.CacheOption = System.Windows.Media.Imaging.BitmapCacheOption.OnLoad;
        image.UriSource = new Uri(path);
        image.EndInit();
        image.Freeze();
        return image;
    }

    static void SavePng(System.Windows.Media.Imaging.BitmapSource picture, string path)
    {
        var encoder = new System.Windows.Media.Imaging.PngBitmapEncoder();
        encoder.Frames.Add(System.Windows.Media.Imaging.BitmapFrame.Create(picture));
        var tmp = path + ".tmp";
        using (var stream = System.IO.File.Create(tmp)) encoder.Save(stream);
        System.IO.File.Move(tmp, path, true);
    }

    static string SkinLabel(string id)
    {
        if (id.Length == 0) return "Skin 1";  // one-skin vehicles (LonghornGuard, LonghornOutrider) have no suffix
        var words = Library.Friendly(id.Replace('_', ' '));
        return Regex.IsMatch(words, @"^\d+$") ? $"Skin {int.Parse(words)}" : Regex.Replace(words, @"\b0+(\d)", "$1");
    }

    void VehicleChanged(object sender, SelectionChangedEventArgs e)
    {
        if (VehicleList.SelectedItem is not Vehicle vehicle)
            return;
        SkinList.ItemsSource = vehicle.Skins;
        SkinList.SelectedIndex = 0;
    }

    void SkinChanged(object sender, SelectionChangedEventArgs e) => _ = UpdateVehicleAsync();
    void RetryVehicle(object sender, RoutedEventArgs e) => _ = UpdateVehicleAsync();
    void FrameVehicle(object sender, RoutedEventArgs e) => VehicleView.Frame();
    void OpenVehicleFolder(object sender, RoutedEventArgs e) => OpenFolder(currentVehicle?.Folder);

    async Task UpdateVehicleAsync()
    {
        var cancel = vehicleRequest.Replace();
        var vehicle = VehicleList.SelectedItem as Vehicle;
        var skin = SkinList.SelectedItem as Skin;
        currentVehicle = null;
        VehicleFrame.IsEnabled = VehicleSend.IsEnabled = VehicleFolder.IsEnabled = false;
        VehicleRetry.Visibility = Visibility.Collapsed;
        VehicleOverlay.Visibility = Visibility.Visible;
        VehicleTitle.Text = vehicle?.Label ?? "Vehicle preview";
        VehicleDetail.Text = skin == null ? "Pick a vehicle, then a skin." : $"{skin.Label}  ·  {skin.Asset.Name}";
        if (vehicle == null || skin == null)
        {
            VehicleView.Show(null, false);
            VehicleOverlay.Text = "Pick a vehicle";
            return;
        }
        VehicleOverlay.Text = "Loading vehicle…";
        VehicleStatus($"Loading {vehicle.Label}, {skin.Label}. The first load of a vehicle takes a moment.");
        try
        {
            await Task.Delay(120, cancel);
            var result = await library.PrepareAsync("asset", skin.Asset.Id, cancel);
            cancel.ThrowIfCancellationRequested();
            if (result.Meshes == 0 || result.Preview == null)
                throw new IOException("This vehicle has no visible mesh.");
            var geometry = await LoadModelAsync(result.Preview);
            cancel.ThrowIfCancellationRequested();
            currentVehicle = result;
            VehicleView.Show(geometry, false);
            VehicleOverlay.Visibility = Visibility.Collapsed;
            VehicleFrame.IsEnabled = VehicleFolder.IsEnabled = true;
            VehicleSend.IsEnabled = !sendingVehicle;
            VehicleStatus($"{vehicle.Label}, {skin.Label} is ready to send.");
        }
        catch (OperationCanceledException) when (cancel.IsCancellationRequested || closed) { }
        catch (Exception problem)
        {
            if (cancel.IsCancellationRequested || closed)
                return;
            VehicleOverlay.Text = $"Couldn’t load the vehicle.\n{ErrorMessage(problem)}";
            VehicleRetry.Visibility = Visibility.Visible;
            VehicleStatus("Preview failed. Retry, or check the library files.");
        }
    }

    /// <summary>The skin's paint colour, read from the exported materials (shown as a dot next to the skin).</summary>
    static Brush? PaintSwatch(string folder)
    {
        try
        {
            using var doc = JsonDocument.Parse(File.ReadAllText(Path.Combine(folder, "scene.json")));
            foreach (var mat in doc.RootElement.GetProperty("mats").EnumerateObject())
                if (mat.Value.TryGetProperty("col", out var col) && col.TryGetProperty("_MainColor", out var c))
                {
                    byte B(int i) => (byte)Math.Clamp(Math.Round(c[i].GetDouble() * 255), 0, 255);
                    var brush = new SolidColorBrush(Color.FromRgb(B(0), B(1), B(2)));
                    brush.Freeze();
                    return brush;
                }
        }
        catch (Exception error) when (error is IOException or JsonException or KeyNotFoundException or InvalidOperationException) { }
        return null;
    }

    async void SendVehicle(object sender, RoutedEventArgs e)
    {
        if (sendingVehicle || currentVehicle?.Folder is not string folder || VehicleList.SelectedItem is not Vehicle vehicle
            || SkinList.SelectedItem is not Skin skin)
            return;
        sendingVehicle = true;
        VehicleSend.IsEnabled = false;
        VehicleStatus($"Sending {vehicle.Label} to Blender…");
        try
        {
            await library.SendAsync(folder, Regex.Replace($"{vehicle.Label} {skin.Label}", @"[^A-Za-z0-9]+", "_").Trim('_'));
            VehicleStatus($"Sent {vehicle.Label}, {skin.Label}. Check the Rob Run panel in Blender for the import result.");
        }
        catch (IOException error) { if (!closed) VehicleStatus(error.Message); }
        finally { sendingVehicle = false; VehicleSend.IsEnabled = currentVehicle != null; }
    }
}

using System.IO;
using System.Text.Json;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;

namespace Porter;

internal sealed record MapChoice(string Key, string Label);
internal sealed record PlotSpot(int Id, string Name, double X, double Z);
internal sealed record PlotChoice(string? House, string? Fence);
internal sealed record Option(string? Value, string Label);

public partial class MainWindow
{
    readonly CamRequest areaRequest = new();
    readonly CamRequest mapRequest = new();
    string mapStatus = "Choose a map, then drag a box over the part you want.";
    bool mapsListed, sendingArea;
    MapChoice? map;
    double[] frame = [0, 0, 1, 1];
    float[][] boxes = [];
    double[]? area;          // world rect x0, z0, x1, z1 (Unity metres)
    Point? selectStart, panStart;
    Prepared? currentArea;
    PlotSpot[] plots = [];
    PlotSpot? selectedPlot;
    bool fillingPlot;
    // Houses chosen per map, kept while switching maps.
    readonly Dictionary<string, Dictionary<int, PlotChoice>> houses = new();
    Dictionary<int, PlotChoice> MapHouses => houses.TryGetValue(map?.Key ?? "", out var d) ? d : houses[map?.Key ?? ""] = new();

    void MapStatus(string text) { mapStatus = text; ShowStatus(); }

    async Task OpenMapsAsync()
    {
        if (mapsListed)
            return;
        mapsListed = true;
        MapOverlay.Text = "Loading maps…";
        try
        {
            var reply = await library.MapInfoAsync(new { list = true }, CancellationToken.None);
            var choices = reply.GetProperty("maps").EnumerateArray()
                .Select(m => new MapChoice(m.GetProperty("key").GetString()!, m.GetProperty("label").GetString()!)).ToArray();
            MapPicker.ItemsSource = choices;
            MapPicker.SelectedIndex = 0;
            var skies = await library.MapInfoAsync(new { skies = true }, CancellationToken.None);
            SkyPicker.ItemsSource = skies.GetProperty("skies").EnumerateArray()
                .Select(m => new MapChoice(m.GetProperty("key").GetString()!, m.GetProperty("label").GetString()!)).ToArray();
            SkyPicker.SelectedIndex = 0;
            SkySend.IsEnabled = true;
        }
        catch (Exception problem)
        {
            mapsListed = false;
            if (!closed)
                MapOverlay.Text = $"Couldn’t read the maps.\n{ErrorMessage(problem)}";
        }
    }

    async void MapChanged(object sender, SelectionChangedEventArgs e)
    {
        if (MapPicker.SelectedItem is not MapChoice choice)
            return;
        var cancel = mapRequest.Replace();
        map = null;
        area = null;
        boxes = [];
        MapBox.Visibility = Visibility.Collapsed;
        MapImage.Source = null;
        ClearArea("Drag a box on the map");
        AreaTitle.Text = $"{choice.Label} area";
        AreaDetail.Text = "The selected area appears here in 3D.";
        MapCount.Text = "Drag a box on the map to choose an area.";
        MapOverlay.Visibility = Visibility.Visible;
        MapOverlay.Text = $"Drawing the {choice.Label} overview…\nThe first time takes up to a minute; after that it opens instantly.";
        MapStatus($"Opening {choice.Label}…");
        try
        {
            var reply = await library.MapInfoAsync(new { overview = choice.Key }, cancel);
            cancel.ThrowIfCancellationRequested();
            var picture = reply.GetProperty("overview").GetString()!;
            var boxFile = reply.GetProperty("boxes").GetString()!;
            var span = reply.GetProperty("frame").EnumerateArray().Select(v => v.GetDouble()).ToArray();
            var spots = reply.TryGetProperty("plots", out var list) ? list.EnumerateArray().Select(p => new PlotSpot(
                p.GetProperty("id").GetInt32(), p.GetProperty("name").GetString()!, p.GetProperty("x").GetDouble(),
                p.GetProperty("z").GetDouble())).ToArray() : [];
            Option[] Options(string property, string none) => reply.TryGetProperty(property, out var o)
                ? o.EnumerateObject().Select(e => new Option(e.Name, e.Value.GetString()!)).Prepend(new Option(null, none)).ToArray()
                : [new Option(null, none)];
            var houseOptions = Options("houses", "No house");
            var fenceOptions = Options("fences", "No fence");
            var (image, rows) = await Task.Run(() =>
            {
                var bitmap = new BitmapImage();
                bitmap.BeginInit();
                bitmap.CacheOption = BitmapCacheOption.OnLoad;
                bitmap.UriSource = new Uri(picture);
                bitmap.EndInit();
                bitmap.Freeze();
                return (bitmap, JsonSerializer.Deserialize<float[][]>(File.ReadAllText(boxFile))!);
            });
            cancel.ThrowIfCancellationRequested();
            map = choice;
            frame = span;
            boxes = rows;
            MapLayer.Width = MapImage.Width = image.PixelWidth;
            MapLayer.Height = MapImage.Height = image.PixelHeight;
            MapImage.Source = image;
            MapOverlay.Visibility = Visibility.Collapsed;
            plots = spots;
            fillingPlot = true;
            PlotHouse.ItemsSource = houseOptions;
            PlotFence.ItemsSource = fenceOptions;
            fillingPlot = false;
            SelectPlot(null);
            PlotPanel.Visibility = plots.Length > 0 ? Visibility.Visible : Visibility.Collapsed;
            FitMap();
            MapStatus($"{choice.Label}: drag a box over the part you want to port. Scroll to zoom in first for small areas.");
        }
        catch (OperationCanceledException) when (cancel.IsCancellationRequested || closed) { }
        catch (Exception problem)
        {
            if (!closed && !cancel.IsCancellationRequested)
                MapOverlay.Text = $"Couldn’t draw the map.\n{ErrorMessage(problem)}";
        }
    }

    // Picture pixels <-> Unity world metres. North (+Z) is up on the picture.
    double PixelsPerMetre => MapLayer.Width / Math.Max(frame[2] - frame[0], frame[3] - frame[1]);
    (double X, double Z) ToWorld(Point p) => (frame[0] + p.X / PixelsPerMetre, frame[3] - p.Y / PixelsPerMetre);
    Point ToPicture(double x, double z) => new((x - frame[0]) * PixelsPerMetre, (frame[3] - z) * PixelsPerMetre);

    void FitMap()
    {
        if (MapImage.Source == null || MapFrame.ActualWidth < 1)
            return;
        double scale = Math.Min(MapFrame.ActualWidth / MapLayer.Width, MapFrame.ActualHeight / MapLayer.Height);
        var m = Matrix.Identity;
        m.Scale(scale, scale);
        m.Translate((MapFrame.ActualWidth - MapLayer.Width * scale) / 2, (MapFrame.ActualHeight - MapLayer.Height * scale) / 2);
        MapTransform.Matrix = m;
        MapBox.StrokeThickness = 2 / scale;
        DrawPlots();
    }

    void MapResized(object sender, SizeChangedEventArgs e)
    {
        if (e.PreviousSize.Width < 1)
            FitMap();
    }

    void MapWheel(object sender, MouseWheelEventArgs e)
    {
        if (map == null)
            return;
        var m = MapTransform.Matrix;
        double fit = Math.Min(MapFrame.ActualWidth / MapLayer.Width, MapFrame.ActualHeight / MapLayer.Height);
        double factor = Math.Pow(1.2, e.Delta / 120.0);
        factor = Math.Clamp(m.M11 * factor, fit * 0.7, 60) / m.M11;
        var at = e.GetPosition(MapFrame);
        m.ScaleAt(factor, factor, at.X, at.Y);
        MapTransform.Matrix = m;
        MapBox.StrokeThickness = 2 / m.M11;
        DrawPlots();
        e.Handled = true;
    }

    void MapMouseDown(object sender, MouseButtonEventArgs e)
    {
        if (map == null)
            return;
        if (e.ChangedButton == MouseButton.Left && e.ClickCount == 2)
        {
            FitMap();
            return;
        }
        if (e.ChangedButton == MouseButton.Left && PlotAt(e.GetPosition(MapLayer)) is PlotSpot hit)
        {
            SelectPlot(hit);
            e.Handled = true;
            return;
        }
        if (e.ChangedButton == MouseButton.Left)
        {
            selectStart = Clamp(e.GetPosition(MapLayer));
            DrawBox(selectStart.Value, selectStart.Value);
        }
        else
        {
            panStart = e.GetPosition(MapFrame);
            MapFrame.Cursor = Cursors.SizeAll;
        }
        MapFrame.CaptureMouse();
        e.Handled = true;
    }

    void MapMouseMove(object sender, MouseEventArgs e)
    {
        if (selectStart is Point start)
        {
            var end = Clamp(e.GetPosition(MapLayer));
            DrawBox(start, end);
            ShowCounts(Rect(start, end));
        }
        else if (panStart is Point from)
        {
            var now = e.GetPosition(MapFrame);
            var m = MapTransform.Matrix;
            m.Translate(now.X - from.X, now.Y - from.Y);
            MapTransform.Matrix = m;
            panStart = now;
        }
    }

    void MapMouseUp(object sender, MouseButtonEventArgs e)
    {
        MapFrame.ReleaseMouseCapture();
        MapFrame.Cursor = Cursors.Cross;
        panStart = null;
        if (selectStart is not Point start)
            return;
        selectStart = null;
        var end = Clamp(e.GetPosition(MapLayer));
        if (Math.Abs(end.X - start.X) * MapTransform.Matrix.M11 < 5 || Math.Abs(end.Y - start.Y) * MapTransform.Matrix.M11 < 5)
        {
            // A click, not a drag: keep the previous selection.
            if (area != null) { var a = ToPicture(area[0], area[1]); var b = ToPicture(area[2], area[3]); DrawBox(a, b); ShowCounts(area); }
            else MapBox.Visibility = Visibility.Collapsed;
            return;
        }
        area = Rect(start, end);
        ShowCounts(area);
        _ = UpdateAreaAsync();
    }

    Point Clamp(Point p) => new(Math.Clamp(p.X, 0, MapLayer.Width), Math.Clamp(p.Y, 0, MapLayer.Height));

    double[] Rect(Point a, Point b)
    {
        var (x0, z0) = ToWorld(a);
        var (x1, z1) = ToWorld(b);
        return [Math.Min(x0, x1), Math.Min(z0, z1), Math.Max(x0, x1), Math.Max(z0, z1)];
    }

    void DrawBox(Point a, Point b)
    {
        Canvas.SetLeft(MapBox, Math.Min(a.X, b.X));
        Canvas.SetTop(MapBox, Math.Min(a.Y, b.Y));
        MapBox.Width = Math.Abs(b.X - a.X);
        MapBox.Height = Math.Abs(b.Y - a.Y);
        MapBox.Visibility = Visibility.Visible;
    }

    (int Ground, int Props, int Clutter) CountArea(double[] r)
    {
        int ground = 0, props = 0, clutter = 0;
        foreach (var b in boxes)
        {
            int kind = (int)b[4];
            if (kind == 0)
            {
                if (MapGround.IsChecked == true && b[2] >= r[0] && b[0] <= r[2] && b[3] >= r[1] && b[1] <= r[3])
                    ground++;
                continue;
            }
            double cx = (b[0] + b[2]) / 2, cz = (b[1] + b[3]) / 2;
            if (cx < r[0] || cx > r[2] || cz < r[1] || cz > r[3])
                continue;
            if (kind == 1 && MapProps.IsChecked == true) props++;
            if (kind == 2 && MapClutter.IsChecked == true) clutter++;
        }
        return (ground, props, clutter);
    }

    void ShowCounts(double[] r)
    {
        var (ground, props, clutter) = CountArea(r);
        int built = HousesIn(r);
        MapCount.Text = $"{r[2] - r[0]:0} × {r[3] - r[1]:0} m   ·   {ground} ground pieces · {props} buildings and props · {clutter} small clutter" +
            (built > 0 ? $" · {built} plot{(built == 1 ? "" : "s")} with a house or fence" : "");
    }

    void MapOptionChanged(object sender, RoutedEventArgs e)
    {
        if (area == null)
            return;
        ShowCounts(area);
        _ = UpdateAreaAsync();
    }

    void ClearArea(string overlay)
    {
        currentArea = null;
        AreaFrame.IsEnabled = AreaSend.IsEnabled = AreaFolder.IsEnabled = false;
        AreaRetry.Visibility = Visibility.Collapsed;
        AreaView.Show(null, false);
        AreaOverlay.Visibility = Visibility.Visible;
        AreaOverlay.Text = overlay;
    }

    object AreaJob() => new
    {
        map = map!.Key, rect = area!, ground = MapGround.IsChecked == true,
        props = MapProps.IsChecked == true, clutter = MapClutter.IsChecked == true,
        plots = MapHouses.ToDictionary(p => p.Key.ToString(), p => p.Value)
    };

    int HousesIn(double[] r) => plots.Count(p => MapHouses.ContainsKey(p.Id) &&
        p.X >= r[0] && p.X <= r[2] && p.Z >= r[1] && p.Z <= r[3]);

    PlotSpot? PlotAt(Point at)
    {
        double reach = 14 / MapTransform.Matrix.M11;
        return plots.Select(p => (Plot: p, Distance: (ToPicture(p.X, p.Z) - at).Length))
            .Where(p => p.Distance <= reach).OrderBy(p => p.Distance).Select(p => p.Plot).FirstOrDefault();
    }

    static string PlotLabel(PlotSpot p) => "Plot " + (int.Parse(p.Name.Split('_')[1]) + 1);

    void SelectPlot(PlotSpot? plot)
    {
        selectedPlot = plot;
        fillingPlot = true;
        PlotName.Text = plot == null ? "No plot selected" : PlotLabel(plot);
        PlotHouse.IsEnabled = PlotFence.IsEnabled = PlotAll.IsEnabled = plot != null;
        var choice = plot != null && MapHouses.TryGetValue(plot.Id, out var c) ? c : new PlotChoice(null, null);
        PlotHouse.SelectedItem = (PlotHouse.ItemsSource as Option[])?.FirstOrDefault(o => o.Value == choice.House);
        PlotFence.SelectedItem = (PlotFence.ItemsSource as Option[])?.FirstOrDefault(o => o.Value == choice.Fence);
        fillingPlot = false;
        DrawPlots();
    }

    void PlotChoiceChanged(object sender, SelectionChangedEventArgs e)
    {
        if (fillingPlot || selectedPlot == null)
            return;
        var choice = new PlotChoice((PlotHouse.SelectedItem as Option)?.Value, (PlotFence.SelectedItem as Option)?.Value);
        if (choice.House == null && choice.Fence == null)
            MapHouses.Remove(selectedPlot.Id);
        else
            MapHouses[selectedPlot.Id] = choice;
        HousesChanged();
    }

    void PlotUseOnAll(object sender, RoutedEventArgs e)
    {
        if (selectedPlot == null)
            return;
        var choice = MapHouses.TryGetValue(selectedPlot.Id, out var c) ? c : null;
        foreach (var p in plots)
        {
            if (choice == null) MapHouses.Remove(p.Id); else MapHouses[p.Id] = choice;
        }
        HousesChanged();
    }

    void PlotClear(object sender, RoutedEventArgs e)
    {
        MapHouses.Clear();
        SelectPlot(selectedPlot);
        HousesChanged();
    }

    void HousesChanged()
    {
        DrawPlots();
        if (area == null)
        {
            MapStatus("House saved. Drag a box over the plots you want, then send.");
            return;
        }
        ShowCounts(area);
        _ = UpdateAreaAsync();
    }

    void DrawPlots()
    {
        PlotLayer.Children.Clear();
        if (map == null)
            return;
        double scale = MapTransform.Matrix.M11, radius = 8 / scale;
        foreach (var p in plots)
        {
            bool built = MapHouses.ContainsKey(p.Id), chosen = p == selectedPlot;
            var dot = new System.Windows.Shapes.Ellipse
            {
                Width = radius * 2, Height = radius * 2,
                Fill = new SolidColorBrush(built ? Color.FromRgb(232, 122, 40) : Color.FromArgb(150, 255, 255, 255)),
                Stroke = chosen ? Brushes.Yellow : new SolidColorBrush(Color.FromRgb(23, 38, 51)),
                StrokeThickness = (chosen ? 3 : 1.5) / scale
            };
            var at = ToPicture(p.X, p.Z);
            Canvas.SetLeft(dot, at.X - radius);
            Canvas.SetTop(dot, at.Y - radius);
            PlotLayer.Children.Add(dot);
        }
    }

    async Task UpdateAreaAsync()
    {
        var cancel = areaRequest.Replace();
        if (map == null || area == null)
            return;
        var (ground, props, clutter) = CountArea(area);
        AreaTitle.Text = $"{map.Label} area";
        AreaDetail.Text = $"{area[2] - area[0]:0} × {area[3] - area[1]:0} m around ({(area[0] + area[2]) / 2:0}, {(area[1] + area[3]) / 2:0})";
        if (ground + props + clutter + HousesIn(area) == 0)
        {
            ClearArea("Nothing is inside this box.\nDrag a bigger area or tick more object types.");
            MapStatus("The box is empty.");
            return;
        }
        int total = ground + props + clutter;
        ClearArea(total > 1500 ? $"Building {total:N0} objects…\nA large area can take a minute the first time." : "Building the area…");
        MapStatus($"Preparing {total:N0} objects from {map.Label}…");
        try
        {
            await Task.Delay(150, cancel);
            var result = await library.PrepareAsync("map", AreaJob(), cancel);
            cancel.ThrowIfCancellationRequested();
            if (result.Meshes == 0 || result.Preview == null)
            {
                ClearArea("This area has no visible meshes.");
                return;
            }
            var geometry = await Task.Run(() => OrbitView.Read(result.Preview));
            cancel.ThrowIfCancellationRequested();
            currentArea = result;
            AreaView.Show(geometry, false);
            AreaOverlay.Visibility = Visibility.Collapsed;
            AreaFrame.IsEnabled = AreaFolder.IsEnabled = true;
            AreaSend.IsEnabled = !sendingArea;
            MapStatus($"{map.Label} area is ready to send: {result.Meshes:N0} meshes.");
        }
        catch (OperationCanceledException) when (cancel.IsCancellationRequested || closed) { }
        catch (Exception problem)
        {
            if (cancel.IsCancellationRequested || closed)
                return;
            AreaOverlay.Text = $"Couldn’t build the area.\n{ErrorMessage(problem)}";
            AreaRetry.Visibility = Visibility.Visible;
            MapStatus("Area preview failed.");
        }
    }

    async void SendSky(object sender, RoutedEventArgs e)
    {
        if (SkyPicker.SelectedItem is not MapChoice sky)
            return;
        SkySend.IsEnabled = false;
        MapStatus($"Sending the {sky.Label} sky to Blender…");
        try
        {
            var reply = await library.MapInfoAsync(new { sky = sky.Key }, CancellationToken.None);
            await library.SendAsync(reply.GetProperty("folder").GetString()!, $"Sky_{sky.Key}");
            MapStatus($"Sent the {sky.Label} sky. In Blender: Shader Editor > World > ROB RUN SKY CONTROLS to adjust it.");
        }
        catch (Exception problem) { MapStatus($"Couldn’t send the sky. {ErrorMessage(problem)}"); }
        finally { SkySend.IsEnabled = true; }
    }

    async void SendArea(object sender, RoutedEventArgs e)
    {
        if (sendingArea || currentArea?.Folder is not string folder || map == null)
            return;
        sendingArea = true;
        AreaSend.IsEnabled = false;
        MapStatus($"Sending the {map.Label} area to Blender…");
        try
        {
            await library.SendAsync(folder, $"{map.Label.Replace(' ', '_')}_area");
            MapStatus("Sent the area. Blender may pause for a moment while it builds; check the Rob Run panel for the result.");
        }
        catch (IOException error) { if (!closed) MapStatus(error.Message); }
        finally { sendingArea = false; AreaSend.IsEnabled = currentArea != null; }
    }

    void FrameArea(object sender, RoutedEventArgs e) => AreaView.Frame();
    void RetryArea(object sender, RoutedEventArgs e) => _ = UpdateAreaAsync();
    void OpenAreaFolder(object sender, RoutedEventArgs e) => OpenFolder(currentArea?.Folder);
}

using System.Diagnostics;
using System.IO;
using System.Text.RegularExpressions;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Data;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Media3D;

namespace Porter;

public partial class MainWindow : Window
{
    const string AllCategories = "All categories";
    const string AutoHold = "@hold";
    readonly Library library;
    readonly Dictionary<string, ComboBox> slots;
    readonly CamRequest modelRequest = new();
    readonly CamRequest characterRequest = new();
    readonly Dictionary<string, Model3DGroup> models = new(StringComparer.OrdinalIgnoreCase);
    readonly Queue<string> modelOrder = new();
    bool binding = true, characterVisible, mapsVisible, hasCharacter, sendingAsset, sendingCharacter, closed;
    Prepared? currentAsset, currentCharacter;
    string gender = "m";
    string? editingRig;  // set while editing a character that came from Blender
    string browseStatus = "Select a model to preview it.";
    string characterStatus = "Pick an outfit, then add any accessories you want.";

    internal MainWindow(Library library, string[] args)
    {
        this.library = library;
        InitializeComponent();
        DarkTitleBar.Apply(this);
        Loaded += (_, _) => _ = library.WarmUpAsync();
        slots = new()
        {
            ["body"] = Body, ["head"] = Head, ["hair"] = Hair, ["beard"] = Beard,
            ["mask"] = Mask, ["bag"] = Bag, ["keychain"] = Keychain
        };
        Category.ItemsSource = library.Assets.Select(item => item.Category).Distinct().Order().Prepend(AllCategories);
        Category.SelectedIndex = 0;
        Rig.ItemsSource = new[] { new Choice("m", "Man"), new Choice("f", "Woman") };
        Rig.SelectedIndex = 0;
        FillParts(false);
        FillHeld();
        FillClips();
        binding = false;
        FilterAssets();
        SwitchPage(false);
        Loaded += (_, _) => Search.Focus();
        Closed += (_, _) => { closed = true; modelRequest.Cancel(); characterRequest.Cancel(); areaRequest.Cancel(); library.Close(); };
        PreviewKeyDown += (_, e) =>
        {
            if (e.Key == Key.F && Keyboard.Modifiers == ModifierKeys.Control && !characterVisible && !mapsVisible)
            {
                Search.Focus();
                Search.SelectAll();
                e.Handled = true;
            }
        };
        library.EditRequested += (job, rig) => Dispatcher.BeginInvoke(() => EditFromBlender(job, rig));
        library.ListenForBlender();
        ConfigureQa(args);
    }

    void EditFromBlender(CharacterJob job, string rig)
    {
        if (closed)
            return;
        binding = true;
        gender = job.Gender == "f" ? "f" : "m";
        Rig.SelectedItem = Rig.Items.OfType<Choice>().FirstOrDefault(c => c.Value == gender);
        FillParts(false);
        string SlotOf(Part p) => p.Slot == "naked" ? "body" : p.Slot;
        var chosen = job.Parts.Select(id => library.Parts.FirstOrDefault(p => p.Id == id)).OfType<Part>().ToArray();
        void Pick(Func<string, bool> which)
        {
            foreach (var part in chosen.Where(p => which(SlotOf(p)) && slots.ContainsKey(SlotOf(p))))
            {
                var box = slots[SlotOf(part)];
                box.SelectedItem = box.Items.OfType<Choice>().FirstOrDefault(c => c.Value == part.Id) ?? box.SelectedItem;
            }
        }
        Pick(slot => slot is "head" or "bag");  // these decide which beards and keychains are listed
        FillParts(true);
        Pick(slot => slot is not ("head" or "bag"));
        HeldSearch.Clear();
        ClipSearch.Clear();
        FillHeld(false);
        Held.SelectedItem = Held.Items.OfType<Choice>().FirstOrDefault(c => c.Value == job.Gun) ?? Held.Items[0];
        FillClips(job.Anim, false);
        FullClip.IsChecked = job.Whole;
        binding = false;
        editingRig = rig;
        CharacterSend.Content = "Update in Blender";
        SwitchPage(1);
        Activate();
        _ = UpdateCharacterAsync(resetCamera: true);
        CharacterStatus($"Editing {rig} from Blender. Change parts, then Update in Blender. Reset starts a new character.");
    }

    partial void ConfigureQa(string[] args);

    sealed class CamRequest
    {
        CancellationTokenSource? active;
        public CancellationToken Replace()
        {
            Cancel();
            active = new CancellationTokenSource();
            return active.Token;
        }
        public void Cancel()
        {
            active?.Cancel();
            active?.Dispose();
            active = null;
        }
    }

    void ShowBrowse(object sender, RoutedEventArgs e) => SwitchPage(0);
    void ShowBuilder(object sender, RoutedEventArgs e) => SwitchPage(1);
    void ShowMaps(object sender, RoutedEventArgs e) => SwitchPage(2);

    void SwitchPage(bool builder) => SwitchPage(builder ? 1 : 0);

    void SwitchPage(int page)
    {
        characterVisible = page == 1;
        mapsVisible = page == 2;
        BrowsePage.Visibility = page == 0 ? Visibility.Visible : Visibility.Collapsed;
        BuilderPage.Visibility = page == 1 ? Visibility.Visible : Visibility.Collapsed;
        MapsPage.Visibility = page == 2 ? Visibility.Visible : Visibility.Collapsed;
        BrowseTab.Style = (Style)FindResource(page == 0 ? "Primary" : "Tab");
        BuilderTab.Style = (Style)FindResource(page == 1 ? "Primary" : "Tab");
        MapsTab.Style = (Style)FindResource(page == 2 ? "Primary" : "Tab");
        ShowStatus();
        if (page == 1 && !hasCharacter && currentCharacter == null)
            _ = UpdateCharacterAsync();
        if (page == 2)
            _ = OpenMapsAsync();
    }

    void ShowStatus() => Status.Text = mapsVisible ? mapStatus : characterVisible ? characterStatus : browseStatus;
    void BrowseStatus(string text) { browseStatus = text; ShowStatus(); }
    void CharacterStatus(string text) { characterStatus = text; ShowStatus(); }

    void FilterChanged(object sender, RoutedEventArgs e)
    {
        if (!binding)
            FilterAssets();
    }

    void FilterAssets()
    {
        string category = Category.SelectedItem as string ?? AllCategories;
        var old = AssetList.SelectedItem as Asset;
        var matches = library.Assets.Where(it => (category == AllCategories || it.Category == category) &&
            Library.Matches(it.SearchText, Search.Text)).OrderBy(it => it.Category, StringComparer.CurrentCultureIgnoreCase).ToArray();
        binding = true;
        AssetList.Tag = category != AllCategories || !string.IsNullOrWhiteSpace(Search.Text);
        var grouped = CollectionViewSource.GetDefaultView(matches);
        grouped.GroupDescriptions.Add(new PropertyGroupDescription(nameof(Asset.Category)));
        AssetList.ItemsSource = grouped;
        AssetList.SelectedItem = old != null && matches.Contains(old) ? old : null;
        binding = false;
        EmptyLibrary.Visibility = matches.Length == 0 ? Visibility.Visible : Visibility.Collapsed;
        Count.Text = $"{matches.Length:N0} {(matches.Length == 1 ? "model" : "models")}";
        if (old != null && AssetList.SelectedItem == null)
            _ = UpdateAssetAsync();
        else if (old != null)
            AssetList.ScrollIntoView(old);
    }

    void AssetChanged(object sender, SelectionChangedEventArgs e)
    {
        if (!binding)
            _ = UpdateAssetAsync();
    }

    async Task<Model3DGroup> LoadModelAsync(string path)
    {
        if (models.TryGetValue(path, out var model))
            return model;
        model = await Task.Run(() => OrbitView.Read(path));
        if (models.TryAdd(path, model))
        {
            modelOrder.Enqueue(path);
            while (modelOrder.Count > 10)
                models.Remove(modelOrder.Dequeue());
        }
        return model;
    }

    async Task UpdateAssetAsync()
    {
        var cancel = modelRequest.Replace();
        var asset = AssetList.SelectedItem as Asset;
        currentAsset = null;
        AssetFrame.IsEnabled = AssetSend.IsEnabled = AssetFolder.IsEnabled = false;
        AssetRetry.Visibility = Visibility.Collapsed;
        AssetView.Show(null, false);
        AssetOverlay.Visibility = Visibility.Visible;
        AssetTitle.Text = asset?.Name ?? "Model preview";
        AssetDetail.Text = asset == null ? "Select a model to inspect it in 3D." : $"{asset.Category} / {asset.Folder}";
        AssetTitle.ToolTip = asset?.Path;
        if (asset == null)
        {
            AssetOverlay.Text = "Select a model from the library";
            BrowseStatus("Select a model to preview it.");
            return;
        }
        AssetOverlay.Text = "Loading 3D preview…";
        BrowseStatus($"Loading {asset.Name}. The first preview may take a moment.");
        try
        {
            await Task.Delay(140, cancel);
            var clock = System.Diagnostics.Stopwatch.StartNew();
            var result = await library.PrepareAsync("asset", asset.Id, cancel);
            var tPrepare = clock.ElapsedMilliseconds;
            cancel.ThrowIfCancellationRequested();
            if (result.Meshes == 0 || result.Preview == null)
            {
                AssetOverlay.Text = "This asset contains no visible mesh.";
                BrowseStatus($"No visible mesh in {asset.Name}.");
                return;
            }
            var geometry = await LoadModelAsync(result.Preview);
            var tLoad = clock.ElapsedMilliseconds;
            cancel.ThrowIfCancellationRequested();
            currentAsset = result;
            AssetView.Show(geometry, false);
            await Dispatcher.InvokeAsync(() => { }, System.Windows.Threading.DispatcherPriority.Background);
            Timing($"model {asset.Name}: prepare {tPrepare} ms, read {tLoad - tPrepare} ms, draw {clock.ElapsedMilliseconds - tLoad} ms");
            AssetOverlay.Visibility = Visibility.Collapsed;
            AssetFrame.IsEnabled = AssetFolder.IsEnabled = true;
            AssetSend.IsEnabled = !sendingAsset;
            BrowseStatus($"{asset.Name} is ready to send.");
        }
        catch (OperationCanceledException) when (cancel.IsCancellationRequested || closed) { }
        catch (Exception problem)
        {
            if (cancel.IsCancellationRequested || closed)
                return;
            AssetOverlay.Text = $"Couldn’t load the preview.\n{ErrorMessage(problem)}";
            AssetRetry.Visibility = Visibility.Visible;
            BrowseStatus("Preview failed. Retry after checking the library files.");
        }
    }

    static string? Value(ComboBox box) => (box.SelectedItem as Choice)?.Value;

    static void Choices(ComboBox box, IEnumerable<Choice> options, string? value)
    {
        var items = options.ToArray();
        box.ItemsSource = items;
        box.SelectedItem = items.FirstOrDefault(o => o.Value == value) ?? items[0];
    }

    static string PartLabel(Part part)
    {
        if (part.Slot == "naked")
            return "Base body (no outfit)";
        var name = Regex.Replace(part.Name, "^[fm]_", "");
        if (part.Slot is "beard" or "hair")
            name = Regex.Replace(name, "^(hair|beard)_|_head_\\d+$", "");
        name = Regex.Replace(Library.Friendly(name), @"\bType\s*0*(\d+)(?=[A-Za-z])", "Type $1 ",
            RegexOptions.IgnoreCase);
        name = Regex.Replace(name, @"\bType\s*0*(\d+)\b", "Type $1", RegexOptions.IgnoreCase);
        if (name.Length > 0)
            name = char.ToUpperInvariant(name[0]) + name[1..];
        return name;
    }

    void FillParts(bool keep)
    {
        var old = slots.ToDictionary(item => item.Key, item => keep ? Value(item.Value) : null);
        string? headName = library.Parts.FirstOrDefault(p => p.Id == old["head"] &&
            (p.Gender == gender || p.Gender == "any"))?.Name;
        string face = Regex.Match(headName ?? "", @"\d+$").Value;
        if (string.IsNullOrEmpty(face))
            face = "1";
        foreach (var (slot, box) in slots)
        {
            var parts = library.Parts.Where(p => (p.Slot == slot || (slot == "body" && p.Slot == "naked")) &&
                (p.Gender == gender || p.Gender == "any") && p.Name != "no_keychain");
            if (slot == "beard")
                parts = parts.Where(p => p.Name.EndsWith("_head_" + face, StringComparison.Ordinal));
            if (slot == "keychain" && Value(Bag) == null)
                parts = [];
            var blank = slot switch
            {
                "body" => "Default outfit",
                "head" => "Default head",
                "keychain" when Value(Bag) == null => "None",
                "beard" when gender == "f" => "Unavailable for this rig",
                _ => "None"
            };
            var options = parts.Select(p => new Choice(p.Id, PartLabel(p), library.WearableIcon(p.Id)))
                .OrderBy(o => Regex.Replace(o.Label, @"\d+", number => number.Value.PadLeft(5, '0')),
                    StringComparer.OrdinalIgnoreCase);
            var defaultName = slot switch
            {
                "head" => gender == "m" ? "head_1" : "f_head_1",
                "body" => gender == "m" ? "body_2_type_1_paint_1" : "f_body_2_type_1_paint_1",
                _ => null
            };
            var defaultPart = defaultName == null ? null : library.Parts.FirstOrDefault(p => p.Name == defaultName);
            Choices(box, options.Prepend(new Choice(null, blank, library.WearableIcon(defaultPart?.Id))), old[slot]);
            box.IsEnabled = box.Items.Count > 1;
        }
        KeychainHint.Visibility = Value(Bag) == null ? Visibility.Visible : Visibility.Collapsed;
    }

    void FillHeld(bool keep = true)
    {
        string? value = keep ? Value(Held) : null;
        var options = library.HeldItems.Where(item => item.Path == value || Library.Matches(item.SearchText, HeldSearch.Text))
            .Select(item => new Choice(item.Path, Library.Friendly(item.Name)));
        Choices(Held, options.Prepend(new Choice(null, "Empty hands")), value);
    }

    void FillClips(string? selected = null, bool keep = true)
    {
        var value = selected ?? (keep ? Value(AnimationChoice) : null);
        string opposite = gender == "m" ? "Woman" : "Man";
        var options = library.Clips.Where(name =>
                !name.StartsWith(opposite + "_", StringComparison.Ordinal) &&
                !name.StartsWith("Anim_" + opposite + "_", StringComparison.Ordinal))
            .Select(name => new Choice(name, Library.Friendly(name)))
            .Where(item => item.Value == value || Library.Matches(item.Label + " " + item.Value, ClipSearch.Text));
        if (Value(Held) != null)
            options = options.Prepend(new Choice(AutoHold, "Match held item"));
        Choices(AnimationChoice, options.Prepend(new Choice(null, "No pose (rest position)")), value);
        UpdateClipOptions();
    }

    void UpdateClipOptions()
    {
        FullClip.IsEnabled = Value(AnimationChoice) is string clip && clip != AutoHold;
        if (!FullClip.IsEnabled)
            FullClip.IsChecked = false;
    }

    void HeldFilterChanged(object sender, TextChangedEventArgs e)
    {
        if (binding)
            return;
        binding = true;
        FillHeld();
        binding = false;
    }

    void ClipFilterChanged(object sender, TextChangedEventArgs e)
    {
        if (binding)
            return;
        binding = true;
        FillClips();
        binding = false;
    }

    void RigChanged(object sender, SelectionChangedEventArgs e)
    {
        if (binding || Value(Rig) is not string rig)
            return;
        binding = true;
        gender = rig;
        string prefix = gender == "m" ? "Man_" : "Woman_";
        string? clip = Value(AnimationChoice);
        string? equivalent = clip == null ? null : Regex.Replace(clip, "^(Man|Woman)_", prefix);
        FillParts(true);
        FillClips(equivalent, false);
        binding = false;
        _ = UpdateCharacterAsync();
    }

    void PartChanged(object sender, SelectionChangedEventArgs e)
    {
        if (binding)
            return;
        if (sender == Head || sender == Bag)
        {
            binding = true;
            FillParts(true);
            binding = false;
        }
        UpdateClipOptions();
        _ = UpdateCharacterAsync();
    }

    void HeldChanged(object sender, SelectionChangedEventArgs e)
    {
        if (binding)
            return;
        binding = true;
        FillClips(Value(Held) != null && Value(AnimationChoice) == null ? AutoHold : null);
        binding = false;
        _ = UpdateCharacterAsync();
    }

    void ResetCharacter(object sender, RoutedEventArgs e)
    {
        binding = true;
        editingRig = null;
        CharacterSend.Content = "Send to Blender";
        gender = "m";
        Rig.SelectedIndex = 0;
        HeldSearch.Clear();
        ClipSearch.Clear();
        FullClip.IsChecked = false;
        FillParts(false);
        FillHeld(false);
        FillClips(keep: false);
        binding = false;
        _ = UpdateCharacterAsync(resetCamera: true);
    }

    void RandomizeCharacter(object sender, RoutedEventArgs e)
    {
        binding = true;
        foreach (var box in new[] { Body, Head, Hair, Beard, Bag })
        {
            if (box.Items.Count > 1)
                box.SelectedIndex = Random.Shared.Next(1, box.Items.Count);
            if (box == Head || box == Bag)
                FillParts(true);
        }
        binding = false;
        _ = UpdateCharacterAsync();
    }

    CharacterJob Job(bool whole) => new(gender, slots.Values.Select(Value).OfType<string>().ToArray(),
        Value(Held), Value(AnimationChoice), whole && Value(AnimationChoice) != null);

    async Task UpdateCharacterAsync(bool resetCamera = false)
    {
        var cancel = characterRequest.Replace();
        var job = Job(false);
        currentCharacter = null;
        CharacterSend.IsEnabled = CharacterFolder.IsEnabled = false;
        CharacterRetry.Visibility = Visibility.Collapsed;
        CharacterBanner.Visibility = Visibility.Visible;
        CharacterOverlay.Text = hasCharacter ? "Updating preview…" : "Building character…";
        CharacterDetail.Text = job.Anim != null ? "Preview shows the opening pose of the selected clip." :
            "Changes appear here automatically.";
        CharacterStatus("Building character preview. You can keep choosing parts.");
        try
        {
            await Task.Delay(150, cancel);
            var clock = System.Diagnostics.Stopwatch.StartNew();
            var result = await library.PrepareAsync("character", job, cancel);
            var tPrepare = clock.ElapsedMilliseconds;
            cancel.ThrowIfCancellationRequested();
            if (result.Meshes == 0 || result.Preview == null)
                throw new IOException("This combination has no visible mesh.");
            var geometry = await LoadModelAsync(result.Preview);
            var tLoad = clock.ElapsedMilliseconds;
            cancel.ThrowIfCancellationRequested();
            currentCharacter = result;
            CharacterView.Show(geometry, true, hasCharacter && !resetCamera);
            await Dispatcher.InvokeAsync(() => { }, System.Windows.Threading.DispatcherPriority.Background);
            Timing($"character: prepare {tPrepare} ms, read {tLoad - tPrepare} ms, draw {clock.ElapsedMilliseconds - tLoad} ms");
            hasCharacter = true;
            CharacterBanner.Visibility = Visibility.Collapsed;
            CharacterFrame.IsEnabled = CharacterFront.IsEnabled = true;
            CharacterSend.IsEnabled = CharacterFolder.IsEnabled = !sendingCharacter;
            CharacterStatus(editingRig != null ? $"Editing {editingRig}: press Update in Blender to swap its outfit." : "Ready to send the rigged character to Blender.");
        }
        catch (OperationCanceledException) when (cancel.IsCancellationRequested || closed) { }
        catch (Exception problem)
        {
            if (cancel.IsCancellationRequested || closed)
                return;
            CharacterOverlay.Text = $"Preview failed: {ErrorMessage(problem)}";
            CharacterRetry.Visibility = Visibility.Visible;
            CharacterStatus("Check the selected parts or retry the preview.");
        }
    }

    void Timing(string line)
    {
        try { File.AppendAllText(Path.Combine(library.CacheFolder, "timing.log"), $"{DateTime.Now:HH:mm:ss} {line}\n"); }
        catch (IOException) { }
    }

    static string ErrorMessage(Exception error) => error is OperationCanceledException
        ? "The exporter timed out. Try again."
        : error.Message;

    async void SendAsset(object sender, RoutedEventArgs e)
    {
        if (sendingAsset || currentAsset?.Folder is not string folder || AssetList.SelectedItem is not Asset asset)
            return;
        sendingAsset = true;
        AssetSend.IsEnabled = false;
        BrowseStatus($"Sending {asset.Name} to Blender…");
        try
        {
            await library.SendAsync(folder, asset.Name);
            BrowseStatus($"Sent {asset.Name}. Check the Rob Run panel in Blender for the import result.");
        }
        catch (IOException error) { if (!closed) BrowseStatus(error.Message); }
        finally { sendingAsset = false; AssetSend.IsEnabled = currentAsset != null; }
    }

    async void SendCharacter(object sender, RoutedEventArgs e) => await ExportCharacterAsync(send: true);

    async Task ExportCharacterAsync(bool send)
    {
        if (sendingCharacter || currentCharacter == null)
            return;
        var job = Job(FullClip.IsChecked == true);
        var name = job.Gender == "f" ? "Woman" : "Man";
        sendingCharacter = true;
        CharacterSend.IsEnabled = CharacterFolder.IsEnabled = false;
        CharacterStatus(job.Whole ? "Preparing the full animation…" : "Preparing the full-resolution character export…");
        try
        {
            var folder = (await library.PrepareAsync("character-export", job, CancellationToken.None)).Folder!;
            if (send)
            {
                await library.SendAsync(folder, name, editingRig);
                CharacterStatus(editingRig != null
                    ? $"Updated {editingRig} in Blender. Its pose and animation stay as they were."
                    : "Sent character. Check the Rob Run panel in Blender for the import result.");
            }
            else
            {
                OpenFolder(folder);
                CharacterStatus("Full-resolution export is ready.");
            }
        }
        catch (Exception error) { if (!closed) CharacterStatus(ErrorMessage(error)); }
        finally
        {
            sendingCharacter = false;
            CharacterSend.IsEnabled = CharacterFolder.IsEnabled = currentCharacter != null;
        }
    }

    void ShowSetup(object sender, RoutedEventArgs e)
    {
        var addon = new[] { Path.Combine(AppContext.BaseDirectory, "blender-addon", "robrun_porter_addon.zip"),
                Path.Combine(AppContext.BaseDirectory, "robrun_porter_addon.zip") }
            .FirstOrDefault(File.Exists);
        var answer = MessageBox.Show(this,
            "1. In Blender: Edit > Preferences > Add-ons > the arrow at the top right > Install from Disk.\n" +
            "2. Choose robrun_porter_addon.zip and enable “Rob The Run”.\n" +
            "3. In the 3D View press N and open the Rob Run tab. It should say “Listening for the app.”\n\n" +
            "After sending a model, check Last import in that panel." +
            (addon != null ? "\n\nOpen the folder with the add-on zip now?" : ""),
            "Connect to Blender", addon != null ? MessageBoxButton.YesNo : MessageBoxButton.OK, MessageBoxImage.Information);
        if (answer == MessageBoxResult.Yes && addon != null)
            Process.Start(new ProcessStartInfo("explorer.exe", $"/select,\"{addon}\"") { UseShellExecute = true });
    }

    void FrameAsset(object sender, RoutedEventArgs e) => AssetView.Frame();
    void FrameCharacter(object sender, RoutedEventArgs e) => CharacterView.Frame();
    void FrontCharacter(object sender, RoutedEventArgs e) => CharacterView.Front();
    void RetryAsset(object sender, RoutedEventArgs e) => _ = UpdateAssetAsync();
    void RetryCharacter(object sender, RoutedEventArgs e) => _ = UpdateCharacterAsync();
    void OpenAssetFolder(object sender, RoutedEventArgs e) => OpenFolder(currentAsset?.Folder);
    async void OpenCharacterFolder(object sender, RoutedEventArgs e) => await ExportCharacterAsync(send: false);

    void OpenFolder(string? folder)
    {
        if (folder == null)
            return;
        try { Process.Start(new ProcessStartInfo(folder) { UseShellExecute = true }); }
        catch (System.ComponentModel.Win32Exception error)
        {
            MessageBox.Show(this, error.Message, "Couldn’t open export folder");
        }
    }
}

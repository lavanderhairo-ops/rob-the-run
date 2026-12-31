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
        Loaded += (_, _) => { _ = library.WarmUpAsync(); _ = LoadLooksAsync(); };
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
        FillClipGroups();
        FillClips();
        binding = false;
        FilterAssets();
        SwitchPage(false);
        Loaded += (_, _) => Search.Focus();
        Closed += (_, _) => { closed = true; stripRequest.Cancel(); vehicleRequest.Cancel(); modelRequest.Cancel(); characterRequest.Cancel(); areaRequest.Cancel(); library.Close(); };
        PreviewKeyDown += (_, e) =>
        {
            if (e.Key == Key.F && Keyboard.Modifiers == ModifierKeys.Control && !characterVisible && !mapsVisible && !vehiclesVisible)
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
        SetLook(job.Skin, job.Tattoos, job.Mark, job.Makeup, job.Lips, job.Eyes);
        HeldSearch.Clear();
        ClipSearch.Clear();
        FillHeld(false);
        Held.SelectedItem = Held.Items.OfType<Choice>().FirstOrDefault(c => c.Value == job.Gun) ?? Held.Items[0];
        ClipGroup.SelectedIndex = 0;
        pendingFrame = job.Frame;
        shownClip = "\u0000";  // force the timeline to take the restored frame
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
    void ShowVehicles(object sender, RoutedEventArgs e) => SwitchPage(3);

    void SwitchPage(bool builder) => SwitchPage(builder ? 1 : 0);

    void SwitchPage(int page)
    {
        characterVisible = page == 1;
        mapsVisible = page == 2;
        BrowsePage.Visibility = page == 0 ? Visibility.Visible : Visibility.Collapsed;
        BuilderPage.Visibility = page == 1 ? Visibility.Visible : Visibility.Collapsed;
        MapsPage.Visibility = page == 2 ? Visibility.Visible : Visibility.Collapsed;
        vehiclesVisible = page == 3;
        VehiclesPage.Visibility = page == 3 ? Visibility.Visible : Visibility.Collapsed;
        VehiclesTab.Style = (Style)FindResource(page == 3 ? "Primary" : "Tab");
        BrowseTab.Style = (Style)FindResource(page == 0 ? "Primary" : "Tab");
        BuilderTab.Style = (Style)FindResource(page == 1 ? "Primary" : "Tab");
        MapsTab.Style = (Style)FindResource(page == 2 ? "Primary" : "Tab");
        ShowStatus();
        if (page == 1 && !hasCharacter && currentCharacter == null)
            _ = UpdateCharacterAsync();
        if (page == 2)
            _ = OpenMapsAsync();
        if (page == 3)
            OpenVehicles();
    }

    void ShowStatus() => Status.Text = vehiclesVisible ? vehicleStatus : mapsVisible ? mapStatus : characterVisible ? characterStatus : browseStatus;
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

    static string? Value(System.Windows.Controls.Primitives.Selector box) => (box.SelectedItem as Choice)?.Value;

    static void Choices(System.Windows.Controls.Primitives.Selector box, IEnumerable<Choice> options, string? value)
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
            name = Regex.Replace(name, "^(hair|beard)_|_head_\\d+$|_Type\\d+(NoMask)?$", "");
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
            if (slot == "hair") // the game keeps four cuts per style for different masks; the exporter picks the right one
                parts = parts.GroupBy(p => Regex.Replace(p.Name, @"_Type\d+(NoMask)?$", ""))
                    .Select(style => style.FirstOrDefault(p => p.Name.EndsWith("NoMask", StringComparison.Ordinal)) ?? style.First());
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
            .Select(item => new Choice(item.Path, Library.Friendly(item.Name), library.HeldIcon(item.Path)));
        Choices(Held, options.Prepend(new Choice(null, "Empty hands")), value);
    }

    void FillClips(string? selected = null, bool keep = true)
    {
        var value = selected ?? (keep ? Value(AnimationChoice) : null);
        string opposite = gender == "m" ? "Woman" : "Man";
        var options = library.Clips.Where(name =>
                !name.StartsWith(opposite + "_", StringComparison.Ordinal) &&
                !name.StartsWith("Anim_" + opposite + "_", StringComparison.Ordinal))
            .Where(name => name == value || ((ClipGroup.SelectedItem as string ?? AllAnimations) is var g &&
                (g == AllAnimations || ClipGroupOf(name) == g)))
            .Select(name => new Choice(name, ClipLabel(name), library.ClipIcon(name)))
            .Where(item => item.Value == value || Library.Matches(item.Label + " " + item.Value, ClipSearch.Text))
            .OrderBy(item => item.Label, StringComparer.CurrentCultureIgnoreCase).AsEnumerable();
        if (Value(Held) != null)
            options = options.Prepend(new Choice(AutoHold, "Match held item"));
        Choices(AnimationChoice, options.Prepend(new Choice(null, "No pose (rest position)")), value);
        ClipCount.Text = $"{AnimationChoice.Items.Count - 1:N0} animations" + (Value(Held) != null ? " (first: match held item)" : "");
        if (AnimationChoice.SelectedItem != null)
            AnimationChoice.ScrollIntoView(AnimationChoice.SelectedItem);
        UpdateClipOptions();
    }

    void UpdateClipOptions()
    {
        FullClip.IsEnabled = Value(AnimationChoice) is string clip && clip != AutoHold;
        if (!FullClip.IsEnabled)
            FullClip.IsChecked = false;
        if (Value(AnimationChoice) != shownClip)
        {
            shownClip = Value(AnimationChoice);
            settingFrame = true;
            FrameSlider.Value = pendingFrame ?? 0;
            FrameSlider.Maximum = Math.Max(FrameSlider.Value, 0);
            settingFrame = false;
            pendingFrame = null;
            clipFrames = 0;
            ShowFrame();
        }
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
        ShowLookState();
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
        SetLook(null, null, null, null, null, null);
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
        Value(Held), Value(AnimationChoice), whole && Value(AnimationChoice) != null,
        Value(AnimationChoice) != null && !(whole && Value(AnimationChoice) != null) ? (int)FrameSlider.Value : null,
        Skin: skin, Tattoos: tattoos.Count > 0 ? tattoos.ToArray() : null, Mark: mark, Makeup: MakeupOn ? makeup : null,
        Lips: MakeupOn ? lips : null, Eyes: MakeupOn ? eyes : null);

    // ---- skin color, tattoos, scars and makeup. Kept apart from the lists, which arrive a moment after the window opens.
    string? skin;
    readonly SortedSet<int> tattoos = new();
    int? mark, makeup;
    int lips, eyes;
    bool MakeupOn => gender == "f" && makeup != null;  // the game has makeup for women only

    async Task LoadLooksAsync()
    {
        try
        {
            var looks = await library.LooksAsync();
            if (closed)
                return;
            bool was = binding;
            binding = true;
            var plain = new System.Windows.Media.SolidColorBrush(System.Windows.Media.Color.FromRgb(0xC9, 0xCD, 0xD2));
            Skin.ItemsSource = looks.Skins.Prepend(new SkinChoice(null, "As painted in the game files", plain)).ToArray();
            Tattoos.ItemsSource = looks.Tattoos;
            Marks.ItemsSource = looks.Marks;
            Makeup.ItemsSource = looks.Makeup;
            Lips.ItemsSource = looks.Lips;
            Eyes.ItemsSource = looks.Eyes;
            binding = was;
            SetLook(skin, tattoos.ToArray(), mark, makeup, lips, eyes);
        }
        catch (OperationCanceledException) { }
        catch (Exception problem)
        {
            if (!closed)
                TattooHint.Text = $"Couldn’t read the tattoos. {ErrorMessage(problem)}";
        }
    }

    void SetLook(string? color, int[]? chosen, int? scar, int? style, int? lipColor, int? eyeColor)
    {
        bool was = binding;
        binding = true;
        skin = color;
        var numbers = (chosen ?? []).ToArray();
        tattoos.Clear();
        tattoos.UnionWith(numbers);
        Skin.SelectedItem = Skin.Items.OfType<SkinChoice>().FirstOrDefault(s => s.Key == color);
        Tattoos.SelectedItems.Clear();
        foreach (var item in Tattoos.Items.OfType<Choice>().Where(t => tattoos.Contains(int.Parse(t.Value!))))
            Tattoos.SelectedItems.Add(item);
        (mark, makeup, lips, eyes) = (scar, style, lipColor ?? 0, eyeColor ?? 0);
        Marks.SelectedItem = Marks.Items.OfType<Choice>().FirstOrDefault(c => c.Value == $"{mark}");
        Makeup.SelectedItem = Makeup.Items.OfType<Choice>().FirstOrDefault(c => c.Value == $"{makeup}");
        Lips.SelectedItem = Lips.Items.OfType<SkinChoice>().FirstOrDefault(c => c.Key == $"{lips}");
        Eyes.SelectedItem = Eyes.Items.OfType<SkinChoice>().FirstOrDefault(c => c.Key == $"{eyes}");
        ShowLookState();
        binding = was;
    }

    void ShowLookState()
    {
        MarkClear.IsEnabled = mark != null;
        MarkSection.Header = mark != null ? $"Marks (Scar {mark:00})" : "Marks";
        MakeupSection.Visibility = gender == "f" ? Visibility.Visible : Visibility.Collapsed;
        MakeupClear.IsEnabled = MakeupColors.IsEnabled = makeup != null;
        MakeupSection.Header = makeup != null ? $"Makeup ({makeup})" : "Makeup";
        TattooClear.IsEnabled = tattoos.Count > 0;
        TattooSection.Header = tattoos.Count > 0 ? $"Tattoos ({tattoos.Count})" : "Tattoos";
    }

    void LookChanged(object sender, SelectionChangedEventArgs e)
    {
        if (binding)
            return;
        skin = (Skin.SelectedItem as SkinChoice)?.Key;
        tattoos.Clear();
        tattoos.UnionWith(Tattoos.SelectedItems.OfType<Choice>().Select(t => int.Parse(t.Value!)));
        static int? Number(string? key) => int.TryParse(key, out int n) ? n : null;
        mark = Number((Marks.SelectedItem as Choice)?.Value);
        makeup = Number((Makeup.SelectedItem as Choice)?.Value);
        lips = Number((Lips.SelectedItem as SkinChoice)?.Key) ?? 0;
        eyes = Number((Eyes.SelectedItem as SkinChoice)?.Key) ?? 0;
        ShowLookState();
        _ = UpdateCharacterAsync();
    }

    void ClearTattoos(object sender, RoutedEventArgs e)
    {
        SetLook(skin, null, mark, makeup, lips, eyes);
        _ = UpdateCharacterAsync();
    }

    void ClearMark(object sender, RoutedEventArgs e)
    {
        SetLook(skin, tattoos.ToArray(), null, makeup, lips, eyes);
        _ = UpdateCharacterAsync();
    }

    void ClearMakeup(object sender, RoutedEventArgs e)
    {
        SetLook(skin, tattoos.ToArray(), mark, null, lips, eyes);
        _ = UpdateCharacterAsync();
    }

    void AllTattoos(object sender, RoutedEventArgs e)
    {
        SetLook(skin, Tattoos.Items.OfType<Choice>().Select(t => int.Parse(t.Value!)).ToArray(), mark, makeup, lips, eyes);
        _ = UpdateCharacterAsync();
    }

    // ---- animation groups + timeline ----
    const string AllAnimations = "All animations";
    string? shownClip;
    int? pendingFrame;
    int clipFrames;
    bool settingFrame;
    static readonly (string Group, string[] Words)[] ClipGroups =
    {
        ("Guns and throwing", new[] { "Rifle", "Pistol", "Grenade", "Trowing", "Harris500", "M14", "MP7", "P90", "Vector", "SPAS",
            "ApScalar", "Cb45", "Drm14", "Jp7", "Kl545", "Mc10", "Rc556", "StarH", "Tag12K", "Dp9", "Lmg" }),
        ("Walking, idle and swimming", new[] { "City", "Jog", "Crouch", "Swim", "Water", "Falling", "Fall", "Roadwalk", "Idle" }),
        ("Carrying loot and bags", new[] { "Cargo", "Bag" }),
        ("Cars and helicopters", new[] { "Car", "Buletti", "Helicopter", "RoyalE", "RoyalJ", "Longhorn", "Fukurou" }),
        ("Fights, arrests and knockdowns", new[] { "Jab", "Cross", "Knock", "Hands", "Arrest", "Death", "Reanimation", "blinding", "Out", "In" }),
        ("Items, emotes and actions", new[] { "Emotion", "Tattoo", "Item", "MedKit", "Pills", "Use Syringe", "Digging", "Lifting",
            "Removing", "Equip", "Breaking", "Customize", "Character", "Custom", "Hand" }),
    };
    static string ClipWord(string clip) => Regex.Replace(clip, "^(Anim_)?(Man|Woman)_", "").Split('_')[0];
    static string ClipGroupOf(string clip)
    {
        if (clip == AutoHold) return AllAnimations;
        var word = ClipWord(clip);
        foreach (var (group, words) in ClipGroups)
            if (words.Contains(word, StringComparer.OrdinalIgnoreCase)) return group;
        return "Other";
    }
    static string ClipLabel(string clip) => Library.Friendly(Regex.Replace(clip, "^(Anim_)?(Man|Woman)_", ""));

    void FillClipGroups()
    {
        ClipGroup.ItemsSource = ClipGroups.Select(g => g.Group).Append("Other").Prepend(AllAnimations).ToArray();
        ClipGroup.SelectedIndex = 0;
    }

    void ClipGroupChanged(object sender, SelectionChangedEventArgs e)
    {
        if (binding)
            return;
        binding = true;
        FillClips();
        binding = false;
    }

    void ShowFrame()
    {
        bool on = Value(AnimationChoice) is not null;
        Timeline.IsEnabled = on && clipFrames > 1;
        FrameText.Text = !on ? "Pick an animation to use the timeline." :
            clipFrames == 0 ? $"Frame {(int)FrameSlider.Value} · loading length…" :
            clipFrames == 1 ? "This animation is a single pose." :
            $"Frame {(int)FrameSlider.Value} of {clipFrames - 1}  ·  {FrameSlider.Value / 30.0:0.00} s" +
            (FullClip.IsChecked == true ? "  ·  Blender gets the whole clip" : "  ·  Blender gets this frame");
    }

    readonly CamRequest frameDelay = new();
    readonly CamRequest stripRequest = new();
    (int Frame, Model3DGroup Model)[]? strip;
    string? stripKey;

    async void FrameChanged(object sender, RoutedPropertyChangedEventArgs<double> e)
    {
        ShowFrame();
        if (binding || settingFrame)
            return;
        bool live = strip != null && stripKey == StripKey();
        if (live)  // instant: nearest pre-built frame, then the exact frame once the slider rests
        {
            int want = (int)FrameSlider.Value;
            var near = strip!.MinBy(x => Math.Abs(x.Frame - want));
            CharacterView.Show(near.Model, true, true);
        }
        var token = frameDelay.Replace();
        try { await Task.Delay(live ? 350 : 90, token); } catch (OperationCanceledException) { return; }
        _ = UpdateCharacterAsync();
    }

    string StripKey() => System.Text.Json.JsonSerializer.Serialize(Job(false) with { Frame = null });

    async Task LoadStripAsync()
    {
        var key = StripKey();
        if (key == stripKey || Value(AnimationChoice) == null)
            return;
        stripKey = key;
        strip = null;
        var cancel = stripRequest.Replace();
        try
        {
            // wait until the user stops changing things; the strip shares the character backend
            await Task.Delay(2500, cancel);
            if (key != StripKey()) { stripKey = null; return; }
            var job = Job(false) with { Frame = null, Whole = true, Strip = 16 };
            var result = await library.PrepareAsync("character", job, cancel);
            if (result.Strip == null || result.Indices == null || cancel.IsCancellationRequested) return;
            var paths = result.Strip; var idx = result.Indices;
            var models = await Task.Run(() => paths.Select(OrbitView.Read).ToArray(), cancel);
            if (cancel.IsCancellationRequested || key != StripKey()) return;
            strip = idx.Zip(models).ToArray();
            FrameText.Text += "  ·  live scrubbing on";
        }
        catch (Exception) when (!closed) { if (stripKey == key) stripKey = null; }
    }

    void FullClipClicked(object sender, RoutedEventArgs e) => ShowFrame();

    void FrameStep(object sender, RoutedEventArgs e)
    {
        int step = int.Parse((string)((Button)sender).Tag);
        FrameSlider.Value = Math.Clamp(FrameSlider.Value + step, 0, FrameSlider.Maximum);
    }

    async Task UpdateCharacterAsync(bool resetCamera = false)
    {
        if (stripKey != null && stripKey != StripKey()) { stripRequest.Cancel(); stripKey = null; strip = null; }
        var cancel = characterRequest.Replace();
        var job = Job(false);
        currentCharacter = null;
        CharacterSend.IsEnabled = CharacterFolder.IsEnabled = false;
        CharacterRetry.Visibility = Visibility.Collapsed;
        CharacterBanner.Visibility = Visibility.Visible;
        CharacterOverlay.Text = hasCharacter ? "Updating preview…" : "Building character…";
        CharacterDetail.Text = job.Anim != null ? "Drag the timeline under the animation list to pick a frame." :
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
            if (job.Anim != null && result.Frames > 0)
            {
                clipFrames = result.Frames;
                settingFrame = true;
                FrameSlider.Maximum = Math.Max(0, clipFrames - 1);
                settingFrame = false;
            }
            ShowFrame();
            CharacterView.Show(geometry, true, hasCharacter && !resetCamera);
            if (job.Anim != null && clipFrames > 1)
                _ = Dispatcher.InvokeAsync(() => _ = LoadStripAsync(), System.Windows.Threading.DispatcherPriority.Background);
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

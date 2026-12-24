using System.IO;
using System.Text;
using System.Windows;
using System.Windows.Controls;
using System.Windows.Input;
using System.Windows.Media;
using System.Windows.Media.Imaging;
using System.Windows.Media.Media3D;

namespace Porter;

public sealed class OrbitView : Grid
{
    readonly Viewport3D viewport = new() { ClipToBounds = true, IsHitTestVisible = false };
    readonly OrthographicCamera camera = new();
    readonly ModelVisual3D model = new();
    readonly ModelVisual3D floor = new();
    Point3D target;
    Point3D center;
    double size = 1, width = 3, yaw = 0.43, pitch = 0.22;
    Point previous;
    MouseButton? drag;
    bool character;

    public OrbitView()
    {
        Background = new LinearGradientBrush(Color.FromRgb(52, 55, 60), Color.FromRgb(28, 30, 33), 90);
        Focusable = true;
        Children.Add(viewport);
        viewport.Camera = camera;
        viewport.Children.Add(new ModelVisual3D { Content = new Model3DGroup
        {
            Children =
            {
                new AmbientLight(Color.FromRgb(153, 153, 153)),
                new DirectionalLight(Color.FromRgb(197, 194, 187), new Vector3D(-0.4, -0.75, -0.55)),
                new DirectionalLight(Color.FromRgb(99, 125, 141), new Vector3D(0.7, -0.25, 0.6))
            }
        }});
        viewport.Children.Add(floor);
        viewport.Children.Add(model);
        SizeChanged += (_, _) => Aim();
        LostMouseCapture += (_, _) => { drag = null; Cursor = Cursors.Arrow; };
        KeyDown += (_, e) =>
        {
            if (e.Key == Key.F) { Frame(); e.Handled = true; }
        };
        Frame();
    }

    public void Show(Model3DGroup? content, bool isCharacter, bool keepCamera = false)
    {
        var oldTarget = target;
        var oldCenter = center;
        var oldSize = size;
        model.Content = content;
        character = isCharacter;
        if (content == null || content.Bounds.IsEmpty)
        {
            floor.Content = null;
            return;
        }
        var bounds = content.Bounds;
        center = new Point3D(bounds.X + bounds.SizeX / 2, bounds.Y + bounds.SizeY / 2, bounds.Z + bounds.SizeZ / 2);
        size = Math.Max(0.001, Math.Max(bounds.SizeY, Math.Max(bounds.SizeX, bounds.SizeZ)));
        floor.Content = GroundGrid(center, bounds.Y - size * 0.012, size);
        if (keepCamera)
        {
            width *= size / oldSize;
            target = center + (oldTarget - oldCenter) * (size / oldSize);
            Aim();
        }
        else
            Frame();
    }

    /// <summary>Offscreen picture of a model from the default three-quarter view (vehicle cards).</summary>
    public static System.Windows.Media.Imaging.BitmapSource Snapshot(Model3DGroup content, int width, int height)
    {
        var b = content.Bounds;
        var c = new Point3D(b.X + b.SizeX / 2, b.Y + b.SizeY / 2, b.Z + b.SizeZ / 2);
        double s = Math.Max(0.001, Math.Max(b.SizeY, Math.Max(b.SizeX, b.SizeZ)));
        double yaw = 0.62, pitch = 0.27;
        var n = new Vector3D(Math.Sin(yaw) * Math.Cos(pitch), Math.Sin(pitch), Math.Cos(yaw) * Math.Cos(pitch));
        var cam = new OrthographicCamera(c + n * (s * 5), -n, new Vector3D(0, 1, 0), s * 1.12)
            { NearPlaneDistance = s * 0.005, FarPlaneDistance = s * 32 };
        var vp = new Viewport3D { Camera = cam, Width = width, Height = height };
        vp.Children.Add(new ModelVisual3D { Content = new Model3DGroup { Children = {
            new AmbientLight(Color.FromRgb(153, 153, 153)),
            new DirectionalLight(Color.FromRgb(197, 194, 187), new Vector3D(-0.4, -0.75, -0.55)),
            new DirectionalLight(Color.FromRgb(99, 125, 141), new Vector3D(0.7, -0.25, 0.6)) } } });
        vp.Children.Add(new ModelVisual3D { Content = content });
        vp.Measure(new Size(width, height));
        vp.Arrange(new Rect(0, 0, width, height));
        vp.UpdateLayout();
        var bmp = new System.Windows.Media.Imaging.RenderTargetBitmap(width, height, 96, 96, PixelFormats.Pbgra32);
        bmp.Render(vp);
        bmp.Freeze();
        return bmp;
    }

    public void Frame()
    {
        yaw = character ? 0.19 : 0.52;
        pitch = character ? 0.09 : 0.31;
        target = center;
        width = size * (character ? 1.37 : 1.65);
        Aim();
    }

    public void Front()
    {
        yaw = pitch = 0;
        target = center;
        width = size * 1.42;
        Aim();
    }

    void Aim()
    {
        var normal = new Vector3D(Math.Sin(yaw) * Math.Cos(pitch), Math.Sin(pitch), Math.Cos(yaw) * Math.Cos(pitch));
        camera.NearPlaneDistance = size * 0.005;
        camera.FarPlaneDistance = size * 32;
        camera.Position = target + normal * (size * 5);
        camera.LookDirection = -normal;
        camera.UpDirection = new Vector3D(0, 1, 0);
        camera.Width = width * Math.Max(1, ActualWidth / Math.Max(1, ActualHeight));
    }

    protected override void OnMouseDown(MouseButtonEventArgs e)
    {
        if (model.Content == null || drag.HasValue)
            return;
        Focus();
        previous = e.GetPosition(this);
        drag = e.ChangedButton;
        Cursor = Cursors.SizeAll;
        CaptureMouse();
        e.Handled = true;
    }

    protected override void OnMouseUp(MouseButtonEventArgs e)
    {
        if (drag == e.ChangedButton)
        {
            ReleaseMouseCapture();
            e.Handled = true;
        }
    }

    protected override void OnMouseMove(MouseEventArgs e)
    {
        if (!drag.HasValue)
            return;
        var next = e.GetPosition(this);
        var delta = next - previous;
        previous = next;
        MoveCamera(delta, drag != MouseButton.Left || Keyboard.Modifiers.HasFlag(ModifierKeys.Shift));
    }

    internal void MoveCamera(Vector delta, bool pan)
    {
        if (pan)
        {
            var right = Vector3D.CrossProduct(camera.LookDirection, camera.UpDirection);
            right.Normalize();
            var up = Vector3D.CrossProduct(right, camera.LookDirection);
            target += (-delta.X * right + delta.Y * up) * (camera.Width / Math.Max(1, ActualWidth));
        }
        else
        {
            yaw -= delta.X * 0.009;
            pitch = Math.Clamp(pitch + delta.Y * 0.009, -1.53, 1.53);
        }
        Aim();
    }

    protected override void OnMouseWheel(MouseWheelEventArgs e)
    {
        if (model.Content == null)
            return;
        Zoom(e.Delta);
        e.Handled = true;
    }

    internal void Zoom(int delta)
    {
        width = Math.Clamp(width * Math.Pow(0.84, delta / 120.0), size * 0.045, size * 15);
        Aim();
    }

    internal (Point3D Position, double Width) CameraState => (camera.Position, camera.Width);

    static Model3D GroundGrid(Point3D center, double height, double span)
    {
        var vertices = new Point3DCollection();
        var indices = new Int32Collection();
        var half = span * 0.85;
        var stroke = span * 0.0030;
        void Line(Point3D a, Point3D b, Vector3D offset)
        {
            int i = vertices.Count;
            vertices.Add(a - offset); vertices.Add(a + offset);
            vertices.Add(b + offset); vertices.Add(b - offset);
            foreach (int index in new[] { i, i+1, i+2, i, i+2, i+3 })
                indices.Add(index);
        }
        for (int i = -8; i <= 8; i++)
        {
            double x = center.X + half * i / 8;
            double z = center.Z + half * i / 8;
            Line(new Point3D(x, height, center.Z - half), new Point3D(x, height, center.Z + half),
                new Vector3D(stroke, 0, 0));
            Line(new Point3D(center.X - half, height, z), new Point3D(center.X + half, height, z),
                new Vector3D(0, 0, stroke));
        }
        var material = new EmissiveMaterial(new SolidColorBrush(Color.FromRgb(43, 61, 75)));
        var geometry = new MeshGeometry3D { Positions = vertices, TriangleIndices = indices };
        var result = new GeometryModel3D(geometry, material) { BackMaterial = material };
        result.Freeze();
        return result;
    }

    internal static Model3DGroup Read(string path)
    {
        using var reader = new BinaryReader(File.OpenRead(path), Encoding.UTF8);
        var format = reader.ReadUInt32();
        if (format != 0x31505252 && format != 0x32505252)
            throw new InvalidDataException("This preview uses an unsupported format.");
        var model = new Model3DGroup();
        var translucent = new List<GeometryModel3D>();
        var materials = new Dictionary<(string Texture, Color Color, float Opacity), Material>();
        var meshes = reader.ReadInt32();
        for (int mesh = 0; mesh < meshes; mesh++)
        {
            var vertices = reader.ReadInt32();
            var groups = reader.ReadInt32();
            var points = new Point3DCollection(vertices);
            var normals = new Vector3DCollection(vertices);
            var uv = new PointCollection(vertices);
            bool missingNormals = false;
            for (int v = 0; v < vertices; v++)
            {
                points.Add(new Point3D(reader.ReadSingle(), reader.ReadSingle(), reader.ReadSingle()));
                var normal = new Vector3D(reader.ReadSingle(), reader.ReadSingle(), reader.ReadSingle());
                missingNormals |= normal.LengthSquared < 0.1;
                normals.Add(normal);
                uv.Add(new Point(reader.ReadSingle(), reader.ReadSingle()));
            }
            points.Freeze();
            normals.Freeze();
            uv.Freeze();
            for (int i = 0; i < groups; i++)
            {
                int count = reader.ReadInt32();
                int pathLength = reader.ReadInt32();
                byte Channel() => (byte)Math.Clamp(Math.Round(reader.ReadSingle() * 255), 0, 255);
                var color = Color.FromRgb(Channel(), Channel(), Channel());
                float opacity = format == 0x32505252 ? reader.ReadSingle() : 1;
                string texture = Encoding.UTF8.GetString(reader.ReadBytes(pathLength));
                var geometry = new MeshGeometry3D { Positions = points, TextureCoordinates = uv };
                if (!missingNormals)
                    geometry.Normals = normals;
                var indices = new Int32Collection(count);
                for (int t = 0; t < count; t += 3)
                {
                    // Mirroring X swaps the triangle orientation.
                    var a = reader.ReadInt32();
                    var b = reader.ReadInt32();
                    var c = reader.ReadInt32();
                    indices.Add(a); indices.Add(c); indices.Add(b);
                }
                geometry.TriangleIndices = indices;
                geometry.Freeze();
                var key = (texture, color, opacity);
                if (!materials.TryGetValue(key, out var material))
                {
                    material = PreviewMaterial(texture, color, opacity);
                    materials[key] = material;
                }
                var surface = new GeometryModel3D(geometry, material) { BackMaterial = opacity < 1 ? null : material };
                if (opacity < 1)
                    translucent.Add(surface);
                else
                    model.Children.Add(surface);
            }
        }
        foreach (var surface in translucent)
            model.Children.Add(surface);
        model.Freeze();
        return model;
    }

    // Every frame of a scrubbed animation uses the same large tattoo picture: load it once.
    static readonly Dictionary<string, BitmapImage> inks = new();

    static BitmapImage LoadTexture(string texture)
    {
        bool ink = texture.EndsWith("_ink.png", StringComparison.Ordinal);
        lock (inks)
        {
            if (ink && inks.TryGetValue(texture, out var known))
                return known;
            var image = new BitmapImage();
            image.BeginInit();
            image.CacheOption = BitmapCacheOption.OnLoad;
            if (!ink)
                image.DecodePixelWidth = 768;
            image.UriSource = new Uri(texture);
            image.EndInit();
            image.Freeze();
            if (ink)
            {
                if (inks.Count >= 4)
                    inks.Clear();
                inks[texture] = image;
            }
            return image;
        }
    }

    static Material PreviewMaterial(string texture, Color color, double opacity)
    {
        Brush brush = new SolidColorBrush(color);
        if (texture.Length > 0)
        {
            try
            {
                var image = LoadTexture(texture);
                brush = new ImageBrush(image) { ViewportUnits = BrushMappingMode.Absolute,
                    Viewport = new Rect(0, 0, 1, 1), Stretch = Stretch.Fill, TileMode = TileMode.Tile };
            }
            catch (Exception problem) when (problem is IOException or NotSupportedException or FileFormatException) { }
        }
        brush.Opacity = opacity;
        var material = new DiffuseMaterial(brush);
        material.Freeze();
        return material;
    }
}

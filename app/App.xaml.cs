using System.Windows;
using System.IO;

namespace Porter;

public partial class App : Application
{
    Mutex? instance;

    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);
        try
        {
            var mutexName = Library.Option(e.Args, "--smoke") == null ? "RobRunPorter.Desktop" : "RobRunPorter.Desktop.Qa";
            instance = new Mutex(true, mutexName, out bool firstInstance);
            if (!firstInstance)
            {
                MessageBox.Show("Rob Run Porter is already open.", "Rob Run Porter", MessageBoxButton.OK, MessageBoxImage.Information);
                Shutdown();
                return;
            }
            var paths = PorterPaths.Resolve(e.Args);
            if (!paths.Ready(out var reason))
            {
                // The setup dialog is the only window for now; keep the app alive when it closes.
                ShutdownMode = ShutdownMode.OnExplicitShutdown;
                var python = Library.LocatePythonAsync(paths.Source, CancellationToken.None).GetAwaiter().GetResult();
                var setup = new SetupWindow(paths, reason, python);
                if (setup.ShowDialog() != true)
                {
                    Shutdown();
                    return;
                }
                paths = PorterPaths.Resolve(e.Args);
                ShutdownMode = ShutdownMode.OnMainWindowClose;
            }
            var library = new Library(e.Args, paths);
            MainWindow = new MainWindow(library, e.Args);
            MainWindow.Show();
        }
        catch (Exception problem)
        {
            if (Library.Option(e.Args, "--smoke") is string directory)
            {
                Directory.CreateDirectory(directory);
                File.WriteAllText(Path.Combine(directory, "startup.log"), problem.ToString());
            }
            else
                MessageBox.Show(problem.Message, "Rob Run Porter", MessageBoxButton.OK, MessageBoxImage.Error);
            Shutdown(1);
        }
    }

    protected override void OnExit(ExitEventArgs e)
    {
        instance?.Dispose();
        base.OnExit(e);
    }
}

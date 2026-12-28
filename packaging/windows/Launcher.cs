using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

class Launcher {
    static void Main() {
        string root = AppDomain.CurrentDomain.BaseDirectory;
        var app = new ProcessStartInfo(Path.Combine(root, @"runtime\pythonw.exe"),
                                       "\"" + Path.Combine(root, @"app\main.py") + "\"");
        app.WorkingDirectory = root;
#if TRAY
        app.Arguments += " --tray";
#endif
#if STORE
        app.EnvironmentVariables["DICTADOCK_MSIX"] = "1";
#endif
        app.UseShellExecute = false;
        app.EnvironmentVariables["HF_HUB_OFFLINE"] = "1";
        app.EnvironmentVariables["HF_HUB_DISABLE_TELEMETRY"] = "1";
        try {
            using (var process = Process.Start(app)) {
                process.WaitForExit();
                if (process.ExitCode == 0) return;
            }
        } catch (Exception error) {
            MessageBox.Show(error.Message, "DictaDock");
            return;
        }
        MessageBox.Show("DictaDock stopped unexpectedly. Check that the ZIP was fully extracted and the Microsoft Visual C++ x64 runtime is installed.", "DictaDock");
    }
}

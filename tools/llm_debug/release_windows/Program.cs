using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class Program
{
    private static readonly bool Chinese = CultureInfo.CurrentUICulture.TwoLetterISOLanguageName == "zh";
    private static readonly string Product = Text("日志 Mod", "Log Mod");

    private static string Text(string chinese, string english)
    {
        return Chinese ? chinese : english;
    }
    private const string SupportFolder = ".llm_mod";
    private static readonly string ExecutableFolder = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location);
    private static readonly string Support = Path.Combine(ExecutableFolder, SupportFolder);

    [STAThread]
    private static int Main(string[] args)
    {
        bool quiet = args.Contains("--quiet");
        try
        {
#if INSTALLER
            Install();
            if (!quiet)
                MessageBox.Show(Text("安装完成。modstart.exe 启动游戏，debug.exe 启动游戏和调试器。",
                    "Installation complete. Use modstart.exe to play or debug.exe to open the game with the Debugger."), Product);
            return 0;
#else
            return Launch(args);
#endif
        }
        catch (Exception error)
        {
            try
            {
                Directory.CreateDirectory(Support);
                File.WriteAllText(Path.Combine(Support, "launcher-error.log"), error.ToString(), Encoding.UTF8);
            }
            catch (IOException) { }
            catch (UnauthorizedAccessException) { }
            if (!quiet)
            {
#if INSTALLER
                string heading = Text("安装失败。", "Installation failed.");
#else
                string heading = Text("启动失败。", "Could not start the Mod.");
#endif
                MessageBox.Show(heading + Environment.NewLine + error.Message, Product, MessageBoxButtons.OK, MessageBoxIcon.Error);
            }
            return 1;
        }
    }

#if INSTALLER
    private sealed class Package
    {
        public string original_name { get; set; }
        public long original_size { get; set; }
        public string original_sha256 { get; set; }
        public string release_id { get; set; }
        public bool local_game_assets { get; set; }
        public bool native_overlay { get; set; }
    }

    private static void Install()
    {
        using (Stream payload = Assembly.GetExecutingAssembly().GetManifestResourceStream("ModPayload"))
        using (var archive = new ZipArchive(payload, ZipArchiveMode.Read))
        {
            Package package;
            using (var reader = new StreamReader(archive.GetEntry("release.json").Open(), Encoding.UTF8))
                package = new JavaScriptSerializer().Deserialize<Package>(reader.ReadToEnd());

            string original = FindOriginalExecutable(package);
            if (original == null)
                throw new InvalidOperationException(Text("请把安装器放到原作游戏 EXE 所在目录（例如 " + package.original_name + "）。",
                    "Place the installer in the same folder as the original game executable (for example, " + package.original_name + ")."));
            string extracted = Path.Combine(ExecutableFolder, "extracted");
            if (package.local_game_assets && !File.Exists(Path.Combine(extracted, "project.binary")))
                throw new InvalidOperationException(Text("请把本地已解包的原作资源放在原作同目录的 extracted 文件夹，确保其中有 project.binary。",
                    "Place the extracted game resources in an extracted folder next to the original game. Make sure it contains project.binary."));

            Directory.CreateDirectory(Support);
            string id = package.release_id + "-" + Guid.NewGuid().ToString("N").Substring(0, 8);
            string release = Path.Combine(Support, "releases", id);
            string oldRelease = ActiveRelease();
            string launcherHash;
            using (Stream launcherBytes = archive.GetEntry("launcher.exe").Open())
                launcherHash = Hash(launcherBytes);
            CheckLaunchers(oldRelease, launcherHash);
            Directory.CreateDirectory(release);
            archive.ExtractToDirectory(release);
            if (package.native_overlay)
                PrepareNativeOverlay(original, release);
            else if (package.local_game_assets)
                PrepareLocalGame(extracted, release);
            File.WriteAllText(Path.Combine(release, "original.txt"), Path.GetFileName(original), new UTF8Encoding(false));

            string launcher = Path.Combine(release, "launcher.exe");
            foreach (string name in new[] { "modstart.exe", "debug.exe" })
            {
                string target = Path.Combine(ExecutableFolder, name);
                if (File.Exists(target) && Hash(target) == launcherHash)
                    continue;
                string temporary = target + "." + id + ".tmp";
                File.Copy(launcher, temporary);
                Publish(temporary, target);
            }
            string active = Path.Combine(Support, "active.txt");
            string marker = Path.Combine(Support, id + ".tmp");
            File.WriteAllText(marker, id, new UTF8Encoding(false));
            Publish(marker, active);
        }
    }

    [DllImport("kernel32.dll", EntryPoint = "CreateHardLinkW", CharSet = CharSet.Unicode, ExactSpelling = true)]
    [return: MarshalAs(UnmanagedType.Bool)]
    private static extern bool CreateHardLink(string link, string existingFile, IntPtr reserved);

    private static void PrepareNativeOverlay(string original, string release)
    {
        string game = Path.Combine(release, "game");
        Directory.CreateDirectory(game);
        string executable = Path.Combine(game, "original.exe");
        if (!CreateHardLink(executable, original, IntPtr.Zero))
            File.Copy(original, executable);
        string script = Path.Combine(release, "tools", "llm_debug", "runtime_support", "event_observer.gd");
        File.WriteAllText(Path.Combine(game, "override.cfg"),
            "[autoload]\nLLMDebugEventObserver=\"*" + script.Replace('\\', '/') +
            "\"\n[application]\nrun/flush_stdout_on_print=true\n", new UTF8Encoding(false));

        string data = Path.Combine(release, "data");
        string marker = Path.Combine(data, ".ready");
        string scratch = Path.Combine(game, "setup");
        Directory.CreateDirectory(scratch);
        string log = Path.Combine(scratch, "godot.log");
        var launch = new ProcessStartInfo();
        launch.FileName = executable;
        launch.WorkingDirectory = game;
        launch.Arguments = "--headless --max-fps 60 --quit-after 120 --log-file " + Quote(log);
        launch.CreateNoWindow = true;
        launch.UseShellExecute = false;
        launch.EnvironmentVariables["LLM_MOD_SETUP_DATA"] = data;
        foreach (string name in new[] { "APPDATA", "LOCALAPPDATA", "TEMP", "TMP" })
            launch.EnvironmentVariables[name] = scratch;
        using (Process process = Process.Start(launch))
        {
            if (!process.WaitForExit(20000))
            {
                process.Kill();
                process.WaitForExit();
                throw new InvalidOperationException(Text("等待原作载入 Mod 超时。日志 " + log,
                    "The game timed out while loading the Mod. See " + log));
            }
            if (process.ExitCode != 0 || !File.Exists(marker))
                throw new InvalidOperationException(Text("原作未能载入 Mod 或读取 Prompt 数据。日志 " + log,
                    "The game could not load the Mod or read its prompt data. See " + log));
        }
        File.Delete(marker);
    }

    private static void PrepareLocalGame(string extracted, string release)
    {
        var launch = new ProcessStartInfo();
        launch.FileName = Path.Combine(release, "python", "python.exe");
        launch.WorkingDirectory = release;
        launch.Arguments = "-E -s -B -X utf8 -m tools.llm_debug.setup_runtime --install-local " + Quote(extracted);
        launch.CreateNoWindow = true;
        launch.UseShellExecute = false;
        launch.RedirectStandardError = true;
        launch.StandardErrorEncoding = Encoding.UTF8;
        using (Process process = Process.Start(launch))
        {
            string error = process.StandardError.ReadToEnd();
            process.WaitForExit();
            if (process.ExitCode != 0)
                throw new InvalidOperationException(Text("无法使用本地解包资源安装 Mod。\n" + error,
                    "The Mod could not be installed using the extracted game resources.\n" + error));
        }
    }

    private static void CheckLaunchers(string oldRelease, string launcherHash)
    {
        string originalLauncher = oldRelease == null ? "" : Path.Combine(oldRelease, "launcher.exe");
        foreach (string name in new[] { "modstart.exe", "debug.exe" })
        {
            string target = Path.Combine(ExecutableFolder, name);
            if (!File.Exists(target))
                continue;
            string hash = Hash(target);
            if (hash != launcherHash && (!File.Exists(originalLauncher) || hash != Hash(originalLauncher)))
                throw new InvalidOperationException(Text("目录中已有同名的 " + name + "，请先将它移到其他位置。",
                    "A file named " + name + " already exists in this folder. Move it before installing."));
        }
    }

    private static string FindOriginalExecutable(Package package)
    {
        string selfName = Path.GetFileName(Assembly.GetExecutingAssembly().Location);
        string[] excluded = { selfName, "modsetup.exe", "modstart.exe", "debug.exe" };
        string[] candidates = Directory.GetFiles(ExecutableFolder, "*.exe")
            .Where(path => !excluded.Any(name => String.Equals(Path.GetFileName(path), name, StringComparison.OrdinalIgnoreCase)))
            .OrderBy(path => !String.Equals(Path.GetFileName(path), package.original_name, StringComparison.OrdinalIgnoreCase))
            .ThenByDescending(path => new FileInfo(path).Length)
            .ToArray();

        string exact = candidates.FirstOrDefault(path =>
            new FileInfo(path).Length == package.original_size && Hash(path) == package.original_sha256);
        if (exact != null)
            return exact;

        return candidates
            .OrderByDescending(path => HasGodotPackTrailer(path))
            .ThenBy(path => !String.Equals(Path.GetFileName(path), package.original_name, StringComparison.OrdinalIgnoreCase))
            .FirstOrDefault(path =>
                IsLikelyGodotGame(path) && (
                    HasGodotPackTrailer(path) ||
                    String.Equals(Path.GetFileName(path), package.original_name, StringComparison.OrdinalIgnoreCase) ||
                    Path.GetFileName(path).IndexOf("ふしだら幻想郷", StringComparison.OrdinalIgnoreCase) >= 0));
    }

    private static bool IsLikelyGodotGame(string path)
    {
        var info = new FileInfo(path);
        return info.Exists && info.Length >= 20L * 1024 * 1024;
    }

    private static bool HasGodotPackTrailer(string path)
    {
        try
        {
            using (var stream = File.OpenRead(path))
            {
                if (stream.Length < 4)
                    return false;
                stream.Seek(-4, SeekOrigin.End);
                byte[] tail = new byte[4];
                return stream.Read(tail, 0, 4) == 4 &&
                    tail[0] == (byte)'G' && tail[1] == (byte)'D' && tail[2] == (byte)'P' && tail[3] == (byte)'C';
            }
        }
        catch (IOException)
        {
            return false;
        }
    }

    private static void Publish(string source, string destination)
    {
        if (File.Exists(destination))
            File.Replace(source, destination, null);
        else
            File.Move(source, destination);
    }

    private static string Hash(string path)
    {
        using (var stream = File.OpenRead(path))
            return Hash(stream);
    }

    private static string Hash(Stream stream)
    {
        using (var sha = SHA256.Create())
            return BitConverter.ToString(sha.ComputeHash(stream)).Replace("-", "").ToLowerInvariant();
    }
#else
    private static int Launch(string[] args)
    {
        string release = ActiveRelease();
        if (release == null)
            throw new InvalidOperationException(Text("请先运行同目录的 modsetup.exe。",
                    "Run modsetup.exe from this folder first."));
        string original = File.ReadAllText(Path.Combine(release, "original.txt"), Encoding.UTF8).Trim();
        if (Path.GetFileName(original) != original || !File.Exists(Path.Combine(ExecutableFolder, original)))
            throw new InvalidOperationException(Text("同目录的原作 EXE 已移动。请恢复它，或重新运行 modsetup.exe。",
                    "The original game executable has been moved. Restore it to this folder or run modsetup.exe again."));
        bool debug = Path.GetFileNameWithoutExtension(Assembly.GetExecutingAssembly().Location)
            .Equals("debug", StringComparison.OrdinalIgnoreCase);
        var launch = new ProcessStartInfo();
        launch.FileName = Path.Combine(release, "python", "python.exe");
        launch.WorkingDirectory = release;
        launch.Arguments = "-E -s -B -X utf8 -m tools.llm_debug.release_entry" +
            " --mode " + (debug ? "debug" : "play") +
            " --data " + Quote(Path.Combine(Support, "userdata")) +
            (args.Contains("--verify") ? " --verify" : "");
        launch.CreateNoWindow = true;
        launch.UseShellExecute = false;
        launch.EnvironmentVariables["LLM_MOD_UI_LANGUAGE"] = Chinese ? "zh_CN" : "en";
        using (Process process = Process.Start(launch))
        {
            process.WaitForExit();
            return process.ExitCode;
        }
    }
#endif

    private static string Quote(string path)
    {
        return "\"" + path + "\"";
    }

    private static string ActiveRelease()
    {
        string active = Path.Combine(Support, "active.txt");
        if (!File.Exists(active))
            return null;
        string id = File.ReadAllText(active, Encoding.UTF8).Trim();
        if (!Regex.IsMatch(id, @"\A[a-z0-9-]{1,80}\z", RegexOptions.CultureInvariant))
            throw new InvalidOperationException(Text("安装记录损坏，请重新运行安装器。",
                    "The installation record is damaged. Run the installer again."));
        string path = Path.Combine(Support, "releases", id);
        return Directory.Exists(path) ? path : null;
    }
}

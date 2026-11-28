using System;
using System.Diagnostics;
using System.Globalization;
using System.IO;
using System.IO.Compression;
using System.Linq;
using System.Reflection;
using System.Security.Cryptography;
using System.Text;
using System.Text.RegularExpressions;
using System.Web.Script.Serialization;
using System.Windows.Forms;

internal static class Program
{
    private const string Product = "日志 Mod";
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
                MessageBox.Show("安装完成。modstart.exe 启动游戏，debug.exe 启动游戏和调试器。", Product);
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
                MessageBox.Show(error.Message, Product, MessageBoxButtons.OK, MessageBoxIcon.Error);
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
    }

    private static void Install()
    {
        using (Stream payload = Assembly.GetExecutingAssembly().GetManifestResourceStream("ModPayload"))
        using (var archive = new ZipArchive(payload, ZipArchiveMode.Read))
        {
            Package package;
            using (var reader = new StreamReader(archive.GetEntry("release.json").Open(), Encoding.UTF8))
                package = new JavaScriptSerializer().Deserialize<Package>(reader.ReadToEnd());

            string original = Directory.GetFiles(ExecutableFolder, "*.exe")
                .OrderBy(path => !String.Equals(Path.GetFileName(path), package.original_name, StringComparison.OrdinalIgnoreCase))
                .FirstOrDefault(path => new FileInfo(path).Length == package.original_size &&
                    Hash(path) == package.original_sha256);
            if (original == null)
                throw new InvalidOperationException("请把安装器放到受支持的原作 EXE 所在目录。此安装包对应 " + package.original_name + "。");
            string extracted = Path.Combine(ExecutableFolder, "extracted");
            if (package.local_game_assets && !File.Exists(Path.Combine(extracted, "project.binary")))
                throw new InvalidOperationException("请把本地已解包的原作资源放在原作同目录的 extracted 文件夹，确保其中有 project.binary。");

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
            if (package.local_game_assets)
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
                throw new InvalidOperationException("无法使用本地解包资源安装 Mod。\n" + error);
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
                throw new InvalidOperationException("目录中已有同名的 " + name + "，请先将它移到其他位置。");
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
            throw new InvalidOperationException("请先运行同目录的 modsetup.exe。");
        string original = File.ReadAllText(Path.Combine(release, "original.txt"), Encoding.UTF8).Trim();
        if (Path.GetFileName(original) != original || !File.Exists(Path.Combine(ExecutableFolder, original)))
            throw new InvalidOperationException("同目录的原作 EXE 已移动。请恢复它，或重新运行 modsetup.exe。");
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
            throw new InvalidOperationException("安装记录损坏，请重新运行安装器。");
        string path = Path.Combine(Support, "releases", id);
        return Directory.Exists(path) ? path : null;
    }
}

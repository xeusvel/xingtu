// XingTu.ShellExt - Windows Explorer thumbnail handler (IThumbnailProvider) for XingTu.
//
// Supports .psd, .ai and .pdf. The actual rendering is delegated to the XingTu thumbnail CLI:
//     XingTu.exe --thumb <input> <output.png> <max-side>
// which is run head-less (no Qt) in a child process. Results are cached as PNG files under
// %LOCALAPPDATA%\XingTu\shell_thumbs (or XINGTU_DATA_DIR\shell_thumbs, or XINGTU_SHELL_EXT_CACHE).
//
// Windows 11 runs thumbnail handlers out of process (isolation). In that mode the Shell only
// calls IInitializeWithStream, so the stream is hashed (content-addressed cache) and spilled to a
// temporary input file for the CLI. When the handler is used in-process (third-party callers
// using IInitializeWithItem / IInitializeWithFile), thumbnails are cached by path + mtime + size.
//
// C# 5 syntax only (compiled by the .NET Framework 4.8 csc.exe). Any exception that escapes into
// Explorer would be fatal for the handler host, so every COM entry point catches everything.
//
// This file is compiled with:
//   csc /target:library /platform:anycpu /out:bin\XingTu.ShellExt.dll /r:System.Drawing.dll src\XingTu.ShellExt.cs
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using System.Threading;
using Microsoft.Win32;

[assembly: AssemblyTitle("XingTu Shell Thumbnail Provider")]
[assembly: AssemblyDescription("Explorer thumbnail handler for XingTu (PSD, AI and PDF)")]
[assembly: AssemblyCompany("XingTu")]
[assembly: AssemblyProduct("XingTu")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]
[assembly: ComVisible(false)]

namespace XingTu.ShellExt
{
    // ---------------------------------------------------------------------------------------
    // COM interfaces (vtable order matters; only the methods we call are declared where the
    // slot is at the start of the interface).
    // ---------------------------------------------------------------------------------------

    [ComImport, Guid("43826d1e-e718-42ee-bc55-a1e261c37bfe"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IShellItem
    {
        [PreserveSig] int BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv);
        [PreserveSig] int GetParent(out IShellItem ppsi);
        [PreserveSig] int GetDisplayName(uint sigdnName, out IntPtr ppszName);
        [PreserveSig] int GetAttributes(uint sfgaoMask, out uint psfgaoAttribs);
        [PreserveSig] int Compare(IShellItem psi, uint hint, out int piOrder);
    }

    // Only Read is needed and it is the first method after IUnknown.
    [ComImport, Guid("0000000c-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IStream
    {
        [PreserveSig] int Read(IntPtr pv, int cb, out int pcbRead);
    }

    [ComImport, Guid("e357fccd-a995-4576-b01f-234630154e96"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IThumbnailProvider
    {
        [PreserveSig] int GetThumbnail(uint cx, out IntPtr phbmp, out int pdwAlpha);
    }

    [ComImport, Guid("b824b49d-22ac-4161-ac8a-9916e8fa3f7f"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IInitializeWithStream
    {
        [PreserveSig] int Initialize([MarshalAs(UnmanagedType.Interface)] IStream pstream, uint grfMode);
    }

    [ComImport, Guid("7f73be3f-fb79-493c-a6c7-7ee14e245841"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IInitializeWithItem
    {
        [PreserveSig] int Initialize([MarshalAs(UnmanagedType.Interface)] IShellItem psi, uint grfMode);
    }

    [ComImport, Guid("b7d14566-0509-4cce-a71f-0a554233bd9b"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IInitializeWithFile
    {
        [PreserveSig] int Initialize([MarshalAs(UnmanagedType.LPWStr)] string pszFilePath, uint grfMode);
    }

    // ---------------------------------------------------------------------------------------
    // The COM class. The CLSID is also hard-coded in register.py and the build script.
    // ---------------------------------------------------------------------------------------

    [Guid("B1C9AB4F-7953-4015-B99B-93FAF7654C5E")]
    [ComVisible(true)]
    [ClassInterface(ClassInterfaceType.None)]
    [ProgId("XingTu.ShellExt.ThumbnailProvider")]
    public sealed class ThumbnailProvider : IThumbnailProvider, IInitializeWithStream, IInitializeWithItem, IInitializeWithFile
    {
        public const string ClsidString = "{B1C9AB4F-7953-4015-B99B-93FAF7654C5E}";
        public const string ServerFile = "mscoree.dll";
        public const string AssemblyName = "XingTu.ShellExt, Version=1.0.0.0, Culture=neutral, PublicKeyToken=null";
        public const string RuntimeVersion = "v4.0.30319";
        public const string TypeName = "XingTu.ShellExt.ThumbnailProvider";
        public const string ProgIdString = "XingTu.ShellExt.ThumbnailProvider";

        private const int ModeNone = 0;
        private const int ModeItem = 1;
        private const int ModeFile = 2;
        private const int ModeStream = 3;

        private const uint SIGDN_FILESYSPATH = 0x80058000u;
        private const int S_OK = 0;
        private const int E_FAIL = unchecked((int)0x80004005);
        private const int E_INVALIDARG = unchecked((int)0x80070057);
        private const int E_UNEXPECTED = unchecked((int)0x8000FFFF);
        private const int E_ALREADYINIT = unchecked((int)0x800704DF); // HRESULT_FROM_WIN32(ERROR_ALREADY_INITIALIZED)
        private const int WTSAT_ARGB = 2;

        private readonly object _gate = new object();
        private readonly object _work = new object();

        private int _mode;
        private string _path;
        private IStream _stream; // kept alive for the first GetThumbnail call
        private byte[] _streamBytes; // read once, so repeated GetThumbnail calls still work
        private bool _streamRead;
        private string _streamReadError;
        private string _streamHash;

        // --- IInitializeWithStream (the interface Explorer uses out of process) -------------

        public int Initialize(IStream pstream, uint grfMode)
        {
            try
            {
                if (pstream == null) { ThumbStore.Log("init(stream): null stream"); return E_INVALIDARG; }
                lock (_gate)
                {
                    if (_mode != ModeNone) return E_ALREADYINIT;
                    _mode = ModeStream;
                    _stream = pstream;
                }
                ThumbStore.Log("init: stream");
                return S_OK;
            }
            catch (Exception ex)
            {
                ThumbStore.Log("init(stream) exception: " + ex);
                return E_FAIL;
            }
        }

        // --- IInitializeWithItem (in-process callers that hand us an IShellItem) ------------

        public int Initialize(IShellItem psi, uint grfMode)
        {
            IntPtr psz = IntPtr.Zero;
            try
            {
                if (psi == null) { ThumbStore.Log("init(item): null item"); return E_INVALIDARG; }
                int hr = psi.GetDisplayName(SIGDN_FILESYSPATH, out psz);
                string path = null;
                if (psz != IntPtr.Zero)
                {
                    path = Marshal.PtrToStringUni(psz);
                    Marshal.FreeCoTaskMem(psz);
                    psz = IntPtr.Zero;
                }
                if (hr != S_OK || string.IsNullOrEmpty(path))
                {
                    ThumbStore.Log("init(item): GetDisplayName hr=0x" + hr.ToString("X8"));
                    return hr != S_OK ? hr : E_FAIL;
                }
                return StorePath(ModeItem, path);
            }
            catch (Exception ex)
            {
                ThumbStore.Log("init(item) exception: " + ex);
                return E_FAIL;
            }
            finally
            {
                if (psz != IntPtr.Zero) { try { Marshal.FreeCoTaskMem(psz); } catch { } }
            }
        }

        // --- IInitializeWithFile (in-process callers that hand us a path) -------------------

        public int Initialize(string pszFilePath, uint grfMode)
        {
            try
            {
                if (string.IsNullOrEmpty(pszFilePath)) { ThumbStore.Log("init(file): empty path"); return E_INVALIDARG; }
                return StorePath(ModeFile, pszFilePath);
            }
            catch (Exception ex)
            {
                ThumbStore.Log("init(file) exception: " + ex);
                return E_FAIL;
            }
        }

        private int StorePath(int mode, string path)
        {
            lock (_gate)
            {
                if (_mode != ModeNone) return E_ALREADYINIT;
                _mode = mode;
                _path = path;
            }
            ThumbStore.Log("init: " + (mode == ModeItem ? "item" : "file") + " path=" + path);
            return S_OK;
        }

        // --- IThumbnailProvider -------------------------------------------------------------

        public int GetThumbnail(uint cx, out IntPtr phbmp, out int pdwAlpha)
        {
            phbmp = IntPtr.Zero;
            pdwAlpha = 0;
            Stopwatch watch = Stopwatch.StartNew();
            try
            {
                if (cx == 0) { ThumbStore.Log("get: cx=0"); return E_INVALIDARG; }

                int mode;
                string path;
                IStream stream;
                lock (_gate)
                {
                    mode = _mode;
                    path = _path;
                    stream = _stream;
                }
                if (mode == ModeNone) { ThumbStore.Log("get: not initialized"); return E_UNEXPECTED; }

                lock (_work)
                {
                    ThumbResult result;
                    if (mode == ModeStream)
                    {
                        result = ThumbStore.GetStreamThumb(this, cx);
                    }
                    else
                    {
                        result = ThumbStore.GetPathThumb(path, cx);
                    }
                    if (result == null || result.Png == null || result.Png.Length == 0)
                    {
                        ThumbStore.Log("get: no thumbnail cx=" + cx + " elapsed=" + watch.ElapsedMilliseconds + "ms");
                        return E_FAIL;
                    }

                    IntPtr hbm = ThumbStore.BuildHBitmap(result.Png, cx);
                    if (hbm == IntPtr.Zero)
                    {
                        // A corrupt cache entry should not poison future calls.
                        if (result.CachePath != null) ThumbStore.TryDelete(result.CachePath);
                        ThumbStore.Log("get: bitmap conversion failed cx=" + cx + " elapsed=" + watch.ElapsedMilliseconds + "ms");
                        return E_FAIL;
                    }
                    phbmp = hbm;
                    pdwAlpha = WTSAT_ARGB;
                    ThumbStore.Log("get: ok cx=" + cx + " fromCache=" + result.FromCache + " bytes=" + result.Png.Length +
                        " elapsed=" + watch.ElapsedMilliseconds + "ms");
                    return S_OK;
                }
            }
            catch (Exception ex)
            {
                ThumbStore.Log("get: exception cx=" + cx + " " + ex);
                try { if (phbmp != IntPtr.Zero) { ThumbStore.DeleteObject(phbmp); } } catch { }
                phbmp = IntPtr.Zero;
                pdwAlpha = 0;
                return E_FAIL;
            }
        }

        // --- per-instance stream handling (called under _work) ------------------------------

        internal byte[] GetStreamBytes()
        {
            if (_streamRead) return _streamBytes;
            _streamRead = true;
            try
            {
                IStream stream = _stream;
                _stream = null;
                if (stream == null) { _streamReadError = "no stream"; return null; }
                long max = ThumbStore.MaxStreamBytes();
                string error;
                byte[] data = ThumbStore.ReadStreamAll(stream, max, out error);
                if (data == null)
                {
                    _streamReadError = error;
                    ThumbStore.Log("stream: read failed: " + error);
                    return null;
                }
                _streamBytes = data;
                _streamReadError = null;
                return data;
            }
            catch (Exception ex)
            {
                _streamReadError = ex.Message;
                ThumbStore.Log("stream: read exception: " + ex);
                return null;
            }
        }

        internal string GetStreamReadError()
        {
            return _streamReadError;
        }

        internal string GetStreamHash()
        {
            if (_streamHash == null && _streamBytes != null) _streamHash = ThumbStore.HashHex(_streamBytes);
            return _streamHash;
        }
    }

    // ---------------------------------------------------------------------------------------
    // Static helpers: cache, CLI invocation, PNG -> HBITMAP, logging.
    // ---------------------------------------------------------------------------------------

    internal sealed class ThumbResult
    {
        public byte[] Png;
        public string CachePath;
        public bool FromCache;
    }

    internal sealed class CliCommand
    {
        public string FileName;
        public string ArgsPrefix;
        public string Description;
    }

    internal sealed class CliRunResult
    {
        public bool Ok;
        public bool TimedOut;
        public int ExitCode = -1;
        public string Detail;
        public int ElapsedMs;
    }

    internal static class ThumbStore
    {
        public const long MaxPngBytes = 32L * 1024 * 1024;
        public const int DefaultTimeoutMs = 20000;
        public const int MaxSideLimit = 1024;
        public const long DefaultMaxStreamBytes = 512L * 1024 * 1024;

        private static readonly string[] SupportedExtensions = new string[] { ".psd", ".pdf", ".ai" };
        private static readonly object LogLock = new object();
        private static readonly UTF8Encoding Utf8NoBom = new UTF8Encoding(false);
        private static readonly char[] QuoteTriggers = new char[] { ' ', '\t', '\n', '\v', '"' };

        // ---------------- configuration ----------------

        public static string CacheDir()
        {
            try
            {
                string env = Environment.GetEnvironmentVariable("XINGTU_SHELL_EXT_CACHE");
                if (!string.IsNullOrEmpty(env)) return env;
                env = Environment.GetEnvironmentVariable("XINGTU_DATA_DIR");
                if (!string.IsNullOrEmpty(env)) return Path.Combine(env, "shell_thumbs");
                string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                return Path.Combine(local, "XingTu", "shell_thumbs");
            }
            catch
            {
                return Path.Combine(Path.GetTempPath(), "XingTu-shell_thumbs");
            }
        }

        private static string EnsureCacheDir()
        {
            try
            {
                string dir = CacheDir();
                Directory.CreateDirectory(dir);
                return dir;
            }
            catch (Exception ex)
            {
                Log("cache: cannot create cache dir: " + ex.Message);
                return null;
            }
        }

        public static int TimeoutMs()
        {
            try
            {
                string s = Environment.GetEnvironmentVariable("XINGTU_SHELL_EXT_TIMEOUT_MS");
                int v;
                if (!string.IsNullOrEmpty(s) && int.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out v))
                    return Math.Max(100, Math.Min(120000, v));
            }
            catch { }
            return DefaultTimeoutMs;
        }

        public static long MaxStreamBytes()
        {
            try
            {
                string s = Environment.GetEnvironmentVariable("XINGTU_SHELL_EXT_MAX_STREAM_MB");
                int v;
                if (!string.IsNullOrEmpty(s) && int.TryParse(s, NumberStyles.Integer, CultureInfo.InvariantCulture, out v))
                    return (long)Math.Max(1, Math.Min(2048, v)) * 1024L * 1024L;
            }
            catch { }
            return DefaultMaxStreamBytes;
        }

        private static int RequestCx(uint cx)
        {
            if (cx < 16) return 16;
            if (cx > MaxSideLimit) return MaxSideLimit;
            return (int)cx;
        }

        public static bool IsSupportedExtension(string ext)
        {
            if (string.IsNullOrEmpty(ext)) return false;
            for (int i = 0; i < SupportedExtensions.Length; i++)
                if (string.Equals(SupportedExtensions[i], ext, StringComparison.OrdinalIgnoreCase)) return true;
            return false;
        }

        // ---------------- logging ----------------

        public static void Log(string message)
        {
            try
            {
                string dir = CacheDir();
                string logPath = Path.Combine(dir, "provider.log");
                lock (LogLock)
                {
                    try
                    {
                        Directory.CreateDirectory(dir);
                        FileInfo fi = new FileInfo(logPath);
                        if (fi.Exists && fi.Length > 1024 * 1024)
                        {
                            string old = logPath + ".1";
                            TryDelete(old);
                            try { File.Move(logPath, old); } catch { }
                        }
                        string line = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff", CultureInfo.InvariantCulture) +
                            " pid=" + Process.GetCurrentProcess().Id +
                            " tid=" + Thread.CurrentThread.ManagedThreadId + " " + message + "\r\n";
                        File.AppendAllText(logPath, line, Utf8NoBom);
                    }
                    catch { }
                }
            }
            catch { }
        }

        // ---------------- small IO helpers ----------------

        public static bool TryDelete(string path)
        {
            if (string.IsNullOrEmpty(path)) return false;
            try
            {
                if (File.Exists(path)) { File.Delete(path); return true; }
            }
            catch { }
            return false;
        }

        public static string HashHex(byte[] data)
        {
            using (SHA256 sha = SHA256.Create())
            {
                byte[] hash = sha.ComputeHash(data);
                StringBuilder sb = new StringBuilder(hash.Length * 2);
                for (int i = 0; i < hash.Length; i++) sb.Append(hash[i].ToString("x2", CultureInfo.InvariantCulture));
                return sb.ToString();
            }
        }

        private static byte[] ReadFileBounded(string path, long maxBytes)
        {
            try
            {
                FileInfo fi = new FileInfo(path);
                if (!fi.Exists || fi.Length <= 0 || fi.Length > maxBytes) return null;
                return File.ReadAllBytes(path);
            }
            catch { return null; }
        }

        private static byte[] TryReadCache(string cachePath)
        {
            try
            {
                byte[] data = ReadFileBounded(cachePath, MaxPngBytes);
                if (data == null) return null;
                if (!IsDecodablePng(data)) return null;
                return data;
            }
            catch { return null; }
        }

        private static bool IsDecodablePng(byte[] png)
        {
            try
            {
                using (MemoryStream ms = new MemoryStream(png, false))
                using (Bitmap bmp = new Bitmap(ms))
                {
                    return bmp.Width > 0 && bmp.Height > 0;
                }
            }
            catch { return false; }
        }

        // Promote a private temporary output to the shared cache path. Never overwrites an
        // existing entry: any valid cached PNG is equivalent. The temp file is always consumed.
        private static void Promote(string tempPath, string cachePath)
        {
            try
            {
                if (File.Exists(cachePath)) { TryDelete(tempPath); return; }
                try
                {
                    File.Move(tempPath, cachePath);
                    return;
                }
                catch (IOException)
                {
                    if (File.Exists(cachePath)) { TryDelete(tempPath); return; }
                }
                catch (UnauthorizedAccessException)
                {
                    if (File.Exists(cachePath)) { TryDelete(tempPath); return; }
                }
                try { File.Copy(tempPath, cachePath, false); } catch { }
                TryDelete(tempPath);
            }
            catch (Exception ex)
            {
                Log("cache: promote failed: " + ex.Message);
                TryDelete(tempPath);
            }
        }

        // ---------------- cache housekeeping ----------------

        private static void MaybePrune(string cacheDir)
        {
            try
            {
                string marker = Path.Combine(cacheDir, ".last_prune");
                DateTime now = DateTime.UtcNow;
                try
                {
                    if (File.Exists(marker) && (now - File.GetLastWriteTimeUtc(marker)).TotalHours < 6) return;
                }
                catch { return; }
                try { File.WriteAllText(marker, now.ToString("o", CultureInfo.InvariantCulture), Utf8NoBom); } catch { }

                string[] files;
                try { files = Directory.GetFiles(cacheDir); } catch { return; }
                for (int i = 0; i < files.Length; i++)
                {
                    string f = files[i];
                    string name = Path.GetFileName(f);
                    try
                    {
                        DateTime wt = File.GetLastWriteTimeUtc(f);
                        bool temp = name.StartsWith("in.", StringComparison.OrdinalIgnoreCase) ||
                                    (name.StartsWith("out.", StringComparison.OrdinalIgnoreCase) &&
                                     name.EndsWith(".tmp.png", StringComparison.OrdinalIgnoreCase));
                        if (temp)
                        {
                            if ((now - wt).TotalHours > 1) TryDelete(f);
                        }
                        else if (name.EndsWith(".png", StringComparison.OrdinalIgnoreCase))
                        {
                            if ((now - wt).TotalDays > 30) TryDelete(f);
                        }
                    }
                    catch { }
                }
            }
            catch { }
        }

        // ---------------- CLI location ----------------

        private static string TrimQuotes(string s)
        {
            if (s == null) return null;
            s = s.Trim();
            if (s.Length >= 2 && s[0] == '"' && s[s.Length - 1] == '"') s = s.Substring(1, s.Length - 2);
            return s;
        }

        private static string ReadRegString(RegistryKey root, string subkey, string valueName)
        {
            try
            {
                using (RegistryKey k = root.OpenSubKey(subkey))
                {
                    if (k == null) return null;
                    object v = k.GetValue(valueName);
                    return v as string;
                }
            }
            catch { return null; }
        }

        private static CliCommand MakeCommand(string exePath, string argsPrefix, out string error)
        {
            error = null;
            try
            {
                if (string.IsNullOrEmpty(exePath)) { error = "empty exe path"; return null; }
                exePath = Environment.ExpandEnvironmentVariables(TrimQuotes(exePath));
                if (argsPrefix == null) argsPrefix = "";
                argsPrefix = argsPrefix.Trim();

                if (exePath.EndsWith(".py", StringComparison.OrdinalIgnoreCase))
                {
                    if (!File.Exists(exePath)) { error = "script not found: " + exePath; return null; }
                    string python = Environment.GetEnvironmentVariable("XINGTU_PYTHON");
                    python = TrimQuotes(python);
                    if (!string.IsNullOrEmpty(python))
                    {
                        python = Environment.ExpandEnvironmentVariables(python);
                        if (!File.Exists(python)) { error = "XINGTU_PYTHON not found: " + python; return null; }
                    }
                    else
                    {
                        string candidate = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.UserProfile),
                            ".dsh", "dsh-runtimes", "dsh-primary-runtime", "dependencies", "python", "python.exe");
                        if (File.Exists(candidate)) python = candidate;
                        else python = "python.exe";
                    }
                    CliCommand c = new CliCommand();
                    c.FileName = python;
                    c.ArgsPrefix = QuoteArg(exePath) + (argsPrefix.Length > 0 ? " " + argsPrefix : "");
                    c.Description = python + " " + c.ArgsPrefix;
                    return c;
                }

                if (!File.Exists(exePath)) { error = "executable not found: " + exePath; return null; }
                CliCommand cmd = new CliCommand();
                cmd.FileName = exePath;
                cmd.ArgsPrefix = argsPrefix;
                cmd.Description = exePath + (argsPrefix.Length > 0 ? " " + argsPrefix : "");
                return cmd;
            }
            catch (Exception ex)
            {
                error = ex.Message;
                return null;
            }
        }

        private static CliCommand ResolveCli(out string error)
        {
            error = null;

            // 1. Development / testing override: XINGTU_EXE (+ optional XINGTU_EXE_ARGS).
            try
            {
                string envExe = Environment.GetEnvironmentVariable("XINGTU_EXE");
                if (!string.IsNullOrEmpty(envExe))
                {
                    string envArgs = Environment.GetEnvironmentVariable("XINGTU_EXE_ARGS");
                    string envErr;
                    CliCommand c = MakeCommand(envExe, envArgs, out envErr);
                    if (c != null) return c;
                    // An explicit override that does not work is an error: do not silently run
                    // some other XingTu.exe when the caller asked for this one.
                    error = "XINGTU_EXE is set but unusable: " + envErr;
                    Log("cli: " + error);
                    return null;
                }
            }
            catch { }

            // 2. Next to the DLL and in its parent directories (installed / portable layout).
            try
            {
                string dllDir = Path.GetDirectoryName(typeof(ThumbnailProvider).Assembly.Location);
                for (int i = 0; i < 6 && !string.IsNullOrEmpty(dllDir); i++)
                {
                    string cand = Path.Combine(dllDir, "XingTu.exe");
                    if (File.Exists(cand))
                    {
                        CliCommand c = new CliCommand();
                        c.FileName = cand;
                        c.ArgsPrefix = "";
                        c.Description = cand;
                        return c;
                    }
                    string binCand = Path.Combine(Path.Combine(dllDir, "bin"), "XingTu.exe");
                    if (File.Exists(binCand))
                    {
                        CliCommand c = new CliCommand();
                        c.FileName = binCand;
                        c.ArgsPrefix = "";
                        c.Description = binCand;
                        return c;
                    }
                    DirectoryInfo parent = Directory.GetParent(dllDir);
                    if (parent == null) break;
                    dllDir = parent.FullName;
                }
            }
            catch { }

            // 3. Developer override stored in the registry (used when the surrogate host does not
            //    inherit our environment variables; register.py --cli writes it for tests).
            try
            {
                string devExe = ReadRegString(Registry.CurrentUser, @"Software\XingTu\ShellExt", "ThumbCliExe");
                if (!string.IsNullOrEmpty(devExe))
                {
                    string devArgs = ReadRegString(Registry.CurrentUser, @"Software\XingTu\ShellExt", "ThumbCliArgs");
                    string devErr;
                    CliCommand c = MakeCommand(devExe, devArgs, out devErr);
                    if (c != null) return c;
                    Log("cli: HKCU ThumbCliExe ignored: " + devErr);
                }
            }
            catch { }

            // 4. Registered application paths / install location.
            string[] regCandidates = new string[]
            {
                ReadRegString(Registry.CurrentUser, @"Software\Microsoft\Windows\CurrentVersion\App Paths\XingTu.exe", null),
                ReadRegString(Registry.LocalMachine, @"Software\Microsoft\Windows\CurrentVersion\App Paths\XingTu.exe", null),
                ReadRegString(Registry.CurrentUser, @"Software\XingTu", "ExePath"),
                ReadRegString(Registry.LocalMachine, @"Software\XingTu", "ExePath"),
                ReadRegString(Registry.CurrentUser, @"Software\XingTu", "InstallPath"),
                ReadRegString(Registry.LocalMachine, @"Software\XingTu", "InstallPath"),
                ReadRegString(Registry.CurrentUser, @"Software\Microsoft\Windows\CurrentVersion\Uninstall\XingTu", "InstallLocation"),
                ReadRegString(Registry.LocalMachine, @"Software\Microsoft\Windows\CurrentVersion\Uninstall\XingTu", "InstallLocation")
            };
            for (int i = 0; i < regCandidates.Length; i++)
            {
                string cand = TrimQuotes(regCandidates[i]);
                if (string.IsNullOrEmpty(cand)) continue;
                try
                {
                    cand = Environment.ExpandEnvironmentVariables(cand);
                    if (Directory.Exists(cand)) cand = Path.Combine(cand, "XingTu.exe");
                    if (File.Exists(cand))
                    {
                        CliCommand c = new CliCommand();
                        c.FileName = cand;
                        c.ArgsPrefix = "";
                        c.Description = cand;
                        return c;
                    }
                }
                catch { }
            }

            // 5. Default install locations.
            try
            {
                List<string> defaults = new List<string>();
                string local = Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData);
                if (!string.IsNullOrEmpty(local)) defaults.Add(Path.Combine(local, @"Programs\XingTu\XingTu.exe"));
                string pf = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles);
                if (!string.IsNullOrEmpty(pf)) defaults.Add(Path.Combine(pf, @"XingTu\XingTu.exe"));
                string pf86 = Environment.GetFolderPath(Environment.SpecialFolder.ProgramFilesX86);
                if (!string.IsNullOrEmpty(pf86)) defaults.Add(Path.Combine(pf86, @"XingTu\XingTu.exe"));
                for (int i = 0; i < defaults.Count; i++)
                {
                    if (File.Exists(defaults[i]))
                    {
                        CliCommand c = new CliCommand();
                        c.FileName = defaults[i];
                        c.ArgsPrefix = "";
                        c.Description = defaults[i];
                        return c;
                    }
                }
            }
            catch { }

            error = "XingTu.exe not found (DLL dir, registry, LOCALAPPDATA\\Programs\\XingTu, Program Files)";
            return null;
        }

        private static string QuoteArg(string arg)
        {
            if (arg == null) return "\"\"";
            if (arg.Length > 0 && arg.IndexOfAny(QuoteTriggers) < 0) return arg;
            StringBuilder sb = new StringBuilder();
            sb.Append('"');
            int backslashes = 0;
            for (int i = 0; i < arg.Length; i++)
            {
                char c = arg[i];
                if (c == '\\')
                {
                    backslashes++;
                }
                else if (c == '"')
                {
                    sb.Append('\\', backslashes * 2 + 1);
                    sb.Append('"');
                    backslashes = 0;
                }
                else
                {
                    if (backslashes > 0) { sb.Append('\\', backslashes); backslashes = 0; }
                    sb.Append(c);
                }
            }
            if (backslashes > 0) sb.Append('\\', backslashes * 2);
            sb.Append('"');
            return sb.ToString();
        }

        // ---------------- CLI process handling ----------------

        private static CliRunResult RunCli(CliCommand cli, string sourcePath, string outPath, int cx)
        {
            int timeoutMs = TimeoutMs();
            Stopwatch watch = Stopwatch.StartNew();
            Process process = null;
            IntPtr job = IntPtr.Zero;
            try
            {
                ProcessStartInfo psi = new ProcessStartInfo();
                psi.FileName = cli.FileName;
                string args = "--thumb " + QuoteArg(sourcePath) + " " + QuoteArg(outPath) + " " + cx.ToString(CultureInfo.InvariantCulture);
                psi.Arguments = cli.ArgsPrefix.Length > 0 ? cli.ArgsPrefix + " " + args : args;
                psi.UseShellExecute = false;
                psi.CreateNoWindow = true;
                psi.WindowStyle = ProcessWindowStyle.Hidden;
                psi.RedirectStandardOutput = true;
                psi.RedirectStandardError = true;
                try { psi.WorkingDirectory = Path.GetDirectoryName(outPath); } catch { }

                StringBuilder outBuf = new StringBuilder();
                StringBuilder errBuf = new StringBuilder();
                object bufLock = new object();
                process = new Process();
                process.StartInfo = psi;
                process.OutputDataReceived += delegate(object s, DataReceivedEventArgs e)
                {
                    if (e.Data == null) return;
                    lock (bufLock) { if (outBuf.Length < 2048) outBuf.AppendLine(e.Data); }
                };
                process.ErrorDataReceived += delegate(object s, DataReceivedEventArgs e)
                {
                    if (e.Data == null) return;
                    lock (bufLock) { if (errBuf.Length < 2048) errBuf.AppendLine(e.Data); }
                };
                process.Start();
                try
                {
                    job = CreateKillOnCloseJob();
                    if (job != IntPtr.Zero && !AssignProcessToJobObject(job, process.Handle)) { CloseHandle(job); job = IntPtr.Zero; }
                }
                catch { if (job != IntPtr.Zero) { try { CloseHandle(job); } catch { } job = IntPtr.Zero; } }
                process.BeginOutputReadLine();
                process.BeginErrorReadLine();

                bool exited = process.WaitForExit(timeoutMs);
                if (!exited)
                {
                    try { if (job != IntPtr.Zero) TerminateJobObject(job, 1); } catch { }
                    try { if (!process.HasExited) process.Kill(); } catch { }
                    try { process.WaitForExit(3000); } catch { }
                    watch.Stop();
                    Log("cli: TIMEOUT after " + timeoutMs + "ms (" + watch.ElapsedMilliseconds + "ms elapsed) " + cli.Description);
                    return new CliRunResult { Ok = false, TimedOut = true, Detail = "timeout after " + timeoutMs + "ms", ElapsedMs = (int)watch.ElapsedMilliseconds };
                }
                try { process.WaitForExit(); } catch { }
                int code = -1;
                try { code = process.ExitCode; } catch { }
                watch.Stop();
                string stderr;
                lock (bufLock) { stderr = errBuf.ToString().Trim(); }
                if (stderr.Length > 400) stderr = stderr.Substring(stderr.Length - 400);
                stderr = stderr.Replace("\r", " ").Replace("\n", " ");

                if (code != 0)
                {
                    Log("cli: exit=" + code + " in " + watch.ElapsedMilliseconds + "ms " + cli.Description + (stderr.Length > 0 ? " stderr=" + stderr : ""));
                    return new CliRunResult { Ok = false, ExitCode = code, Detail = "exit code " + code + (stderr.Length > 0 ? ": " + stderr : ""), ElapsedMs = (int)watch.ElapsedMilliseconds };
                }
                FileInfo fi = new FileInfo(outPath);
                if (!fi.Exists || fi.Length <= 0)
                {
                    Log("cli: exit=0 but no output in " + watch.ElapsedMilliseconds + "ms " + cli.Description);
                    return new CliRunResult { Ok = false, ExitCode = code, Detail = "exit 0 but no output file", ElapsedMs = (int)watch.ElapsedMilliseconds };
                }
                return new CliRunResult { Ok = true, ExitCode = 0, ElapsedMs = (int)watch.ElapsedMilliseconds };
            }
            catch (Exception ex)
            {
                watch.Stop();
                Log("cli: start/run exception in " + watch.ElapsedMilliseconds + "ms (" + cli.Description + "): " + ex.Message);
                return new CliRunResult { Ok = false, Detail = ex.Message, ElapsedMs = (int)watch.ElapsedMilliseconds };
            }
            finally
            {
                if (job != IntPtr.Zero) { try { CloseHandle(job); } catch { } }
                if (process != null) { try { process.Dispose(); } catch { } }
            }
        }

        // ---------------- thumbnail generation: path based (IInitializeWithItem/File) ------

        public static ThumbResult GetPathThumb(string path, uint cx)
        {
            try
            {
                if (string.IsNullOrEmpty(path)) { Log("path: empty path"); return null; }
                string ext = Path.GetExtension(path);
                if (!IsSupportedExtension(ext))
                {
                    Log("path: unsupported extension '" + ext + "' " + path);
                    return null;
                }
                FileInfo fi = new FileInfo(path);
                if (!fi.Exists) { Log("path: file missing " + path); return null; }
                long mtimeTicks;
                long size;
                try
                {
                    mtimeTicks = fi.LastWriteTimeUtc.Ticks;
                    size = fi.Length;
                }
                catch (Exception ex) { Log("path: stat failed " + ex.Message); return null; }

                string cacheDir = EnsureCacheDir();
                if (cacheDir == null) return null;

                string keyMaterial = "path|" + path.ToLowerInvariant() + "|" + mtimeTicks.ToString(CultureInfo.InvariantCulture) + "|" +
                                     size.ToString(CultureInfo.InvariantCulture) + "|" + cx.ToString(CultureInfo.InvariantCulture);
                string key = HashHex(Encoding.UTF8.GetBytes(keyMaterial));
                string cachePath = Path.Combine(cacheDir, key + "-" + cx.ToString(CultureInfo.InvariantCulture) + ".png");
                byte[] cached = TryReadCache(cachePath);
                if (cached != null)
                {
                    Log("path: cache hit " + Path.GetFileName(path) + " cx=" + cx);
                    return new ThumbResult { Png = cached, CachePath = cachePath, FromCache = true };
                }
                // A cache file that failed validation is corrupt: remove it so the fresh output
                // can be promoted (Promote never overwrites an existing file).
                if (File.Exists(cachePath)) TryDelete(cachePath);

                string cliError;
                CliCommand cli = ResolveCli(out cliError);
                if (cli == null) { Log("path: " + cliError); return null; }

                int reqCx = RequestCx(cx);
                string outTmp = Path.Combine(cacheDir, "out." + Process.GetCurrentProcess().Id + "." + Thread.CurrentThread.ManagedThreadId + "." +
                                                           Guid.NewGuid().ToString("N") + ".tmp.png");
                try
                {
                    CliRunResult run = RunCli(cli, path, outTmp, reqCx);
                    if (!run.Ok)
                    {
                        Log("path: cli failed for " + Path.GetFileName(path) + " cx=" + cx + " " + run.Detail);
                        return null;
                    }
                    byte[] png = ReadFileBounded(outTmp, MaxPngBytes);
                    if (png == null || !IsDecodablePng(png))
                    {
                        Log("path: CLI output is not a usable PNG for " + Path.GetFileName(path));
                        return null;
                    }
                    Promote(outTmp, cachePath);
                    MaybePrune(cacheDir);
                    Log("path: generated " + Path.GetFileName(path) + " cx=" + cx + " cli=" + run.ElapsedMs + "ms");
                    return new ThumbResult { Png = png, CachePath = cachePath, FromCache = false };
                }
                finally
                {
                    TryDelete(outTmp);
                }
            }
            catch (Exception ex)
            {
                Log("path: exception " + ex);
                return null;
            }
        }

        // ---------------- thumbnail generation: stream based (IInitializeWithStream) -------

        public static ThumbResult GetStreamThumb(ThumbnailProvider owner, uint cx)
        {
            string inputTmp = null;
            try
            {
                byte[] data = owner.GetStreamBytes();
                if (data == null)
                {
                    Log("stream: no bytes (" + (owner.GetStreamReadError() ?? "unknown") + ")");
                    return null;
                }
                string ext = SniffExtension(data);
                if (ext == null)
                {
                    Log("stream: unsupported content (" + data.Length + " bytes)");
                    return null;
                }
                string contentHash = owner.GetStreamHash();
                if (contentHash == null) { Log("stream: hash failed"); return null; }

                string cacheDir = EnsureCacheDir();
                if (cacheDir == null) return null;
                string cachePath = Path.Combine(cacheDir, contentHash + "-" + cx.ToString(CultureInfo.InvariantCulture) + ".png");
                byte[] cached = TryReadCache(cachePath);
                if (cached != null)
                {
                    Log("stream: cache hit content=" + contentHash.Substring(0, 12) + " ext=" + ext + " cx=" + cx);
                    return new ThumbResult { Png = cached, CachePath = cachePath, FromCache = true };
                }
                if (File.Exists(cachePath)) TryDelete(cachePath);

                string cliError;
                CliCommand cli = ResolveCli(out cliError);
                if (cli == null) { Log("stream: " + cliError); return null; }

                int reqCx = RequestCx(cx);
                inputTmp = Path.Combine(cacheDir, "in." + Process.GetCurrentProcess().Id + "." + Thread.CurrentThread.ManagedThreadId + "." +
                                                   Guid.NewGuid().ToString("N") + ".tmp" + ext);
                string outTmp = Path.Combine(cacheDir, "out." + Process.GetCurrentProcess().Id + "." + Thread.CurrentThread.ManagedThreadId + "." +
                                                           Guid.NewGuid().ToString("N") + ".tmp.png");
                try
                {
                    File.WriteAllBytes(inputTmp, data);
                    CliRunResult run = RunCli(cli, inputTmp, outTmp, reqCx);
                    if (!run.Ok)
                    {
                        Log("stream: cli failed content=" + contentHash.Substring(0, 12) + " ext=" + ext + " cx=" + cx + " " + run.Detail);
                        return null;
                    }
                    byte[] png = ReadFileBounded(outTmp, MaxPngBytes);
                    if (png == null || !IsDecodablePng(png))
                    {
                        Log("stream: CLI output is not a usable PNG for content=" + contentHash.Substring(0, 12));
                        return null;
                    }
                    Promote(outTmp, cachePath);
                    MaybePrune(cacheDir);
                    Log("stream: generated content=" + contentHash.Substring(0, 12) + " ext=" + ext + " cx=" + cx + " cli=" + run.ElapsedMs + "ms");
                    return new ThumbResult { Png = png, CachePath = cachePath, FromCache = false };
                }
                finally
                {
                    TryDelete(inputTmp);
                    TryDelete(outTmp);
                }
            }
            catch (Exception ex)
            {
                Log("stream: exception " + ex);
                return null;
            }
            finally
            {
                TryDelete(inputTmp);
            }
        }

        // .ai files that XingTu can render are PDF compatible, so PDF is the only document
        // signature we need to recognise. PSD files start with "8BPS".
        internal static string SniffExtension(byte[] data)
        {
            if (data == null) return null;
            if (data.Length >= 4 && data[0] == 0x38 && data[1] == 0x42 && data[2] == 0x50 && data[3] == 0x53) return ".psd";
            int limit = Math.Min(data.Length - 5, 1024);
            for (int i = 0; i <= limit; i++)
            {
                if (data[i] == (byte)'%' && data[i + 1] == (byte)'P' && data[i + 2] == (byte)'D' && data[i + 3] == (byte)'F' && data[i + 4] == (byte)'-')
                    return ".pdf";
            }
            return null;
        }

        // ---------------- IStream -> byte[] ----------------

        public static byte[] ReadStreamAll(IStream stream, long maxBytes, out string error)
        {
            error = null;
            const int chunk = 1024 * 1024;
            IntPtr buffer = IntPtr.Zero;
            try
            {
                buffer = Marshal.AllocHGlobal(chunk);
                using (MemoryStream ms = new MemoryStream())
                {
                    while (true)
                    {
                        int got;
                        int hr = stream.Read(buffer, chunk, out got);
                        // S_FALSE (1) is a normal success code for IStream::Read: it means the
                        // read reached the end of the stream and returned fewer bytes.
                        if (hr != 0 && hr != 1) { error = "IStream.Read hr=0x" + hr.ToString("X8"); return null; }
                        if (got <= 0) break;
                        if (got > chunk) got = chunk;
                        if (ms.Length + got > maxBytes)
                        {
                            error = "stream is larger than " + (maxBytes / (1024 * 1024)) + " MiB";
                            return null;
                        }
                        byte[] tmp = new byte[got];
                        Marshal.Copy(buffer, tmp, 0, got);
                        ms.Write(tmp, 0, got);
                    }
                    return ms.ToArray();
                }
            }
            catch (Exception ex)
            {
                error = ex.Message;
                return null;
            }
            finally
            {
                if (buffer != IntPtr.Zero) { try { Marshal.FreeHGlobal(buffer); } catch { } }
            }
        }

        // ---------------- PNG -> HBITMAP (top-down, 32bpp, premultiplied BGRA) --------------

        [StructLayout(LayoutKind.Sequential)]
        internal struct BITMAPINFOHEADER
        {
            public uint biSize;
            public int biWidth;
            public int biHeight;
            public ushort biPlanes;
            public ushort biBitCount;
            public uint biCompression;
            public uint biSizeImage;
            public int biXPelsPerMeter;
            public int biYPelsPerMeter;
            public uint biClrUsed;
            public uint biClrImportant;
        }

        [DllImport("gdi32.dll", SetLastError = true)]
        private static extern IntPtr CreateDIBSection(IntPtr hdc, ref BITMAPINFOHEADER pbmi, uint iUsage, out IntPtr ppvBits, IntPtr hSection, uint dwOffset);

        [DllImport("gdi32.dll", SetLastError = true)]
        public static extern bool DeleteObject(IntPtr hObject);

        public static IntPtr BuildHBitmap(byte[] png, uint cx)
        {
            try
            {
                using (MemoryStream ms = new MemoryStream(png, false))
                using (Bitmap src = new Bitmap(ms))
                {
                    int sw = src.Width;
                    int sh = src.Height;
                    if (sw <= 0 || sh <= 0) return IntPtr.Zero;

                    int maxSide = (int)Math.Min(cx, (uint)MaxSideLimit);
                    if (maxSide < 1) maxSide = 1;
                    double scale = Math.Min(1.0, (double)maxSide / (double)Math.Max(sw, sh));
                    int tw = (int)Math.Round(sw * scale);
                    int th = (int)Math.Round(sh * scale);
                    if (tw < 1) tw = 1;
                    if (th < 1) th = 1;
                    if (tw > maxSide) tw = maxSide;
                    if (th > maxSide) th = maxSide;

                    using (Bitmap pargb = new Bitmap(tw, th, PixelFormat.Format32bppPArgb))
                    {
                        using (Graphics g = Graphics.FromImage(pargb))
                        {
                            g.Clear(Color.Transparent);
                            g.CompositingMode = CompositingMode.SourceOver;
                            g.CompositingQuality = CompositingQuality.HighQuality;
                            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                            g.SmoothingMode = SmoothingMode.HighQuality;
                            g.DrawImage(src, new Rectangle(0, 0, tw, th), 0, 0, sw, sh, GraphicsUnit.Pixel);
                        }
                        return PArgbToDib(pargb);
                    }
                }
            }
            catch (Exception ex)
            {
                Log("bitmap: decode/convert exception: " + ex);
                return IntPtr.Zero;
            }
        }

        private static IntPtr PArgbToDib(Bitmap bmp)
        {
            int w = bmp.Width;
            int h = bmp.Height;
            BitmapData data = null;
            try
            {
                data = bmp.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.ReadOnly, PixelFormat.Format32bppPArgb);
                int stride = Math.Abs(data.Stride);
                byte[] pixels = new byte[w * 4 * h];
                long scan0 = data.Scan0.ToInt64();
                for (int y = 0; y < h; y++)
                {
                    int srcRow = data.Stride >= 0 ? y : (h - 1 - y);
                    Marshal.Copy(new IntPtr(scan0 + (long)srcRow * stride), pixels, y * w * 4, w * 4);
                }

                BITMAPINFOHEADER bi = new BITMAPINFOHEADER();
                bi.biSize = (uint)Marshal.SizeOf(typeof(BITMAPINFOHEADER));
                bi.biWidth = w;
                bi.biHeight = -h; // top-down DIB
                bi.biPlanes = 1;
                bi.biBitCount = 32;
                bi.biCompression = 0; // BI_RGB
                IntPtr bits;
                IntPtr hbm = CreateDIBSection(IntPtr.Zero, ref bi, 0, out bits, IntPtr.Zero, 0);
                if (hbm == IntPtr.Zero || bits == IntPtr.Zero)
                {
                    Log("bitmap: CreateDIBSection failed err=" + Marshal.GetLastWin32Error());
                    if (hbm != IntPtr.Zero) DeleteObject(hbm);
                    return IntPtr.Zero;
                }
                try
                {
                    Marshal.Copy(pixels, 0, bits, pixels.Length);
                }
                catch
                {
                    DeleteObject(hbm);
                    throw;
                }
                return hbm;
            }
            catch (Exception ex)
            {
                Log("bitmap: PArgbToDib exception: " + ex);
                return IntPtr.Zero;
            }
            finally
            {
                if (data != null) { try { bmp.UnlockBits(data); } catch { } }
            }
        }

        // ---------------- job object: kill the whole CLI process tree on timeout -----------

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_BASIC_LIMIT_INFORMATION
        {
            public long PerProcessUserTimeLimit;
            public long PerJobUserTimeLimit;
            public uint LimitFlags;
            public UIntPtr MinimumWorkingSetSize;
            public UIntPtr MaximumWorkingSetSize;
            public uint ActiveProcessLimit;
            public UIntPtr Affinity;
            public uint PriorityClass;
            public uint SchedulingClass;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct IO_COUNTERS
        {
            public ulong ReadOperationCount;
            public ulong WriteOperationCount;
            public ulong OtherOperationCount;
            public ulong ReadTransferCount;
            public ulong WriteTransferCount;
            public ulong OtherTransferCount;
        }

        [StructLayout(LayoutKind.Sequential)]
        private struct JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        {
            public JOBOBJECT_BASIC_LIMIT_INFORMATION BasicLimitInformation;
            public IO_COUNTERS IoInfo;
            public UIntPtr ProcessMemoryLimit;
            public UIntPtr JobMemoryLimit;
            public UIntPtr PeakProcessMemoryUsed;
            public UIntPtr PeakJobMemoryUsed;
        }

        [DllImport("kernel32.dll", CharSet = CharSet.Unicode, SetLastError = true, EntryPoint = "CreateJobObjectW")]
        private static extern IntPtr CreateJobObject(IntPtr lpJobAttributes, string lpName);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool SetInformationJobObject(IntPtr hJob, int infoClass, IntPtr lpJobObjectInfo, uint cbJobObjectInfoLength);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool AssignProcessToJobObject(IntPtr hJob, IntPtr hProcess);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool TerminateJobObject(IntPtr hJob, uint uExitCode);

        [DllImport("kernel32.dll", SetLastError = true)]
        private static extern bool CloseHandle(IntPtr hObject);

        private const uint JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000;
        private const int JobObjectExtendedLimitInformation = 9;

        private static IntPtr CreateKillOnCloseJob()
        {
            IntPtr job = CreateJobObject(IntPtr.Zero, null);
            if (job == IntPtr.Zero) return IntPtr.Zero;
            IntPtr ptr = IntPtr.Zero;
            try
            {
                JOBOBJECT_EXTENDED_LIMIT_INFORMATION info = new JOBOBJECT_EXTENDED_LIMIT_INFORMATION();
                info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
                int len = Marshal.SizeOf(typeof(JOBOBJECT_EXTENDED_LIMIT_INFORMATION));
                ptr = Marshal.AllocHGlobal(len);
                Marshal.StructureToPtr(info, ptr, false);
                if (!SetInformationJobObject(job, JobObjectExtendedLimitInformation, ptr, (uint)len))
                {
                    CloseHandle(job);
                    return IntPtr.Zero;
                }
                return job;
            }
            catch
            {
                if (job != IntPtr.Zero) { try { CloseHandle(job); } catch { } }
                return IntPtr.Zero;
            }
            finally
            {
                if (ptr != IntPtr.Zero) { try { Marshal.FreeHGlobal(ptr); } catch { } }
            }
        }
    }
}

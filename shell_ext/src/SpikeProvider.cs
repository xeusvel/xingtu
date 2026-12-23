// Feasibility spike only. Replaced by the real provider once COM activation is proven.
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Reflection;

[assembly: AssemblyTitle("XingTu Shell Extension (spike)")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

namespace XingTu.ShellExt.Spike
{
    [ComImport, Guid("43826d1e-e718-42ee-bc55-a1e261c37bfe"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IShellItem
    {
        [PreserveSig] int BindToHandler(IntPtr pbc, ref Guid bhid, ref Guid riid, out IntPtr ppv);
        [PreserveSig] int GetParent(out IShellItem ppsi);
        [PreserveSig] int GetDisplayName(uint sigdnName, out IntPtr ppszName);
        [PreserveSig] int GetAttributes(uint sfgaoMask, out uint psfgaoAttribs);
        [PreserveSig] int Compare(IShellItem psi, uint hint, out int piOrder);
    }

    [ComImport, Guid("7f73be3f-fb79-493c-a6c7-7ee14e245841"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IInitializeWithItem
    {
        [PreserveSig] int Initialize(IShellItem psi, uint grfMode);
    }

    [ComImport, Guid("e357fccd-a995-4576-b01f-234630154e96"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IThumbnailProvider
    {
        [PreserveSig] int GetThumbnail(uint cx, out IntPtr phbmp, out int pdwAlpha);
    }

    [Guid("B1C9AB4F-7953-4015-B99B-93FAF7654C5E")]
    [ComVisible(true)]
    [ClassInterface(ClassInterfaceType.None)]
    public sealed class ThumbnailProvider : IThumbnailProvider, IInitializeWithItem
    {
        private string _path;

        public int Initialize(IShellItem psi, uint grfMode)
        {
            try
            {
                if (psi == null) { Log("init: null item"); return unchecked((int)0x80070057); }
                IntPtr psz;
                int hr = psi.GetDisplayName(0x80058000u, out psz);
                if (hr != 0 || psz == IntPtr.Zero) { Log("init: GetDisplayName hr=0x" + hr.ToString("X8")); return unchecked((int)0x80004005); }
                try { _path = Marshal.PtrToStringUni(psz); }
                finally { Marshal.FreeCoTaskMem(psz); }
                Log("init: " + _path);
                return 0;
            }
            catch (Exception ex)
            {
                Log("init exception: " + ex);
                return unchecked((int)0x80004005);
            }
        }

        public int GetThumbnail(uint cx, out IntPtr phbmp, out int pdwAlpha)
        {
            phbmp = IntPtr.Zero;
            pdwAlpha = 0;
            try
            {
                Log("get: path=" + _path + " cx=" + cx);
                using (Bitmap bmp = new Bitmap(64, 64, PixelFormat.Format32bppPArgb))
                {
                    using (Graphics g = Graphics.FromImage(bmp))
                    {
                        g.Clear(Color.FromArgb(255, 23, 122, 103));
                        using (Brush b = new SolidBrush(Color.FromArgb(255, 255, 80, 160))) { g.FillRectangle(b, 8, 8, 48, 48); }
                    }
                    phbmp = bmp.GetHbitmap(Color.FromArgb(0, 0, 0, 0));
                    pdwAlpha = 2;
                    Log("get: spike bitmap ok");
                    return 0;
                }
            }
            catch (Exception ex)
            {
                Log("get exception: " + ex);
                phbmp = IntPtr.Zero;
                pdwAlpha = 0;
                return unchecked((int)0x80004005);
            }
        }

        private static void Log(string line)
        {
            try
            {
                string dir = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "XingTu");
                Directory.CreateDirectory(dir);
                File.AppendAllText(Path.Combine(dir, "shell_ext_spike.log"),
                    DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + " pid=" + System.Diagnostics.Process.GetCurrentProcess().Id + " " + line + "\r\n", Encoding.UTF8);
            }
            catch { }
        }
    }
}

// Shell/COM probe used to verify the XingTu thumbnail handler without Explorer's UI.
// Build: csc /platform:anycpu /out:bin\XingTu.ShellProbe.exe src\ShellProbe.cs
//
// Modes:
//   com <clsid>                     activate the COM class by CLSID, print its .NET type
//   item <clsid> <file> <cx> <png>  activate class, call IInitializeWithItem + GetThumbnail
//   shell <file> <cx> <png>         IShellItemImageFactory.GetImage (what Explorer's views use)
//   assoc <file>                    print registry-resolved thumbnail handler candidates
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;

namespace XingTu.ShellProbe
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

    [StructLayout(LayoutKind.Sequential)]
    public struct NativeSize
    {
        public int cx;
        public int cy;
        public NativeSize(int w, int h) { cx = w; cy = h; }
    }

    [ComImport, Guid("bcc18b79-ba16-442f-80c4-8a59c30c463b"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    public interface IShellItemImageFactory
    {
        [PreserveSig] int GetImage(NativeSize size, int flags, out IntPtr phbm);
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct BITMAP
    {
        public int bmType;
        public int bmWidth;
        public int bmHeight;
        public int bmWidthBytes;
        public ushort bmPlanes;
        public ushort bmBitsPixel;
        public IntPtr bmBits;
    }

    [StructLayout(LayoutKind.Sequential)]
    public struct BITMAPINFOHEADER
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

    public static class Native
    {
        [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
        public static extern void SHCreateItemFromParsingName(string path, IntPtr pbc, ref Guid riid,
            [MarshalAs(UnmanagedType.Interface)] out IShellItem item);

        [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
        public static extern void SHCreateItemFromParsingName(string path, IntPtr pbc, ref Guid riid,
            [MarshalAs(UnmanagedType.Interface)] out IShellItemImageFactory factory);

        [DllImport("gdi32.dll")]
        public static extern int GetObject(IntPtr hgdiobj, int cbBuffer, out BITMAP lpvObject);

        [DllImport("gdi32.dll")]
        public static extern int GetDIBits(IntPtr hdc, IntPtr hbm, uint start, uint cLines, byte[] lpvBits,
            ref BITMAPINFOHEADER lpbmi, uint usage);

        [DllImport("gdi32.dll")]
        public static extern bool DeleteObject(IntPtr hObject);

        [DllImport("user32.dll")]
        public static extern IntPtr GetDC(IntPtr hwnd);

        [DllImport("user32.dll")]
        public static extern int ReleaseDC(IntPtr hwnd, IntPtr hdc);
    }

    public static class Program
    {
        private const int SIIGBF_THUMBNAILONLY = 0x8;

        public static int Main(string[] args)
        {
            try
            {
                if (args.Length == 0) { Usage(); return 2; }
                switch (args[0].ToLowerInvariant())
                {
                    case "com": return Com(args);
                    case "item": return Item(args);
                    case "shell": return Shell(args);
                    case "assoc": return Assoc(args);
                    default: Usage(); return 2;
                }
            }
            catch (Exception ex)
            {
                Console.WriteLine("ERROR " + ex.GetType().Name + ": " + ex.Message);
                Console.WriteLine(ex.ToString());
                return 1;
            }
        }

        private static void Usage()
        {
            Console.WriteLine("usage: com <clsid> | item <clsid> <file> <cx> <out.png> | shell <file> <cx> <out.png> [flags] | assoc <file>");
        }

        private static int Com(string[] args)
        {
            if (args.Length < 2) { Usage(); return 2; }
            Type t = Type.GetTypeFromCLSID(new Guid(args[1]));
            object o = Activator.CreateInstance(t);
            Console.WriteLine("ACTIVATED " + o.GetType().FullName + " assembly=" + o.GetType().Assembly.FullName);
            Marshal.FinalReleaseComObject(o);
            return 0;
        }

        private static int Item(string[] args)
        {
            if (args.Length < 5) { Usage(); return 2; }
            Guid clsid = new Guid(args[1]);
            string file = Path.GetFullPath(args[2]);
            uint cx = uint.Parse(args[3]);
            string outPng = Path.GetFullPath(args[4]);

            Guid iid = typeof(IShellItem).GUID;
            IShellItem item;
            Native.SHCreateItemFromParsingName(file, IntPtr.Zero, ref iid, out item);

            Type t = Type.GetTypeFromCLSID(clsid);
            object comObj = Activator.CreateInstance(t);
            IInitializeWithItem init = (IInitializeWithItem)comObj;
            int hrInit = init.Initialize(item, 0);
            Console.WriteLine("INIT hr=0x" + hrInit.ToString("X8"));
            if (hrInit != 0) return 1;

            IThumbnailProvider provider = (IThumbnailProvider)comObj;
            IntPtr hbm;
            int alpha;
            int hr = provider.GetThumbnail(cx, out hbm, out alpha);
            Console.WriteLine("GETTHUMBNAIL hr=0x" + hr.ToString("X8") + " alpha=" + alpha + " hbm=" + hbm);
            if (hr != 0) return 1;
            if (hbm == IntPtr.Zero) { Console.WriteLine("ERROR null HBITMAP"); return 1; }
            try { SaveHBitmap(hbm, outPng); }
            finally { Native.DeleteObject(hbm); }
            return 0;
        }

        private static int Shell(string[] args)
        {
            if (args.Length < 4) { Usage(); return 2; }
            string file = Path.GetFullPath(args[1]);
            int cx = int.Parse(args[2]);
            string outPng = Path.GetFullPath(args[3]);
            int flags = SIIGBF_THUMBNAILONLY;
            if (args.Length >= 5)
            {
                string a = args[4].ToLowerInvariant();
                if (a == "icon") flags = 0;
                else if (a == "bigger") flags = SIIGBF_THUMBNAILONLY | 0x1;
                else if (a == "cacheonly") flags = SIIGBF_THUMBNAILONLY | 0x10;
                else if (a == "memoryonly") flags = SIIGBF_THUMBNAILONLY | 0x2;
            }
            Console.WriteLine("SHELL file=" + file + " cx=" + cx + " flags=0x" + flags.ToString("X"));
            Guid iid = typeof(IShellItemImageFactory).GUID;
            IShellItemImageFactory factory;
            Native.SHCreateItemFromParsingName(file, IntPtr.Zero, ref iid, out factory);
            IntPtr hbm;
            int hr = factory.GetImage(new NativeSize(cx, cx), flags, out hbm);
            Console.WriteLine("GETIMAGE hr=0x" + hr.ToString("X8") + " hbm=" + hbm);
            if (hr != 0) return 1;
            if (hbm == IntPtr.Zero) { Console.WriteLine("ERROR null HBITMAP"); return 1; }
            try { SaveHBitmap(hbm, outPng); }
            finally { Native.DeleteObject(hbm); }
            return 0;
        }

        private static int Assoc(string[] args)
        {
            if (args.Length < 2) { Usage(); return 2; }
            string file = Path.GetFullPath(args[1]);
            string ext = Path.GetExtension(file).ToLowerInvariant();
            Guid iid = typeof(IShellItem).GUID;
            IShellItem item;
            Native.SHCreateItemFromParsingName(file, IntPtr.Zero, ref iid, out item);
            IntPtr psz;
            int hr = item.GetDisplayName(0x80058000u, out psz);
            if (hr == 0 && psz != IntPtr.Zero)
            {
                Console.WriteLine("PATH " + Marshal.PtrToStringUni(psz));
                Marshal.FreeCoTaskMem(psz);
            }
            const string THUMB = "{e357fccd-a995-4576-b01f-234630154e96}";
            Console.WriteLine("EXT " + ext);
            Console.WriteLine("HKCU .ext ShellEx thumb = " + ReadHkcu("Software\\Classes\\" + ext + "\\ShellEx\\" + THUMB));
            Console.WriteLine("HKCR .ext ShellEx thumb = " + ReadHkcr(ext + "\\ShellEx\\" + THUMB));
            return 0;
        }

        private static string ReadHkcu(string subkey)
        {
            try
            {
                using (Microsoft.Win32.RegistryKey k = Microsoft.Win32.Registry.CurrentUser.OpenSubKey(subkey))
                {
                    if (k == null) return "(missing)";
                    object v = k.GetValue(null);
                    return v == null ? "(no default)" : v.ToString();
                }
            }
            catch (Exception ex) { return "(error " + ex.Message + ")"; }
        }

        private static string ReadHkcr(string subkey)
        {
            try
            {
                using (Microsoft.Win32.RegistryKey k = Microsoft.Win32.Registry.ClassesRoot.OpenSubKey(subkey))
                {
                    if (k == null) return "(missing)";
                    object v = k.GetValue(null);
                    return v == null ? "(no default)" : v.ToString();
                }
            }
            catch (Exception ex) { return "(error " + ex.Message + ")"; }
        }

        // Read an HBITMAP back as top-down BGRA bytes and save both PNG and .bgra for inspection.
        private static void SaveHBitmap(IntPtr hbm, string outPng)
        {
            BITMAP bm;
            if (Native.GetObject(hbm, Marshal.SizeOf(typeof(BITMAP)), out bm) == 0)
                throw new InvalidOperationException("GetObject failed");
            int w = bm.bmWidth;
            int h = Math.Abs(bm.bmHeight);
            if (w <= 0 || h <= 0) throw new InvalidOperationException("empty HBITMAP " + w + "x" + h);
            BITMAPINFOHEADER bi = new BITMAPINFOHEADER();
            bi.biSize = (uint)Marshal.SizeOf(typeof(BITMAPINFOHEADER));
            bi.biWidth = w;
            bi.biHeight = h; // positive: GetDIBits returns bottom-up rows
            bi.biPlanes = 1;
            bi.biBitCount = 32;
            bi.biCompression = 0;
            byte[] buf = new byte[w * h * 4];
            IntPtr hdc = Native.GetDC(IntPtr.Zero);
            int lines;
            try { lines = Native.GetDIBits(hdc, hbm, 0, (uint)h, buf, ref bi, 0); }
            finally { Native.ReleaseDC(IntPtr.Zero, hdc); }
            if (lines != h) throw new InvalidOperationException("GetDIBits returned " + lines + " of " + h);

            byte[] topDown = new byte[buf.Length];
            int stride = w * 4;
            for (int y = 0; y < h; y++)
                Buffer.BlockCopy(buf, (h - 1 - y) * stride, topDown, y * stride, stride);

            Directory.CreateDirectory(Path.GetDirectoryName(outPng));
            File.WriteAllBytes(outPng + ".bgra", topDown);
            using (Bitmap bmp = new Bitmap(w, h, PixelFormat.Format32bppArgb))
            using (MemoryStream ms = new MemoryStream())
            {
                BitmapData data = bmp.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.WriteOnly, PixelFormat.Format32bppArgb);
                try
                {
                    for (int y = 0; y < h; y++)
                        Marshal.Copy(topDown, y * stride, new IntPtr(data.Scan0.ToInt64() + (long)y * data.Stride), stride);
                }
                finally { bmp.UnlockBits(data); }
                bmp.Save(outPng, ImageFormat.Png);
                Console.WriteLine("IMG " + w + " " + h + " bpp=" + bm.bmBitsPixel);
                PrintPixel(topDown, w, h, 0, 0);
                PrintPixel(topDown, w, h, w / 2, h / 2);
                PrintPixel(topDown, w, h, w - 1, h - 1);
            }
        }

        private static void PrintPixel(byte[] topDown, int w, int h, int x, int y)
        {
            int i = (y * w + x) * 4;
            Console.WriteLine("PIXEL x=" + x + " y=" + y + " bgra=" + topDown[i] + "," + topDown[i + 1] + "," + topDown[i + 2] + "," + topDown[i + 3]);
        }
    }
}

// Direct (registry-free) test harness for XingTu.ShellExt.ThumbnailProvider.
// It references the provider DLL as an assembly and calls the COM interfaces in-process,
// exercising the same entry points Explorer uses, without registering anything.
//
// Build: csc /platform:anycpu /out:bin\XingTu.DirectProbe.exe /r:bin\XingTu.ShellExt.dll /r:System.Drawing.dll src\DirectProbe.cs
// Usage:
//   XingTu.DirectProbe.exe stream <file> <cx> <out.png>   IInitializeWithStream (what Win11 Explorer does)
//   XingTu.DirectProbe.exe item   <file> <cx> <out.png>   IInitializeWithItem   (in-process callers)
//   XingTu.DirectProbe.exe file   <file> <cx> <out.png>   IInitializeWithFile   (in-process callers)
using System;
using System.Drawing;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;
using XingTu.ShellExt;

namespace XingTu.ShellExt.Tools
{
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

    public static class DirectProbe
    {
        [DllImport("shlwapi.dll", CharSet = CharSet.Unicode)]
        private static extern int SHCreateStreamOnFileEx(string pszFile, uint grfMode, uint dwAttributes, bool fCreate, IntPtr pstmTemplate, out IStream ppstm);

        [DllImport("shell32.dll", CharSet = CharSet.Unicode, PreserveSig = false)]
        private static extern void SHCreateItemFromParsingName(string path, IntPtr pbc, ref Guid riid,
            [MarshalAs(UnmanagedType.Interface)] out IShellItem item);

        [DllImport("gdi32.dll")]
        private static extern int GetObject(IntPtr hgdiobj, int cbBuffer, out BITMAP lpvObject);

        [DllImport("gdi32.dll")]
        private static extern int GetDIBits(IntPtr hdc, IntPtr hbm, uint start, uint cLines, byte[] lpvBits,
            ref BITMAPINFOHEADER lpbmi, uint usage);

        [DllImport("gdi32.dll")]
        private static extern bool DeleteObject(IntPtr hObject);

        [DllImport("user32.dll")]
        private static extern IntPtr GetDC(IntPtr hwnd);

        [DllImport("user32.dll")]
        private static extern int ReleaseDC(IntPtr hwnd, IntPtr hdc);

        public static int Main(string[] args)
        {
            try
            {
                if (args.Length < 4)
                {
                    Console.WriteLine("usage: stream|item|file <file> <cx> <out.png>");
                    return 2;
                }
                string mode = args[0].ToLowerInvariant();
                string file = Path.GetFullPath(args[1]);
                uint cx = uint.Parse(args[2]);
                string outPng = Path.GetFullPath(args[3]);

                ThumbnailProvider provider = new ThumbnailProvider();
                int hrInit;
                if (mode == "stream")
                {
                    IStream stream;
                    int hrCreate = SHCreateStreamOnFileEx(file, 0x40u, 0, false, IntPtr.Zero, out stream); // STGM_READ | STGM_SHARE_DENY_NONE
                    if (hrCreate != 0 || stream == null)
                    {
                        Console.WriteLine("STREAM hr=0x" + hrCreate.ToString("X8"));
                        return 1;
                    }
                    hrInit = ((IInitializeWithStream)provider).Initialize(stream, 0);
                }
                else if (mode == "item")
                {
                    Guid iid = typeof(IShellItem).GUID;
                    IShellItem item;
                    SHCreateItemFromParsingName(file, IntPtr.Zero, ref iid, out item);
                    hrInit = ((IInitializeWithItem)provider).Initialize(item, 0);
                }
                else if (mode == "file")
                {
                    hrInit = ((IInitializeWithFile)provider).Initialize(file, 0);
                }
                else
                {
                    Console.WriteLine("unknown mode " + mode);
                    return 2;
                }
                Console.WriteLine("INIT hr=0x" + hrInit.ToString("X8"));
                if (hrInit != 0) return 1;

                IntPtr hbm;
                int alpha;
                int hr = ((IThumbnailProvider)provider).GetThumbnail(cx, out hbm, out alpha);
                Console.WriteLine("GETTHUMBNAIL hr=0x" + hr.ToString("X8") + " alpha=" + alpha + " hbm=" + hbm);
                if (hr != 0 || hbm == IntPtr.Zero)
                {
                    if (hbm != IntPtr.Zero) DeleteObject(hbm);
                    return 1;
                }
                try { SaveHBitmap(hbm, outPng); }
                finally { DeleteObject(hbm); }
                return 0;
            }
            catch (Exception ex)
            {
                Console.WriteLine("ERROR " + ex.GetType().Name + ": " + ex.Message);
                Console.WriteLine(ex.ToString());
                return 1;
            }
        }

        private static void SaveHBitmap(IntPtr hbm, string outPng)
        {
            BITMAP bm;
            if (GetObject(hbm, Marshal.SizeOf(typeof(BITMAP)), out bm) == 0)
                throw new InvalidOperationException("GetObject failed");
            int w = bm.bmWidth;
            int h = Math.Abs(bm.bmHeight);
            if (w <= 0 || h <= 0) throw new InvalidOperationException("empty HBITMAP " + w + "x" + h);
            BITMAPINFOHEADER bi = new BITMAPINFOHEADER();
            bi.biSize = (uint)Marshal.SizeOf(typeof(BITMAPINFOHEADER));
            bi.biWidth = w;
            bi.biHeight = h;
            bi.biPlanes = 1;
            bi.biBitCount = 32;
            bi.biCompression = 0;
            byte[] buf = new byte[w * h * 4];
            IntPtr hdc = GetDC(IntPtr.Zero);
            int lines;
            try { lines = GetDIBits(hdc, hbm, 0, (uint)h, buf, ref bi, 0); }
            finally { ReleaseDC(IntPtr.Zero, hdc); }
            if (lines != h) throw new InvalidOperationException("GetDIBits returned " + lines + " of " + h);

            byte[] topDown = new byte[buf.Length];
            int stride = w * 4;
            for (int y = 0; y < h; y++)
                Buffer.BlockCopy(buf, (h - 1 - y) * stride, topDown, y * stride, stride);

            string dir = Path.GetDirectoryName(outPng);
            if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);
            File.WriteAllBytes(outPng + ".bgra", topDown);
            using (Bitmap bmp = new Bitmap(w, h, PixelFormat.Format32bppArgb))
            {
                BitmapData data = bmp.LockBits(new Rectangle(0, 0, w, h), ImageLockMode.WriteOnly, PixelFormat.Format32bppArgb);
                try
                {
                    for (int y = 0; y < h; y++)
                        Marshal.Copy(topDown, y * stride, new IntPtr(data.Scan0.ToInt64() + (long)y * data.Stride), stride);
                }
                finally { bmp.UnlockBits(data); }
                bmp.Save(outPng, ImageFormat.Png);
            }
            Console.WriteLine("IMG " + w + " " + h + " bpp=" + bm.bmBitsPixel);
            PrintPixel(topDown, w, h, 0, 0);
            PrintPixel(topDown, w, h, w / 2, h / 2);
            PrintPixel(topDown, w, h, w - 1, h - 1);
        }

        private static void PrintPixel(byte[] topDown, int w, int h, int x, int y)
        {
            int i = (y * w + x) * 4;
            Console.WriteLine("PIXEL x=" + x + " y=" + y + " bgra=" + topDown[i] + "," + topDown[i + 1] + "," + topDown[i + 2] + "," + topDown[i + 3]);
        }
    }
}

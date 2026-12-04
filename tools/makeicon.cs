// 把一张 PNG 压成多尺寸 .ico（16/32/48/64/128/256，32bpp DIB 条目）。
// 由 tools\build-icon.ps1 调用，不手工运行：
//   csc /target:exe /out:makeicon.exe makeicon.cs /r:System.Drawing.dll
//
// 用 DIB 而不是 PNG 条目，是因为 csc 的 /win32icon 对 PNG 压缩的 ico 支持不稳。
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.IO;
using System.Runtime.InteropServices;

class MakeIcon
{
    static int Main(string[] args)
    {
        if (args.Length < 2)
        {
            Console.Error.WriteLine("usage: makeicon.exe <in.png> <out.ico>");
            return 2;
        }
        string src = args[0], dst = args[1];
        int[] sizes = new int[] { 16, 32, 48, 64, 128, 256 };

        var entries = new List<byte[]>();
        using (var img = Image.FromFile(src))
        {
            foreach (int size in sizes) entries.Add(RenderDib(img, size));
        }

        using (var fs = new FileStream(dst, FileMode.Create, FileAccess.Write))
        using (var bw = new BinaryWriter(fs))
        {
            bw.Write((ushort)0);            // reserved
            bw.Write((ushort)1);            // type = icon
            bw.Write((ushort)entries.Count);
            int offset = 6 + 16 * entries.Count;
            for (int i = 0; i < entries.Count; i++)
            {
                int size = sizes[i];
                bw.Write((byte)(size >= 256 ? 0 : size));   // width
                bw.Write((byte)(size >= 256 ? 0 : size));   // height
                bw.Write((byte)0);                          // palette
                bw.Write((byte)0);                          // reserved
                bw.Write((ushort)1);                        // planes
                bw.Write((ushort)32);                       // bpp
                bw.Write((uint)entries[i].Length);
                bw.Write((uint)offset);
                offset += entries[i].Length;
            }
            foreach (var entry in entries) bw.Write(entry);
        }
        Console.WriteLine("wrote " + dst + " (" + entries.Count + " sizes)");
        return 0;
    }

    static byte[] RenderDib(Image img, int size)
    {
        using (var bmp = new Bitmap(size, size, PixelFormat.Format32bppArgb))
        using (var g = Graphics.FromImage(bmp))
        {
            g.Clear(Color.Transparent);
            g.InterpolationMode = InterpolationMode.HighQualityBicubic;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.SmoothingMode = SmoothingMode.HighQuality;
            g.CompositingQuality = CompositingQuality.HighQuality;
            double scale = Math.Min((double)size / img.Width, (double)size / img.Height);
            int w = Math.Max(1, (int)Math.Round(img.Width * scale));
            int h = Math.Max(1, (int)Math.Round(img.Height * scale));
            g.DrawImage(img, new Rectangle((size - w) / 2, (size - h) / 2, w, h));
            return DibFromBitmap(bmp, size);
        }
    }

    static byte[] DibFromBitmap(Bitmap bmp, int size)
    {
        int xorLen = size * size * 4;
        int maskStride = ((size + 31) / 32) * 4;
        var data = new byte[40 + xorLen + maskStride * size];   // AND 掩码留全 0
        using (var ms = new MemoryStream(data))
        using (var bw = new BinaryWriter(ms))
        {
            bw.Write(40);                 // biSize
            bw.Write(size);               // biWidth
            bw.Write(size * 2);           // biHeight（XOR + AND）
            bw.Write((ushort)1);          // biPlanes
            bw.Write((ushort)32);         // biBitCount
            bw.Write(0);                  // biCompression = BI_RGB
            bw.Write(xorLen);             // biSizeImage
            bw.Write(0); bw.Write(0); bw.Write(0); bw.Write(0);

            var rect = new Rectangle(0, 0, size, size);
            var bd = bmp.LockBits(rect, ImageLockMode.ReadOnly, PixelFormat.Format32bppArgb);
            try
            {
                var line = new byte[size * 4];
                for (int y = size - 1; y >= 0; y--)   // DIB 自下而上
                {
                    Marshal.Copy(IntPtr.Add(bd.Scan0, y * bd.Stride), line, 0, line.Length);
                    bw.Write(line);
                }
            }
            finally { bmp.UnlockBits(bd); }
        }
        return data;
    }
}

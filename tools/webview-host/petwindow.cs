// 桌宠窗口：原生分层窗（WS_EX_LAYERED + UpdateLayeredWindow），逐像素 alpha。
//
// 为什么不用 WebView2：这台机器上 .NET Framework 没有可用的 WPF 版 WebView2 程序集
// （只有 .NET Core 的），而 WinForms 版 WebView2 的子窗口内容不参与分层窗合成 ——
// 结果就是「鱼看得见但点不着」。所以桌宠这一块不走网页，直接 GDI+ 画。
//
// 好处一次到位：
//   1. 真逐像素 alpha：边缘平滑，没有矩形蒙版那种 1 像素台阶；
//   2. 透明像素天然不接收鼠标（分层窗按 alpha 命中测试），不需要 color key、
//      也不需要 SetWindowRgn 蒙版；
//   3. 形变动画（呼吸）可以做，因为每帧重画整张位图再提交。
//
// 图片用 WIC 解码：System.Drawing 不认 WebP，但 WIC 的 Webp 解码器认；
// 必须用 BitmapCreateOptions.PreservePixelFormat，否则 alpha 会丢（角点 alpha=255）。
//
// ── 气泡字号：2026-10-26 实测出来的根因 ─────────────────────────────────────
// 这台机器物理 2560×1600、逻辑 1707×1067，即 150% 缩放。桌宠进程因为链接了
// PresentationCore（WIC 解 WebP 要用），一启动就被系统判为 SYSTEM_DPI_AWARE：
// 窗口坐标是真实物理像素（日志里的 1070,1086 正好对上 2560 宽 + 72px 任务栏）。
// 但 WinForms 的 Control.DeviceDpi 在这个上下文里仍然返回 96（离线探针与真机日志
// 都验过，见 DpiReport 打出来的 aware / DeviceDpi / GetDpiForWindow 各项），
// 于是老代码的 `DeviceDpi / 96f` 恒等于 1.0 —— 所有"按 CSS 想"的常数都被 1:1 当成
// 设备像素，在 150% 下整体变成 2/3：17 设备像素 ≈ 11.3 CSS px，比系统 UI 的
// 21 设备像素还小，这正是"字特别小、贴近了才看清"。
//
// 所以现在：尺寸一律按 CSS 像素写（照 Pal-AI-Lab/Coopanion 的
// 14.5px 字号 / 300px 最宽 / 2.5px 描边 / 10×14 内边距 / 18px 圆角 / 1.55 行高），
// 真实 DPI 走 GetDpiForWindow（退路 GetDpiForSystem → Graphics.DpiX → 96）。
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Drawing2D;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;
using System.Windows.Media.Imaging;

static class PetWindow
{
    const int WS_EX_LAYERED = 0x00080000;
    const int WS_EX_TOOLWINDOW = 0x00000080;
    const int ULW_ALPHA = 0x02;
    const byte AC_SRC_OVER = 0x00;
    const byte AC_SRC_ALPHA = 0x01;
    const int WM_MOUSEMOVE = 0x0200;
    const int WM_LBUTTONDOWN = 0x0201;
    const int WM_LBUTTONUP = 0x0202;
    const int WM_LBUTTONDBLCLK = 0x0203;
    const int WM_RBUTTONUP = 0x0205;
    const int WM_NCLBUTTONDOWN = 0x00A1;
    const int HTCAPTION = 2;
    const int LOGPIXELSX = 88;

    [StructLayout(LayoutKind.Sequential, Pack = 1)]
    struct BLENDFUNCTION
    {
        public byte BlendOp;
        public byte BlendFlags;
        public byte SourceConstantAlpha;
        public byte AlphaFormat;
    }

    [DllImport("user32.dll", SetLastError = true)]
    static extern bool UpdateLayeredWindow(
        IntPtr hwnd, IntPtr hdcDst, ref Point pptDst, ref Size psize,
        IntPtr hdcSrc, ref Point pprSrc, int crKey, ref BLENDFUNCTION pblend, int dwFlags);

    [DllImport("user32.dll")]
    static extern IntPtr GetDC(IntPtr hWnd);

    [DllImport("user32.dll")]
    static extern int ReleaseDC(IntPtr hWnd, IntPtr hDC);

    [DllImport("gdi32.dll")]
    static extern IntPtr CreateCompatibleDC(IntPtr hDC);

    [DllImport("gdi32.dll")]
    static extern bool DeleteDC(IntPtr hdc);

    [DllImport("gdi32.dll")]
    static extern int GetDeviceCaps(IntPtr hdc, int index);

    [DllImport("gdi32.dll")]
    static extern IntPtr SelectObject(IntPtr hdc, IntPtr hgdiobj);

    [DllImport("gdi32.dll")]
    static extern bool DeleteObject(IntPtr hObject);

    [DllImport("user32.dll")]
    static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, IntPtr lParam);

    [DllImport("user32.dll")]
    static extern bool ReleaseCapture();

    // DPI：GetDpiForWindow / GetDpiForSystem 是 Win10 1607+，老系统会抛异常，调用处都包了 try
    [DllImport("user32.dll")]
    static extern uint GetDpiForWindow(IntPtr hwnd);

    [DllImport("user32.dll")]
    static extern uint GetDpiForSystem();

    [DllImport("shcore.dll")]
    static extern int GetProcessDpiAwareness(IntPtr hProcess, out int value);

    // 常驻 DIB：每帧重新 GetHbitmap 会分配 ~370KB 并多一次拷贝，是掉帧主因
    const uint DIB_RGB_COLORS = 0;

    [StructLayout(LayoutKind.Sequential)]
    struct BITMAPINFOHEADER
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

    [StructLayout(LayoutKind.Sequential)]
    struct BITMAPINFO
    {
        public BITMAPINFOHEADER bmiHeader;
        public uint bmiColors;
    }

    [DllImport("gdi32.dll")]
    static extern IntPtr CreateDIBSection(
        IntPtr hdc, ref BITMAPINFO pbmi, uint usage, out IntPtr ppvBits,
        IntPtr hSection, uint offset);

    // 提高系统定时器精度（默认 ~15.6ms）：16ms 的动画定时器在默认精度下会被拖到 ~31ms
    [DllImport("winmm.dll")]
    static extern uint timeBeginPeriod(uint period);

    [DllImport("winmm.dll")]
    static extern uint timeEndPeriod(uint period);

    // DWM VSync 节拍：对齐显示器垂直同步，避免 15.6ms / 31.2ms 定时器抖动
    [DllImport("dwmapi.dll")]
    static extern int DwmFlush();

    static Action<string> Log = delegate { };

    // ── 气泡几何：全部 CSS 像素（Coopanion pet.css 的基准值），乘真实 DPI 后才是设备像素 ──
    const float FONT_CSS = 14.5f;      // font-size:calc(14.5px * var(--bubble-font,1))
    const float LINE_CSS = 1.55f;      // line-height:1.55
    const float PADX_CSS = 14f;        // padding:10px 14px
    const float PADY_CSS = 10f;
    const float MAXW_CSS = 300f;       // max-width:min(300px * var(--bubble-size,1), ...)
    const float STROKE_CSS = 2.5f;     // border:2.5px solid（深色描边，不是细线）
    const float RADIUS_CSS = 18f;      // border-radius:18px
    const float TAIL_HALF_CSS = 7f;    // 尖角底边半宽
    const float TAIL_H_CSS = 6f;       // 尖角高度
    const int MAX_LINES = 6;           // 和 Coopanion 的 .bubble.said 一样最多 6 行
    const float MARGIN_CSS = 8f;       // 卡片左右至少留这么多，描边不贴窗口边
    // 状态药丸（在想/在搜/…）：一条小药丸，住在气泡区最下面、紧贴鱼头
    const float PILL_H_CSS = 26f;
    const float PILL_GAP_CSS = 6f;
    const float PILL_FONT_CSS = 11.5f;

    /// <summary>真实缩放系数（1.0 = 96dpi）。DeviceDpi 在这台机器上恒为 96，不能用来换算。</summary>
    public static float DpiScale(IntPtr hwnd)
    {
        int dpi = 0;
        try { if (hwnd != IntPtr.Zero) { dpi = (int)GetDpiForWindow(hwnd); } }
        catch { dpi = 0; }
        if (dpi <= 0) { try { dpi = (int)GetDpiForSystem(); } catch { dpi = 0; } }
        if (dpi <= 0)
        {
            try { using (var g = Graphics.FromHwnd(IntPtr.Zero)) { dpi = (int)Math.Round(g.DpiX); } }
            catch { dpi = 0; }
        }
        if (dpi <= 0) { dpi = 96; }
        return Math.Max(1f, Math.Min(4f, dpi / 96f));
    }

    /// <summary>把 DPI 的每个来源打成一行：下次再怀疑「字号不对」先看这行。</summary>
    public static string DpiReport(IntPtr hwnd, int deviceDpi)
    {
        int aware = -1;
        try { GetProcessDpiAwareness(IntPtr.Zero, out aware); } catch { aware = -1; }
        int caps = 0;
        try
        {
            IntPtr dc = GetDC(IntPtr.Zero);
            caps = GetDeviceCaps(dc, LOGPIXELSX);
            ReleaseDC(IntPtr.Zero, dc);
        }
        catch { caps = 0; }
        uint win = 0, sys = 0;
        try { if (hwnd != IntPtr.Zero) { win = GetDpiForWindow(hwnd); } } catch { win = 0; }
        try { sys = GetDpiForSystem(); } catch { sys = 0; }
        return string.Format(
            "dpi DeviceDpi={0} GetDpiForWindow={1} GetDpiForSystem={2} GetDeviceCaps={3} aware={4} scale={5:0.00}",
            deviceDpi, win, sys, caps,
            aware == 0 ? "unaware" : aware == 1 ? "system" : aware == 2 ? "permonitor" : "?",
            DpiScale(hwnd));
    }

    /// <summary>WIC 解 WebP（保留 alpha）→ 预乘 32bpp 位图。</summary>
    static Bitmap LoadFigure(string path)
    {
        var decoder = BitmapDecoder.Create(
            new Uri(path),
            BitmapCreateOptions.PreservePixelFormat,
            BitmapCacheOption.OnLoad);
        BitmapSource frame = decoder.Frames[0];
        // Pbgra32 = 预乘 alpha，正好是 UpdateLayeredWindow 要的格式
        var converted = new FormatConvertedBitmap(
            frame, System.Windows.Media.PixelFormats.Pbgra32, null, 0);
        int width = converted.PixelWidth;
        int height = converted.PixelHeight;
        int stride = width * 4;
        var pixels = new byte[stride * height];
        converted.CopyPixels(pixels, stride, 0);

        var bitmap = new Bitmap(width, height, PixelFormat.Format32bppPArgb);
        BitmapData data = bitmap.LockBits(
            new Rectangle(0, 0, width, height), ImageLockMode.WriteOnly, bitmap.PixelFormat);
        try
        {
            for (int y = 0; y < height; y += 1)
            {
                Marshal.Copy(pixels, y * stride, data.Scan0 + (y * data.Stride), stride);
            }
        }
        finally
        {
            bitmap.UnlockBits(data);
        }
        return bitmap;
    }

    /// <summary>呼吸参数。可在命令行覆盖，调手感时不用重新编译。</summary>
    public struct Breath
    {
        public double PeriodMs;   // 一个完整呼吸周期
        public float Widen;       // 横向撑开比例（峰值）
        public float Shorten;     // 纵向压缩比例（峰值）
        public int Drop;          // 峰值下移像素

        public static Breath Default()
        {
            var b = new Breath();
            b.PeriodMs = 2800.0;
            b.Widen = 0.012f;
            b.Shorten = 0.015f;
            b.Drop = 1;
            return b;
        }
    }

    /// <summary>
    /// 气泡的像素级度量：CSS 常数 × 真实 DPI，一次算好，后面直接用。
    /// 两个倍率对应 Coopanion 的 --bubble-font / --bubble-size：
    /// 字号只吃 font，内边距/最宽/圆角/尖角吃 size，描边只吃 DPI。
    /// </summary>
    public class BubbleMetrics
    {
        public float Scale = 1f;
        public float FontMul = 1f;
        public float WidthMul = 1f;
        public int FontPx, LinePx, PadX, PadY, Stroke, Radius, TailHalf, TailH, MaxCardW, MarginPx, Area;
        // 状态药丸带（在想/在搜/在翻记忆）与悬停按钮共用，见 Compute 里的注释
        public int PillH, PillGap;

        public static BubbleMetrics Compute(float scale, float fontMul, float widthMul)
        {
            if (!(scale > 0f)) { scale = 1f; }
            if (!(fontMul > 0f)) { fontMul = 1f; }
            if (!(widthMul > 0f)) { widthMul = 1f; }
            var m = new BubbleMetrics();
            m.Scale = scale;
            m.FontMul = fontMul;
            m.WidthMul = widthMul;
            m.FontPx = Math.Max(8, (int)Math.Round(FONT_CSS * fontMul * scale));
            m.LinePx = Math.Max(m.FontPx, (int)Math.Round(m.FontPx * LINE_CSS));
            m.PadX = Math.Max(4, (int)Math.Round(PADX_CSS * widthMul * scale));
            m.PadY = Math.Max(3, (int)Math.Round(PADY_CSS * widthMul * scale));
            m.Stroke = Math.Max(1, (int)Math.Round(STROKE_CSS * scale));
            m.Radius = Math.Max(2, (int)Math.Round(RADIUS_CSS * widthMul * scale));
            m.TailHalf = Math.Max(3, (int)Math.Round(TAIL_HALF_CSS * widthMul * scale));
            m.TailH = Math.Max(3, (int)Math.Round(TAIL_H_CSS * scale));
            m.MaxCardW = Math.Max(24, (int)Math.Round(MAXW_CSS * widthMul * scale));
            m.MarginPx = Math.Max(2, (int)Math.Round(MARGIN_CSS * widthMul * scale));
            // 状态药丸（在想/在搜/在翻记忆）住在气泡区最下面那条带，紧贴鱼头；
            // 悬停按钮也用这条带，所以两者永远不同时出现。
            m.PillH = Math.Max(18, (int)Math.Round(PILL_H_CSS * scale));
            m.PillGap = Math.Max(4, (int)Math.Round(PILL_GAP_CSS * scale));
            // 气泡区 = 满 MAX_LINES 行 + 内边距 + 描边 + 尖角 + 2px 余量 + 药丸带。
            // 老代码写死 120：22px 字号下只装得下 2 行（实测 need=3 行 / cap=109），
            // 第 3 行直接被省略号吃掉 —— 字号一放大就必须跟着算，不能留常数。
            m.Area = m.LinePx * MAX_LINES + m.PadY * 2 + m.Stroke + m.TailH + 2
                     + m.PillH + m.PillGap;
            return m;
        }

        /// <summary>窗口宽度：气泡最宽 + 左右留边（鱼比气泡窄时窗口就比鱼宽）。</summary>
        public int WindowWidth(int fishWidth)
        {
            int margin = Math.Max(MarginPx, Stroke * 2);
            return Math.Max(fishWidth, MaxCardW + margin * 2);
        }

        public string Describe()
        {
            return string.Format(
                "bubble css font={0} pad={1}x{2} maxw={3} stroke={4} radius={5} tail={6}x{7} => px"
                + " font={8} line={9} pad={10}x{11} maxw={12} stroke={13} radius={14} tail={15}x{16} area={17}"
                + " (scale={18:0.00} fontMul={19:0.00} widthMul={20:0.00})",
                FONT_CSS, PADX_CSS, PADY_CSS, MAXW_CSS, STROKE_CSS, RADIUS_CSS,
                TAIL_HALF_CSS, TAIL_H_CSS,
                FontPx, LinePx, PadX, PadY, MaxCardW, Stroke, Radius, TailHalf, TailH, Area,
                Scale, FontMul, WidthMul);
        }
    }

    /// <summary>一句话排好之后的成品：行、尺寸、有没有被截断。</summary>
    public class BubbleLayout
    {
        public string Text;
        public string[] Lines;
        public bool Truncated;
        public BubbleMetrics Metrics;
        public int WindowWidth;
        public int CardW, CardH;

        public string Describe()
        {
            return string.Format(
                "bubble layout lines={0} card={1}x{2} maxw={3} truncated={4} window={5}",
                Lines == null ? 0 : Lines.Length,
                CardW, CardH,
                Metrics == null ? 0 : Metrics.MaxCardW,
                Truncated ? 1 : 0,
                WindowWidth);
        }
    }

    /// <summary>头顶提问卡：一句话 + 2~3 个可点的选项（pet_ask 用）。</summary>
    public class AskCard
    {
        public string Id = "";
        public string Question = "";
        public string[] Options = new string[0];

        public string Describe()
        {
            int ink = 0;
            for (int i = 0; i < Options.Length; i += 1)
            {
                if (Options[i] != null && Options[i].Length > 0) { ink += 1; }
            }
            return string.Format("ask id={0} options={1} q={2}", Id, ink, Question);
        }
    }

    /// <summary>提问卡的排版结果：整卡矩形 + 每个选项的可点矩形（点击命中用同一份）。</summary>
    public class AskLayout
    {
        public AskCard Card;
        public BubbleMetrics Metrics;
        public string[] Lines;
        public bool Truncated;
        public Rectangle CardRect;
        public Rectangle[] Options = new Rectangle[0];

        public string Describe()
        {
            return string.Format(
                "ask layout lines={0} card={1}x{2}@({3},{4}) truncated={5} options={6}",
                Lines == null ? 0 : Lines.Length,
                CardRect.Width, CardRect.Height, CardRect.X, CardRect.Y,
                Truncated ? 1 : 0,
                Options == null ? 0 : Options.Length);
        }
    }

    /// <summary>
    /// 姿势的展开参数（`pet.json` 的 poses 表里一项）。
    /// `Sink` / `Breath` 用 -1 表示"没写，用内置值" —— 0 是合法值（不下沉）。
    /// </summary>
    public class PoseSpec
    {
        public string Expression = "";
        public float Sink = -1f;
        public float Breath = -1f;
    }

    /// <summary>读 pet.json 里的一个字符串数组（`"hideParameters": ["a","b"]`）；没有就空数组。</summary>
    public static string[] ReadStringList(string modelDir, string key)
    {
        if (string.IsNullOrEmpty(modelDir)) { return new string[0]; }
        try
        {
            string path = Path.Combine(modelDir, "pet.json");
            if (!File.Exists(path)) { return new string[0]; }
            string json = File.ReadAllText(path, Encoding.UTF8);
            return Live2DPet.ReadJsonStringArray(json, key);
        }
        catch
        {
            return new string[0];
        }
    }

    /// <summary>
    /// 从 physics3.json 里抠出"物理输出"参数名（`"Destination": { "Id": "..." }`）。
    /// 这些参数由物理求解器写，驱动管线再写一遍是白费（而且会被覆盖）。
    /// 只用来告警/校验，不阻断写入。解析失败一律返回空数组。
    /// </summary>
    public static string[] ReadPhysicsOutputs(string modelDir)
    {
        if (string.IsNullOrEmpty(modelDir)) { return new string[0]; }
        try
        {
            string dir = modelDir;
            string[] files = Directory.GetFiles(dir, "*.physics3.json");
            if (files.Length == 0) { return new string[0]; }
            string json = File.ReadAllText(files[0], Encoding.UTF8);
            var ids = new List<string>();
            int i = 0;
            while (true)
            {
                i = json.IndexOf("\"Destination\"", i, StringComparison.Ordinal);
                if (i < 0) { break; }
                int idAt = json.IndexOf("\"Id\"", i, StringComparison.Ordinal);
                if (idAt < 0) { break; }
                int q1 = json.IndexOf('"', json.IndexOf(':', idAt) + 1);
                int q2 = q1 < 0 ? -1 : json.IndexOf('"', q1 + 1);
                if (q1 > 0 && q2 > q1)
                {
                    string id = json.Substring(q1 + 1, q2 - q1 - 1);
                    if (id.Length > 0 && id.Length < 64 && !ids.Contains(id)) { ids.Add(id); }
                }
                i = idAt + 4;
            }
            return ids.ToArray();
        }
        catch
        {
            return new string[0];
        }
    }

    /// <summary>读 pet.json 里的一个浮点数（`"maxAngleX": 12`）；没有就用默认值。</summary>
    public static float ReadFloat(string modelDir, string key, float fallback)
    {
        if (string.IsNullOrEmpty(modelDir)) { return fallback; }
        try
        {
            string path = Path.Combine(modelDir, "pet.json");
            if (!File.Exists(path)) { return fallback; }
            string json = File.ReadAllText(path, Encoding.UTF8);
            int i = json.IndexOf("\"" + key + "\"", StringComparison.Ordinal);
            if (i < 0) { return fallback; }
            int colon = json.IndexOf(':', i);
            if (colon < 0) { return fallback; }
            int p = colon + 1;
            while (p < json.Length && char.IsWhiteSpace(json[p])) { p++; }
            int start = p;
            while (p < json.Length && (char.IsDigit(json[p]) || json[p] == '-' || json[p] == '.')) { p++; }
            float v;
            if (p > start && float.TryParse(json.Substring(start, p - start), NumberStyles.Float,
                CultureInfo.InvariantCulture, out v))
            {
                return v;
            }
        }
        catch { }
        return fallback;
    }

    /// <summary>读 pet.json 里的一个整数数组（`"hideDrawables": [376, 18]`）；没有就空数组。</summary>
    public static int[] ReadIntList(string modelDir, string key)
    {
        if (string.IsNullOrEmpty(modelDir)) { return new int[0]; }
        try
        {
            string path = Path.Combine(modelDir, "pet.json");
            if (!File.Exists(path)) { return new int[0]; }
            string json = File.ReadAllText(path, Encoding.UTF8);
            int i = json.IndexOf("\"" + key + "\"", StringComparison.Ordinal);
            if (i < 0) { return new int[0]; }
            int lb = json.IndexOf('[', i);
            int rb = lb < 0 ? -1 : json.IndexOf(']', lb);
            if (lb < 0 || rb < 0) { return new int[0]; }
            var list = new List<int>();
            string inner = json.Substring(lb + 1, rb - lb - 1);
            int p = 0;
            while (p < inner.Length)
            {
                while (p < inner.Length && (char.IsWhiteSpace(inner[p]) || inner[p] == ',')) { p++; }
                int start = p;
                if (p < inner.Length && inner[p] == '-') { p++; }
                while (p < inner.Length && char.IsDigit(inner[p])) { p++; }
                if (p > start)
                {
                    int value;
                    if (int.TryParse(inner.Substring(start, p - start), NumberStyles.Integer,
                        CultureInfo.InvariantCulture, out value))
                    {
                        list.Add(value);
                    }
                }
                else
                {
                    p++;
                }
            }
            return list.ToArray();
        }
        catch
        {
            return new int[0];
        }
    }

    /// <summary>
    /// 读 `assets\live2d\&lt;id&gt;\pet.json` 的 poses 表（格式见 `assets\live2d\FORMAT.md`）。
    ///
    /// 三态，别搞混：
    ///   null   = 没有 pet.json，或者里面没写 poses 键 → 用内置那张 DS 专用表（老行为）
    ///   空字典  = 写了 `"poses": {}` → 这套模型**故意不带**姿势表情（换模型时就这么表达）
    ///   有内容  = 这张表说了算，没列出的姿势不戴表情
    /// </summary>
    public static Dictionary<string, PoseSpec> ReadPoseMap(string modelDir, Action<string> log)
    {
        Action<string> L = log ?? delegate { };
        if (string.IsNullOrEmpty(modelDir)) { return null; }
        string json;
        try
        {
            string path = Path.Combine(modelDir, "pet.json");
            if (!File.Exists(path)) { return null; }
            json = File.ReadAllText(path, Encoding.UTF8);
        }
        catch
        {
            return null;
        }
        if (json.IndexOf("\"poses\"", StringComparison.Ordinal) < 0) { return null; }
        string body = Live2DPet.JsonObjectBody(json, "poses");
        if (body == null)
        {
            L("live2d pet.json 的 poses 解析不出来，改用内置姿势表");
            return null;
        }
        var map = new Dictionary<string, PoseSpec>(StringComparer.Ordinal);
        int i = 0;
        while (true)
        {
            int q1 = body.IndexOf('"', i);
            if (q1 < 0) { break; }
            int q2 = body.IndexOf('"', q1 + 1);
            if (q2 < 0) { break; }
            string key = body.Substring(q1 + 1, q2 - q1 - 1).Trim();
            int lb = body.IndexOf('{', q2);
            if (lb < 0) { break; }
            int rb = Live2DPet.MatchBracket(body, lb);
            if (rb < 0) { break; }
            string inner = body.Substring(lb + 1, rb - lb - 1);
            var spec = new PoseSpec();
            string expression = Live2DPet.ObjString(inner, "expression");
            if (!string.IsNullOrEmpty(expression)) { spec.Expression = expression.Trim(); }
            float number;
            if (Live2DPet.ObjFloatOr(inner, "sink", out number)) { spec.Sink = number; }
            if (Live2DPet.ObjFloatOr(inner, "breath", out number)) { spec.Breath = number; }
            if (key.Length > 0 && key.Length <= 20) { map[key] = spec; }
            i = rb + 1;
        }
        var sb = new StringBuilder();
        foreach (KeyValuePair<string, PoseSpec> pair in map)
        {
            if (sb.Length > 0) { sb.Append(' '); }
            sb.Append(pair.Key).Append("→");
            sb.Append(pair.Value.Expression.Length == 0 ? "(无表情)" : pair.Value.Expression);
        }
        L("live2d 姿势表 " + map.Count + " 项：" + (sb.Length == 0 ? "(空表，姿势不戴表情)" : sb.ToString()));
        return map;
    }

    /// <summary>
    /// 姿势（pet_act）：只描述"叠在待机之上"的那一层。
    ///
    /// 第二刀之后 Live2D 那条路只认三样：**表情 + 下沉 N% + 呼吸倍率**（不再缩放整条鱼）；
    /// 静态图那条路仍然用 ScaleX/ScaleY（旧版整图缩放）。两套字段并存放，
    /// For() 按 live2d 开关各写各的 —— 这样离线预览/静态兜底不会因为 Live2D 而变样。
    /// </summary>
    public class PoseStyle
    {
        // —— 静态图专用（Live2D 那条路完全不看这两个）——
        public float ScaleX = 1f, ScaleY = 1f;
        // —— Live2D 专用 ——
        public string Expression = "";   // exp3 名（model3.json 的 Expressions）
        public float SinkFrac = 0f;      // 整体下沉，占鱼高的比例
        // —— 两条路共用 ——
        public float ShiftFrac = 0f;   // 横向抖：占鱼宽的比例
        public float LiftFrac = 0f;    // 纵向抬：占鱼高的比例
        public float TiltDeg = 0f;     // 绕鱼心旋转（静态图）
        public float BreathMul = 1f;   // 呼吸周期倍率（睡着时慢一点）
        public bool ShyMark = false;   // 害羞：头顶三道粉色斜线（漫画里的腮红记号）
        public bool RedTint = false;   // 生气：整条鱼染红（ColorMatrix，透明像素仍是透明）
        public bool Zzz = false;       // 睡着：头顶飘 z Z z

        public static PoseStyle For(string pose, double ms, bool live2d)
        {
            return For(pose, ms, live2d, null);
        }

        /// <summary>
        /// `poses` = 模型目录里 pet.json 带的那张表（null = 用下面这张内置的 DS 专用表）。
        /// 表存在时它说了算：没列出的姿势**不戴表情**，下沉/呼吸按表里的值（没写就用内置）。
        /// </summary>
        public static PoseStyle For(string pose, double ms, bool live2d,
            Dictionary<string, PoseSpec> poses)
        {
            var s = new PoseStyle();
            double t = ms / 1000.0;
            switch (pose ?? "")
            {
                case "sit":
                    // 坐下：呼吸慢一点，身子往下坐一点；Live2D 顺手脸红
                    s.BreathMul = 1.25f;
                    if (live2d) { s.Expression = "脸红"; s.SinkFrac = 0.06f; }
                    else { s.ScaleY = 0.90f; }
                    break;
                case "sleep":
                    // 睡着：呼吸放到最慢 + 头顶 z Z z。
                    // Live2D 用「晕晕」（眼睛半闭）：名字最像睡觉的「闭眼口水」实测只动
                    // ParamCheek22，整帧只差 34 个像素（420px），用它会看起来根本没睡。
                    s.BreathMul = 2.0f;
                    s.Zzz = true;
                    if (live2d) { s.Expression = "晕晕"; s.SinkFrac = 0.12f; }
                    else { s.ScaleY = 0.80f; }
                    break;
                case "happy":
                    // 开心：一上一下地弹 + 轻轻歪；「开心兴奋」是这批里嘴型变化最明显的一张
                    s.LiftFrac = (float)(Math.Abs(Math.Sin(t * Math.PI * 2.2)) * 0.06);
                    s.TiltDeg = (float)(Math.Sin(t * Math.PI * 1.1) * 5.0);
                    if (live2d) { s.Expression = "开心兴奋"; }
                    break;
                case "shy":
                    // 害羞：歪头 + 头顶腮红记号；Live2D 用「调皮」（眨眼笑）
                    s.TiltDeg = 4.5f;
                    s.ShyMark = true;
                    if (live2d) { s.Expression = "调皮"; s.SinkFrac = 0.03f; }
                    else { s.ScaleY = 0.96f; }
                    break;
                case "angry":
                    // 生气：高频小幅抖；静态图整条鱼染红，Live2D 交给「生气」（眉毛压低）
                    s.ShiftFrac = (float)(Math.Sin(t * Math.PI * 14.0) * 0.012);
                    s.RedTint = true;
                    if (live2d) { s.Expression = "生气"; s.SinkFrac = 0.02f; }
                    else { s.ScaleY = 0.97f; }
                    break;
            }
            // 模型自带的姿势表优先（pet.json）：换一套形象不用改代码
            if (live2d && poses != null)
            {
                PoseSpec spec;
                if (poses.TryGetValue(pose ?? "", out spec) && spec != null)
                {
                    if (spec.Expression.Length > 0) { s.Expression = spec.Expression; }
                    if (spec.Sink >= 0f) { s.SinkFrac = spec.Sink; }
                    if (spec.Breath >= 0f) { s.BreathMul = spec.Breath; }
                }
                else
                {
                    s.Expression = "";   // 这张表说了算：没列出的姿势就不戴表情
                }
            }
            return s;
        }

        public bool Any
        {
            get
            {
                return Math.Abs(ScaleX - 1f) > 0.001f || Math.Abs(ScaleY - 1f) > 0.001f
                    || Math.Abs(SinkFrac) > 0.0001f || Expression.Length > 0
                    || Math.Abs(ShiftFrac) > 0.0001f || Math.Abs(LiftFrac) > 0.0001f
                    || Math.Abs(TiltDeg) > 0.01f || ShyMark || RedTint || Zzz;
            }
        }
    }

    // ───────────────────────── 驱动管线 ─────────────────────────
    // 移植自「鲸语 jingyu-live2d-agent」的 DriverPipeline（web/engine.mjs）。
    // 原来这里是一串写死的 Set 调用，顺序一错就互相覆盖（表情的右眼被眨眼抹平、
    // 以后接物理更乱）。现在改成：
    //   · 每一级往 ctx 里写"想设的值"，用 Mark() 声明"这个参数我占了"；
    //   · 后面的级别用 SetIfFree()，**不覆盖**前面显式写过的参数；
    //   · 最后统一 commit：夹取 → 临界阻尼平滑 → 写进 core。
    // 分级（order）：idle 10 → gaze 20 → pose 30 → blink 40 → mouth 50（mouth 仍走
    // live2d.SetMouth，优先级最高，口型不能被表情压掉）。

    // ───────────────────────── 动作（motion3.json）─────────────────────────
    /// <summary>
    /// 模型自带的动作曲线。桌宠以前**完全没有**动作实现，所以模型里做好、在
    /// Cubism Viewer / VTube 里能播的动画，桌宠一直不会播。
    ///
    /// 这个导出器的分段编码是 `[t0, v0, (type, t, v[, 贝塞尔 4 个控制点])...]` ——
    /// **type 在最前面**，和 Cubism 官方文档的 `[t, v, type]` 相反。8 个文件 95 条曲线
    /// 全部验过：只有这个读法时间单调、type 全在 0..3。
    /// type：0 线性 / 1 贝塞尔 / 2 阶跃 / 3 反向阶跃。
    ///
    /// 角度曲线（AngleX/Y/Z）会被压到模型的 maxAngle 以内：这套脸皮转过 ±12° 蒙版就
    /// 滑开（HANDOFF §6），不压会糊脸。身体/尾巴那几条（Position*、Movement*）不压，
    /// 所以"活起来"的感觉还在。
    /// </summary>
    public sealed class Motion3
    {
        sealed class Curve
        {
            public string Id;
            public float[] T;
            public float[] V;
            public int[] Type;       // 第 i 段是 [T[i], T[i+1]] 之间的类型
            public float[][] Ctrl;   // 贝塞尔控制点 4 个；非贝塞尔为 null
            public float Scale = 1f;
        }

        readonly List<Curve> _curves = new List<Curve>();
        public string Name { get; private set; }
        public double Duration { get; private set; }
        public bool Loop { get; private set; }
        public int CurveCount { get { return _curves.Count; } }
        /// <summary>某条曲线被应用的缩放（自检用）；没有这条曲线返回 -1。</summary>
        public float ScaleOf(string id)
        {
            for (int i = 0; i < _curves.Count; i++) { if (_curves[i].Id == id) { return _curves[i].Scale; } }
            return -1f;
        }
        public string LastError { get; private set; }

        /// <summary>`limitFor(参数名)` 返回该参数允许的最大绝对值；&lt;=0 表示不限。</summary>
        public bool Load(string path, string name, Func<string, float> limitFor)
        {
            Name = name;
            try
            {
                string json = File.ReadAllText(path, Encoding.UTF8);
                var meta = Live2DPet.JsonObjectBody(json, "Meta");
                if (meta != null)
                {
                    float d;
                    if (Live2DPet.ObjFloatOr(meta, "Duration", out d)) { Duration = d; }
                    string loop = Live2DPet.ObjString(meta, "Loop");
                    // ObjString 是给带引号的字符串用的，布尔值取不到 —— 直接看 "Loop" 后面那个词
                    int li = meta.IndexOf("\"Loop\"", StringComparison.Ordinal);
                    bool loopVal = true;
                    if (li >= 0)
                    {
                        int colon = meta.IndexOf(':', li);
                        if (colon >= 0)
                        {
                            int p = colon + 1;
                            while (p < meta.Length && char.IsWhiteSpace(meta[p])) { p++; }
                            loopVal = p < meta.Length && meta[p] == 't';
                        }
                    }
                    else if (loop != null) { loopVal = loop == "true"; }
                    Loop = loopVal;
                }
                string curves = Live2DPet.JsonArrayBody(json, "Curves");
                List<string> objs = Live2DPet.JsonObjects(curves);
                for (int k = 0; k < objs.Count; k++)
                {
                    string o = objs[k];
                    var cv = new Curve();
                    cv.Id = Live2DPet.ObjString(o, "Id");
                    if (string.IsNullOrEmpty(cv.Id)) { continue; }
                    float[] seg = ReadNumberArray(o, "Segments");
                    if (seg == null || seg.Length < 5) { continue; }
                    if (!ParseSegments(cv, seg)) { continue; }
                    if (limitFor != null)
                    {
                        float lim = limitFor(cv.Id);
                        if (lim > 0f)
                        {
                            float m = 0f;
                            for (int i = 0; i < cv.V.Length; i++) { float a = Math.Abs(cv.V[i]); if (a > m) { m = a; } }
                            if (m > lim) { cv.Scale = lim / m; }
                        }
                    }
                    _curves.Add(cv);
                }
                if (Duration <= 0.0) { Duration = 0.0; }
                return _curves.Count > 0;
            }
            catch (Exception ex)
            {
                LastError = ex.GetType().Name + " " + ex.Message;
                return false;
            }
        }

        static float[] ReadNumberArray(string obj, string key)
        {
            int i = obj.IndexOf("\"" + key + "\"", StringComparison.Ordinal);
            if (i < 0) { return null; }
            int lb = obj.IndexOf('[', i);
            if (lb < 0) { return null; }
            int rb = Live2DPet.MatchBracket(obj, lb);
            if (rb < 0) { return null; }
            string body = obj.Substring(lb + 1, rb - lb - 1);
            string[] parts = body.Split(',');
            var list = new List<float>(parts.Length);
            for (int k = 0; k < parts.Length; k++)
            {
                float v;
                if (float.TryParse(parts[k].Trim(), NumberStyles.Float, CultureInfo.InvariantCulture, out v))
                { list.Add(v); }
            }
            return list.ToArray();
        }

        // [t0, v0, (type, t, v[, 4 个控制点])...]
        static bool ParseSegments(Curve cv, float[] seg)
        {
            var t = new List<float>();
            var v = new List<float>();
            var ty = new List<int>();
            var ctrl = new List<float[]>();
            t.Add(seg[0]); v.Add(seg[1]);
            int i = 2;
            while (i + 2 < seg.Length)
            {
                int type = (int)seg[i];
                float ts = seg[i + 1], vs = seg[i + 2];
                i += 3;
                float[] c = null;
                if (type == 1)
                {
                    if (i + 3 >= seg.Length) { return false; }
                    c = new float[4] { seg[i], seg[i + 1], seg[i + 2], seg[i + 3] };
                    i += 4;
                }
                if (type < 0 || type > 3) { return false; }
                if (ts < t[t.Count - 1]) { return false; }   // 时间必须单调
                t.Add(ts); v.Add(vs); ty.Add(type); ctrl.Add(c);
            }
            if (t.Count < 2) { return false; }
            cv.T = t.ToArray(); cv.V = v.ToArray(); cv.Type = ty.ToArray(); cv.Ctrl = ctrl.ToArray();
            return true;
        }

        static float Cubic(float u, float p0, float p1, float p2, float p3)
        {
            float iu = 1f - u;
            return iu * iu * iu * p0 + 3f * iu * iu * u * p1 + 3f * iu * u * u * p2 + u * u * u * p3;
        }

        static float EvalCurve(Curve cv, float t)
        {
            float[] T = cv.T, V = cv.V;
            int n = T.Length;
            if (t <= T[0]) { return V[0] * cv.Scale; }
            if (t >= T[n - 1]) { return V[n - 1] * cv.Scale; }
            int lo = 0, hi = n - 1;
            while (hi - lo > 1)
            {
                int mid = (lo + hi) >> 1;
                if (T[mid] <= t) { lo = mid; } else { hi = mid; }
            }
            float span = T[hi] - T[lo];
            float f = span <= 1e-9f ? 1f : (t - T[lo]) / span;
            float val;
            int type = lo < cv.Type.Length ? cv.Type[lo] : 0;
            if (type == 2) { val = V[lo]; }
            else if (type == 3) { val = V[hi]; }
            else if (type == 1 && cv.Ctrl != null && cv.Ctrl[lo] != null)
            {
                // 控制点是**绝对的 (时间, 值)**，不是 0..1 的归一化权重 ——
                // 按归一化算会让角度冲出量程好几倍（实测 AngleX 算到 -61，正常是 -17..14）。
                float[] c = cv.Ctrl[lo];
                float a = 0f, b = 1f, u = 0.5f;
                for (int it = 0; it < 18; it++)          // 二分反解 X(u)=t
                {
                    u = (a + b) * 0.5f;
                    if (Cubic(u, T[lo], c[0], c[2], T[hi]) < t) { a = u; } else { b = u; }
                }
                val = Cubic(u, V[lo], c[1], c[3], V[hi]);
            }
            else { val = V[lo] + (V[hi] - V[lo]) * f; }
            return val * cv.Scale;
        }

        /// <param name="t">动作内的秒数（调用方负责加循环/淡入）</param>
        public void Sample(double t, Action<string, float> write)
        {
            if (Duration <= 0.0 || write == null) { return; }
            if (Loop) { t = t % Duration; if (t < 0.0) { t += Duration; } }
            else if (t < 0.0) { t = 0.0; } else if (t > Duration) { t = Duration; }
            float ft = (float)t;
            for (int i = 0; i < _curves.Count; i++)
            {
                Curve cv = _curves[i];
                write(cv.Id, EvalCurve(cv, ft));
            }
        }
    }

    /// <summary>一级驱动拿到的上下文。</summary>
    public sealed class DriverContext
    {
        public readonly Dictionary<string, float> Target =
            new Dictionary<string, float>(StringComparer.Ordinal);
        public readonly HashSet<string> Explicit =
            new HashSet<string>(StringComparer.Ordinal);
        public double Dt;      // 距上一帧的秒数（commit 的阻尼用它）
        public double Phase;   // 累计秒（呼吸/漂移的相位）
        public float Nx, Ny;   // 鼠标归一化位置（-1..1）

        /// <summary>写一个参数（会覆盖）。</summary>
        public void Set(string id, float v) { Target[id] = v; }

        /// <summary>只在没人显式占过这个参数时才写（后面的级别用这个）。</summary>
        public void SetIfFree(string id, float v)
        {
            if (!Explicit.Contains(id)) { Target[id] = v; }
        }

        /// <summary>声明"这个参数我占了"，后面的级别不许改。</summary>
        public void Mark(string id) { Explicit.Add(id); }

        public bool IsExplicit(string id) { return Explicit.Contains(id); }
    }

    /// <summary>一级驱动：名字 + 顺序 + 干什么。</summary>
    public sealed class DriverStage
    {
        public readonly string Name;
        public readonly int Order;
        public readonly Action<DriverContext> Run;
        public DriverStage(string name, int order, Action<DriverContext> run)
        {
            Name = name; Order = order; Run = run;
        }
    }

    /// <summary>
    /// 驱动管线：按 Order 依次跑，commit 时统一做"夹取 + 临界阻尼平滑"。
    /// 平滑系数 `1 - exp(-dt/tau)`：tau 越小跟得越紧（眼皮 16ms，其它 55ms）。
    /// </summary>
    public sealed class DriverPipeline
    {
        readonly List<DriverStage> _stages = new List<DriverStage>();
        readonly Dictionary<string, float> _smooth = new Dictionary<string, float>(StringComparer.Ordinal);
        readonly HashSet<string> _physicsOutputs = new HashSet<string>(StringComparer.Ordinal);
        int _lastNonFinite;

        public void Add(string name, int order, Action<DriverContext> run)
        {
            _stages.Add(new DriverStage(name, order, run));
            _stages.Sort(delegate(DriverStage a, DriverStage b) { return a.Order.CompareTo(b.Order); });
        }

        /// <summary>物理输出参数：写了也会被物理覆盖，只用来告警（不拦）。</summary>
        public void SetPhysicsOutputs(IEnumerable<string> ids)
        {
            _physicsOutputs.Clear();
            if (ids == null) { return; }
            foreach (string id in ids) { if (!string.IsNullOrEmpty(id)) { _physicsOutputs.Add(id); } }
        }

        public bool IsPhysicsOutput(string id) { return _physicsOutputs.Contains(id); }
        public int StageCount { get { return _stages.Count; } }
        public string[] StageNames
        {
            get
            {
                var names = new string[_stages.Count];
                for (int i = 0; i < _stages.Count; i++) { names[i] = _stages[i].Name; }
                return names;
            }
        }

        /// <summary>上一帧有多少个非有限值（NaN/Inf）被挡掉（自检用）。</summary>
        public int LastNonFinite { get { return _lastNonFinite; } }

        /// <summary>跑一遍所有级别，返回要写的参数表。</summary>
        public Dictionary<string, float> Run(DriverContext ctx)
        {
            for (int i = 0; i < _stages.Count; i++) { _stages[i].Run(ctx); }
            return ctx.Target;
        }

        /// <summary>
        /// 把目标值平滑后写进模型。`write` 就是 `_live.Set`。
        /// 非有限值直接丢掉（并计数）：NaN 进了 core 会让整帧变成空白，比不写更糟。
        /// </summary>
        public void Commit(DriverContext ctx, Action<string, float> write)
        {
            _lastNonFinite = 0;
            foreach (KeyValuePair<string, float> kv in ctx.Target)
            {
                float want = kv.Value;
                if (float.IsNaN(want) || float.IsInfinity(want))
                {
                    _lastNonFinite++;
                    continue;
                }
                double tau = (kv.Key == "ParamEyeLOpen" || kv.Key == "ParamEyeROpen") ? 0.016 : 0.055;
                float cur;
                if (_smooth.TryGetValue(kv.Key, out cur))
                {
                    double k = 1.0 - Math.Exp(-Math.Max(0.0, ctx.Dt) / tau);
                    cur += (want - cur) * (float)k;
                }
                else
                {
                    cur = want;
                }
                _smooth[kv.Key] = cur;
                write(kv.Key, cur);
            }
        }

        /// <summary>自检：当前平滑后的值（没写过的参数返回 NaN）。</summary>
        public float Current(string id)
        {
            float v;
            return _smooth.TryGetValue(id, out v) ? v : float.NaN;
        }
    }

    // —— 位置存档：data\config\pet_pos.json ——
    //
    // 为什么写在这儿而不是服务端：位置是窗口自己的事，服务端只在"重开窗口"时读过一次
    // 实时矩形（apply_pet_style），进程一退出就丢了。放这儿还有个好处 ——
    // 托盘退出是 terminate，收不到 FormClosing，所以**只在停稳后写**，不依赖退出钩子。

    /// <summary>存档路径：runtime\webview\ → ..\..\data\config\pet_pos.json</summary>
    public static string PosFile()
    {
        return Path.GetFullPath(Path.Combine(
            AppDomain.CurrentDomain.BaseDirectory, "..", "..", "data", "config", "pet_pos.json"));
    }

    /// <summary>读存档。没有文件、格式坏了、读不到都算"没有"，返回 false → 用默认位置。</summary>
    public static bool TryReadPos(string path, out int x, out int y)
    {
        x = 0;
        y = 0;
        try
        {
            if (string.IsNullOrEmpty(path) || !File.Exists(path)) { return false; }
            string json = File.ReadAllText(path, Encoding.UTF8);
            return ReadIntKey(json, "\"x\"", out x) && ReadIntKey(json, "\"y\"", out y);
        }
        catch
        {
            return false;
        }
    }

    /// <summary>写存档（一行 JSON，别加格式，人看着也够用）。</summary>
    public static bool WritePos(string path, int x, int y)
    {
        try
        {
            string dir = Path.GetDirectoryName(path);
            if (!string.IsNullOrEmpty(dir)) { Directory.CreateDirectory(dir); }
            File.WriteAllText(path, "{\"x\":" + x + ",\"y\":" + y + "}", new UTF8Encoding(false));
            return true;
        }
        catch
        {
            return false;
        }
    }

    /// <summary>把位置夹回屏幕：换分辨率、拔副屏、窗口变宽都可能让旧坐标落到屏幕外。</summary>
    public static Point ClampToScreen(int x, int y, int w, int h)
    {
        Rectangle work = Screen.FromPoint(new Point(x, y)).WorkingArea;
        int cx = Math.Min(Math.Max(x, work.Left), Math.Max(work.Left, work.Right - w));
        int cy = Math.Min(Math.Max(y, work.Top), Math.Max(work.Top, work.Bottom - h));
        return new Point(cx, cy);
    }

    /// <summary>
    /// 按**可见模型**夹位置（不是整窗）。窗口里有两种"看不见的边"：
    /// 顶部的气泡区（`_metrics.Area`）和画布四周的留白（`canvasPad`）。
    /// 用户拖的时候对的是鱼的位置，还原时若按整窗夹，鱼就被顶上去了。
    ///
    /// 允许看不见的边伸到屏幕外（inset 那部分），只保证鱼本身还在屏幕里。
    /// 纵向用整块屏幕（不是工作区）：桌宠站在任务栏上也比被顶上去更自然。
    /// </summary>
    public static Point ClampVisible(int x, int y, int w, int h, int insetX, int insetY)
    {
        Rectangle b = Screen.FromPoint(new Point(x + w / 2, y + h / 2)).Bounds;
        int minX = b.Left - insetX;
        int maxX = Math.Max(minX, b.Right - w + insetX);
        int minY = b.Top - insetY;
        int maxY = Math.Max(minY, b.Bottom - h + insetY);
        int cx = Math.Min(Math.Max(x, minX), maxX);
        int cy = Math.Min(Math.Max(y, minY), maxY);
        return new Point(cx, cy);
    }

    static bool ReadIntKey(string json, string key, out int value)
    {
        value = 0;
        int i = json.IndexOf(key, StringComparison.Ordinal);
        if (i < 0) { return false; }
        int colon = json.IndexOf(':', i);
        if (colon < 0) { return false; }
        int j = colon + 1;
        while (j < json.Length && json[j] != '-' && !char.IsDigit(json[j])) { j++; }
        int k = j;
        if (k < json.Length && json[k] == '-') { k++; }
        while (k < json.Length && char.IsDigit(json[k])) { k++; }
        return k > j && int.TryParse(
            json.Substring(j, k - j), NumberStyles.Integer, CultureInfo.InvariantCulture, out value);
    }

    /// <summary>
    /// 口型曲线：u ∈ [0,1] 的开口量（一整个 sin 半波 0→1→0，乘音节颤抖，两头各 8% 淡入淡出）。
    /// 纯函数 —— 桌宠和离线自检算的是同一条曲线（`MouthCurve(0.5) = 1`）。
    /// </summary>
    public static float MouthCurve(double u)
    {
        if (u <= 0.0 || u >= 1.0) { return 0f; }
        double shape = Math.Sin(u * Math.PI);
        double syl = 0.55 + 0.45 * Math.Abs(Math.Sin(u * Math.PI * 7.0));
        double fade = Math.Min(1.0, Math.Min(u / 0.08, (1.0 - u) / 0.08));
        return (float)(shape * syl * fade);
    }

    // 这些字符不能出现在行首（挂在上一行尾巴上比孤零零一个字好看）
    const string NO_LINE_START = "，。！？；：、）］｝〉》」』”’,.!?;:)]}%…";

    static bool NoLineStart(char ch)
    {
        return NO_LINE_START.IndexOf(ch) >= 0;
    }

    /// <summary>单行宽度。用 GenericTypographic，避开 MeasureString 默认的留白。</summary>
    static float MeasureLine(Graphics g, Font font, string text)
    {
        if (text == null || text.Length == 0) { return 0f; }
        return g.MeasureString(text, font, PointF.Empty, StringFormat.GenericTypographic).Width;
    }

    /// <summary>
    /// 贪心折行。中文没有空格，所以逐字累加量宽；每句话只算一次
    /// （60fps 的循环只画缓存好的行，这里可以放心用 MeasureString）。
    /// </summary>
    static string[] WrapText(Graphics g, Font font, string text, float maxWidth, int maxLines, out bool truncated)
    {
        truncated = false;
        var lines = new List<string>();
        var sb = new StringBuilder();
        string clean = (text ?? "").Replace("\r", "").Replace("\n", " ");
        foreach (char ch in clean)
        {
            if (sb.Length > 0 && MeasureLine(g, font, sb.ToString() + ch) > maxWidth)
            {
                if (NoLineStart(ch) && sb.Length > 1)
                {
                    // 标点不放行首：跟着上一行，这一行最多超出一个字符宽
                    sb.Append(ch);
                    lines.Add(sb.ToString());
                    sb.Length = 0;
                }
                else
                {
                    lines.Add(sb.ToString());
                    sb.Length = 0;
                    sb.Append(ch);
                }
            }
            else
            {
                sb.Append(ch);
            }
        }
        if (sb.Length > 0) { lines.Add(sb.ToString()); }
        if (lines.Count == 0) { lines.Add(""); }
        if (lines.Count > maxLines)
        {
            truncated = true;
            lines.RemoveRange(maxLines, lines.Count - maxLines);
            string last = lines[maxLines - 1].TrimEnd('，', '。', '、', '；', '：');
            while (last.Length > 0 && MeasureLine(g, font, last + "…") > maxWidth)
            {
                last = last.Substring(0, last.Length - 1);
            }
            lines[maxLines - 1] = last + "…";
        }
        return lines.ToArray();
    }

    /// <summary>把一段话排成气泡：先按 CSS × DPI 算字号/内边距，再折行，最后量卡片尺寸。</summary>
    public static BubbleLayout LayoutBubble(Graphics g, string text, int windowWidth, BubbleMetrics m)
    {
        var layout = new BubbleLayout();
        layout.Text = text ?? "";
        layout.Metrics = m;
        layout.WindowWidth = windowWidth;
        // 可用行宽 = 卡片最宽 - 左右内边距 - 描边，再留 1px 余量防取整抖动
        int contentW = Math.Max(16, Math.Min(m.MaxCardW, windowWidth - m.Stroke) - m.PadX * 2 - m.Stroke - 1);
        using (var font = new Font("Microsoft YaHei", m.FontPx, FontStyle.Regular, GraphicsUnit.Pixel))
        {
            bool truncated;
            layout.Lines = WrapText(g, font, layout.Text, contentW, MAX_LINES, out truncated);
            layout.Truncated = truncated;
            float widest = 0f;
            for (int i = 0; i < layout.Lines.Length; i += 1)
            {
                widest = Math.Max(widest, MeasureLine(g, font, layout.Lines[i]));
            }
            int cardW = (int)Math.Ceiling(widest) + m.PadX * 2 + m.Stroke;
            layout.CardW = Math.Max(m.FontPx * 2, Math.Min(m.MaxCardW, cardW));
            layout.CardH = layout.Lines.Length * m.LinePx + m.PadY * 2 + m.Stroke;
        }
        return layout;
    }

    /// <summary>
    /// 把排好的气泡画到画布上。底边贴着鱼头顶往上长：短句不会飘在半空，
    /// 长句向上长，不会向下压住鱼。
    ///
    /// `reservedBottom` = 气泡区底部要留给别人多少像素（状态药丸 / 悬停按钮）。
    /// 有东西在下面时卡片整体上移，两者不会叠在一起。
    /// </summary>
    public static void PaintBubbleCore(
        Graphics g, BubbleLayout layout, int windowWidth, int bubbleArea, int reservedBottom = 0)
    {
        if (layout == null || layout.Lines == null || layout.Lines.Length == 0) { return; }
        BubbleMetrics m = layout.Metrics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        g.CompositingMode = CompositingMode.SourceOver;
        // 灰度抗锯齿：卡片是 246 半透明，ClearType 在透明底上会出彩边
        g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;

        int bottom = Math.Max(0, reservedBottom);
        int cardW = Math.Min(layout.CardW, Math.Max(8, windowWidth - m.Stroke));
        int cardH = Math.Min(layout.CardH, Math.Max(8, bubbleArea - m.TailH - 2 - bottom));
        int cardX = (windowWidth - cardW) / 2;
        int cardBottom = bubbleArea - m.TailH - 2 - bottom;
        int cardY = Math.Max(0, cardBottom - cardH);

        // 描边画在路径中线上，所以矩形先往里收 half，外沿正好落在卡片边界
        int half = Math.Max(1, m.Stroke / 2);
        var rect = new Rectangle(
            cardX + half, cardY + half,
            Math.Max(2, cardW - 2 * half), Math.Max(2, cardH - 2 * half));
        int radius = Math.Max(2, Math.Min(m.Radius, Math.Min(rect.Width, rect.Height) / 2));

        using (var path = RoundedRect(rect, radius))
        using (var fill = new SolidBrush(Color.FromArgb(246, 247, 248, 252)))
        using (var edge = new Pen(Color.FromArgb(235, 210, 222, 236), m.Stroke))
        using (var brush = new SolidBrush(Color.FromArgb(255, 28, 32, 41)))
        using (var font = new Font("Microsoft YaHei", m.FontPx, FontStyle.Regular, GraphicsUnit.Pixel))
        {
            edge.LineJoin = LineJoin.Round;
            g.FillPath(fill, path);

            int tailX = cardX + cardW / 2;
            var tail = new[]
            {
                new PointF(tailX - m.TailHalf, rect.Bottom),
                new PointF(tailX + m.TailHalf, rect.Bottom),
                new PointF(tailX, rect.Bottom + m.TailH),
            };
            g.FillPolygon(fill, tail);
            g.DrawPath(edge, path);
            g.DrawLine(edge, tail[0], tail[2]);
            g.DrawLine(edge, tail[1], tail[2]);

            // 描边会横穿尾巴根部（4px 很明显）：把那一段用 SourceCopy 抹回填充色。
            // SourceCopy 是覆盖不是叠加，所以 246 的透明度不会被叠成实心。
            int seam = Math.Max(2, m.TailHalf - m.Stroke);
            g.CompositingMode = CompositingMode.SourceCopy;
            g.FillRectangle(fill, tailX - seam, rect.Bottom - half - 1, seam * 2, m.Stroke + 2);
            g.CompositingMode = CompositingMode.SourceOver;

            float natural = font.GetHeight(g);
            // 卡片被窗口/气泡区压过之后，只画装得下的行：绝不把字画到卡片外面
            int fitLines = Math.Max(1, (cardH - m.PadY * 2 - m.Stroke) / Math.Max(1, m.LinePx));
            int drawLines = Math.Min(layout.Lines.Length, fitLines);
            // 1.55 行高比字体自然行高大，多出来的空白上下均分：文字在卡片里居中不顶头
            float y = rect.Top + m.PadY + Math.Max(0f, (m.LinePx - natural) / 2f);
            float x = rect.Left + m.PadX;
            for (int i = 0; i < drawLines; i += 1)
            {
                g.DrawString(layout.Lines[i], font, brush, x, y + i * m.LinePx,
                    StringFormat.GenericTypographic);
            }
        }
    }

    // ── 命令通道（Phase 3）：参数走 base64url 的「k=v」行 ──────────────────────

    /// <summary>
    /// 解命令参数。服务端把参数编成 base64url（去掉了填充），正文是「k=v」按行拼。
    ///
    /// 为什么不用 JSON：这个宿主没有 JSON 库，也不想为了 4 个字段引一个；
    /// 为什么不用 percent-encoding：一个汉字 9 个字符，base64 只占 4 个，响应头短一半多。
    /// 解不开就返回空字典 —— 一条命令坏了不能影响呼吸。
    /// </summary>
    public static Dictionary<string, string> DecodeCmdArgs(string raw)
    {
        var args = new Dictionary<string, string>();
        string text = (raw ?? "").Trim();
        if (text.Length == 0) { return args; }
        try
        {
            int pad = (4 - text.Length % 4) % 4;
            string padded = pad > 0 ? text + new string('=', pad) : text;
            padded = padded.Replace('-', '+').Replace('_', '/');
            byte[] bytes = Convert.FromBase64String(padded);
            string body = Encoding.UTF8.GetString(bytes);
            foreach (string line in body.Split('\n'))
            {
                int cut = line.IndexOf('=');
                if (cut > 0)
                {
                    args[line.Substring(0, cut)] = line.Substring(cut + 1);
                }
            }
        }
        catch
        {
            args.Clear();
        }
        return args;
    }

    /// <summary>取一个命令参数；没有就是空串。</summary>
    public static string CmdArg(Dictionary<string, string> args, string key)
    {
        string value;
        if (args != null && args.TryGetValue(key, out value))
        {
            return value ?? "";
        }
        return "";
    }

    /// <summary>
    /// 提问卡排版：问题最多两行，下面 2~3 个选项条。**装不下就一层层收**
    /// （先砍问题行数、再压选项行高、最后宁可少给一个选项），绝不画到窗口外面。
    /// 选项矩形就是点击命中用的那几个，画和点共用同一份，不会错位。
    /// </summary>
    public static AskLayout LayoutAsk(
        Graphics g, AskCard card, int windowWidth, int bubbleArea, BubbleMetrics m)
    {
        var layout = new AskLayout();
        layout.Card = card;
        layout.Metrics = m;
        layout.Lines = new string[0];
        if (card == null || m == null) { return layout; }

        int contentW = Math.Max(
            16, Math.Min(m.MaxCardW, windowWidth - m.Stroke) - m.PadX * 2 - m.Stroke - 1);
        int maxH = Math.Max(48, bubbleArea - m.TailH - 2);
        int rowGap = Math.Max(3, m.PillGap / 2);
        int count = card.Options == null ? 0 : card.Options.Length;
        int rowH = Math.Max(m.FontPx + m.PadY, (int)Math.Round(m.FontPx * 1.9));
        int qGap = Math.Max(4, m.PadY / 2);

        using (var qFont = new Font("Microsoft YaHei", m.FontPx, FontStyle.Regular, GraphicsUnit.Pixel))
        {
            // 问题优先完整：先按 3 行排，装不下再退 2 行、1 行（宁可少显示字，也别糊出卡片）
            bool truncated = false;
            string[] lines = new string[0];
            int cardH = 0;
            for (int maxLines = 3; maxLines >= 1; maxLines -= 1)
            {
                lines = WrapText(g, qFont, card.Question, contentW, maxLines, out truncated);
                cardH = m.PadY * 2 + lines.Length * m.LinePx + qGap
                        + count * rowH + Math.Max(0, count - 1) * rowGap + m.Stroke;
                if (cardH <= maxH) { break; }
            }
            if (cardH > maxH && count > 0)
            {
                int room = maxH - m.PadY * 2 - lines.Length * m.LinePx - qGap
                           - Math.Max(0, count - 1) * rowGap - m.Stroke;
                rowH = Math.Max(m.FontPx + 6, room / count);
                cardH = m.PadY * 2 + lines.Length * m.LinePx + qGap
                        + count * rowH + Math.Max(0, count - 1) * rowGap + m.Stroke;
            }

            float widest = 0f;
            for (int i = 0; i < lines.Length; i += 1)
            {
                widest = Math.Max(widest, MeasureLine(g, qFont, lines[i]));
            }
            int cardW = (int)Math.Ceiling(widest) + m.PadX * 2 + m.Stroke;
            cardW = Math.Max(m.FontPx * 6, Math.Min(Math.Min(m.MaxCardW, windowWidth - m.Stroke), cardW));
            int height = Math.Min(cardH, maxH);
            int cardX = (windowWidth - cardW) / 2;
            int cardY = Math.Max(0, bubbleArea - m.TailH - 2 - height);

            layout.Lines = lines;
            layout.Truncated = truncated;
            layout.CardRect = new Rectangle(cardX, cardY, cardW, height);

            int optX = cardX + m.PadX;
            int optW = Math.Max(8, cardW - m.PadX * 2);
            int y = cardY + m.PadY + lines.Length * m.LinePx + qGap;
            var rects = new List<Rectangle>();
            for (int i = 0; i < count; i += 1)
            {
                var r = new Rectangle(optX, y, optW, rowH);
                // 只保留真的装得进卡片的选项：少给一个，比画到卡片外强
                if (r.Bottom > cardY + height - m.Stroke) { break; }
                rects.Add(r);
                y += rowH + rowGap;
            }
            layout.Options = rects.ToArray();
        }
        return layout;
    }

    /// <summary>画提问卡。`hoverIndex` = 鼠标指着第几个选项（-1 = 没指着）。</summary>
    public static void PaintAskCard(Graphics g, AskLayout layout, int hoverIndex = -1)
    {
        if (layout == null || layout.Card == null || layout.CardRect.Width <= 0) { return; }
        BubbleMetrics m = layout.Metrics;
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        g.CompositingMode = CompositingMode.SourceOver;
        g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;

        Rectangle rect = layout.CardRect;
        int radius = Math.Max(2, Math.Min(m.Radius, Math.Min(rect.Width, rect.Height) / 2));
        using (var path = RoundedRect(rect, radius))
        using (var fill = new SolidBrush(Color.FromArgb(246, 17, 23, 33)))
        using (var edge = new Pen(Color.FromArgb(255, 9, 15, 24), m.Stroke))
        using (var text = new SolidBrush(Color.White))
        using (var font = new Font("Microsoft YaHei", m.FontPx, FontStyle.Regular, GraphicsUnit.Pixel))
        {
            edge.LineJoin = LineJoin.Round;
            g.FillPath(fill, path);
            int tailX = rect.X + rect.Width / 2;
            var tail = new[]
            {
                new PointF(tailX - m.TailHalf, rect.Bottom),
                new PointF(tailX + m.TailHalf, rect.Bottom),
                new PointF(tailX, rect.Bottom + m.TailH),
            };
            g.FillPolygon(fill, tail);
            g.DrawPath(edge, path);
            g.DrawLine(edge, tail[0], tail[2]);
            g.DrawLine(edge, tail[1], tail[2]);

            int half = Math.Max(1, m.Stroke / 2);
            int seam = Math.Max(2, m.TailHalf - m.Stroke);
            g.CompositingMode = CompositingMode.SourceCopy;
            g.FillRectangle(fill, tailX - seam, rect.Bottom - half - 1, seam * 2, m.Stroke + 2);
            g.CompositingMode = CompositingMode.SourceOver;

            float natural = font.GetHeight(g);
            float y = rect.Top + m.PadY + Math.Max(0f, (m.LinePx - natural) / 2f);
            for (int i = 0; i < layout.Lines.Length; i += 1)
            {
                g.DrawString(
                    layout.Lines[i], font, text, rect.Left + m.PadX, y + i * m.LinePx,
                    StringFormat.GenericTypographic);
            }

            int badge = Math.Max(12, (int)Math.Round(m.FontPx * 1.05));
            using (var optFill = new SolidBrush(Color.FromArgb(232, 26, 34, 46)))
            using (var badgeFill = new SolidBrush(Color.FromArgb(255, 44, 58, 76)))
            using (var dim = new SolidBrush(Color.FromArgb(236, 226, 234, 244)))
            {
                for (int i = 0; i < layout.Options.Length; i += 1)
                {
                    Rectangle r = layout.Options[i];
                    bool hot = i == hoverIndex;
                    using (var op = RoundedRect(r, Math.Max(3, r.Height / 3)))
                    using (var opEdge = new Pen(
                        hot ? Color.FromArgb(255, 150, 200, 240) : Color.FromArgb(210, 74, 96, 124),
                        Math.Max(1f, (hot ? 2.4f : 1.2f) * m.Scale)))
                    {
                        g.FillPath(optFill, op);
                        g.DrawPath(opEdge, op);
                    }
                    int bx = r.X + Math.Max(4, m.PadX / 2);
                    int by = r.Y + (r.Height - badge) / 2;
                    g.FillEllipse(badgeFill, bx, by, badge, badge);
                    using (var bf = new Font(
                        "Microsoft YaHei", Math.Max(9, (int)Math.Round(m.FontPx * 0.82)),
                        FontStyle.Regular, GraphicsUnit.Pixel))
                    using (var bfmt = new StringFormat())
                    {
                        bfmt.Alignment = StringAlignment.Center;
                        bfmt.LineAlignment = StringAlignment.Center;
                        g.DrawString(
                            (i + 1).ToString(CultureInfo.InvariantCulture), bf, text,
                            new RectangleF(bx, by, badge, badge), bfmt);
                    }
                    float tx = bx + badge + Math.Max(5, m.PadX / 2);
                    float tw = r.Right - Math.Max(4, m.PadX / 2) - tx;
                    using (var tf = new StringFormat())
                    {
                        tf.LineAlignment = StringAlignment.Center;
                        tf.Trimming = StringTrimming.EllipsisCharacter;
                        tf.FormatFlags = StringFormatFlags.NoWrap;
                        g.DrawString(
                            layout.Card.Options[i], font, dim,
                            new RectangleF(tx, r.Y, Math.Max(8, tw), r.Height), tf);
                    }
                }
            }
        }
    }

    /// <summary>
    /// 姿势的装饰层（害羞的腮红记号 / 睡着的小 z）。
    ///
    /// **只画在鱼头顶上方的空白处**：图上没有描边，想"只给鱼身上颜色"就必须裁到鱼轮廓，
    /// 而 GDI+ 只有 SourceOver / SourceCopy，没有 SourceAtop；用矩形裁会露出方块边缘。
    /// 所以装饰一律飘在头顶（那是空气，本来就透明）；"生气变红"走 ColorMatrix，见 RenderFrame。
    /// </summary>
    public static void PaintPoseExtras(Graphics g, PoseStyle s, Rectangle fish, float scale)
    {
        if (s == null || fish.Width <= 0 || fish.Height <= 0) { return; }
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        g.CompositingMode = CompositingMode.SourceOver;
        g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
        if (s.ShyMark)
        {
            // 漫画腮红记号：三道平行的粉色斜线，浮在头顶偏右
            using (var pen = new Pen(Color.FromArgb(236, 255, 120, 152), Math.Max(2.4f, 3.6f * scale)))
            {
                pen.StartCap = LineCap.Round;
                pen.EndCap = LineCap.Round;
                int len = Math.Max(10, (int)Math.Round(22 * scale));
                int gap = Math.Max(6, (int)Math.Round(10 * scale));
                int x0 = fish.X + (int)(fish.Width * 0.52f);
                int y0 = fish.Y - Math.Max(4, (int)Math.Round(5 * scale));
                for (int i = 0; i < 3; i += 1)
                {
                    int dy = i * Math.Max(1, (int)Math.Round(3 * scale));
                    g.DrawLine(
                        pen,
                        x0 + i * gap, y0 + dy,
                        x0 + i * gap + len * 0.62f, y0 + dy - len);
                }
            }
        }
        if (s.Zzz)
        {
            int fontPx = Math.Max(10, (int)Math.Round(15 * scale));
            using (var family = new FontFamily("Microsoft YaHei"))
            using (var fill = new SolidBrush(Color.FromArgb(242, 238, 245, 252)))
            using (var edge = new Pen(Color.FromArgb(200, 8, 14, 22), Math.Max(1f, 1.7f * scale)))
            {
                // 描边字：浅色壁纸上白字也看得见，深色壁纸上更不用愁
                DrawOutlineText(g, family, fontPx, fill, edge, fish.X + fish.Width * 0.64f, fish.Y - fontPx * 1.05f, "z");
                DrawOutlineText(g, family, fontPx, fill, edge, fish.X + fish.Width * 0.74f, fish.Y - fontPx * 1.95f, "Z");
                DrawOutlineText(g, family, fontPx, fill, edge, fish.X + fish.Width * 0.84f, fish.Y - fontPx * 2.85f, "z");
            }
        }
    }

    static void DrawOutlineText(
        Graphics g, FontFamily family, int fontPx, Brush fill, Pen edge, float x, float y, string text)
    {
        using (var path = new GraphicsPath())
        using (var fmt = new StringFormat(StringFormat.GenericTypographic))
        {
            path.AddString(text, family, (int)FontStyle.Bold, fontPx, new PointF(x, y), fmt);
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.FillPath(fill, path);
            g.DrawPath(edge, path);
        }
    }

    /// <summary>
    /// 生气时的"染色"矩阵。只改颜色通道、alpha 一路不动 —— 透明像素还是透明。
    /// 为什么不用"叠一层红色矩形"：GDI+ 只有 SourceOver / SourceCopy，没有 SourceAtop，
    /// 矩形叠上去会在鱼旁边留下一个红方块（分层窗里就是一块脏点）。
    /// </summary>
    public static ImageAttributes MakeAngryTint()
    {
        var matrix = new ColorMatrix(new[]
        {
            new[] { 1.15f, 0f, 0f, 0f, 0f },
            new[] { 0f, 0.55f, 0f, 0f, 0f },
            new[] { 0f, 0f, 0.55f, 0f, 0f },
            new[] { 0f, 0f, 0f, 1f, 0f },
            new[] { 0.10f, 0f, 0f, 0f, 1f },
        });
        var attrs = new ImageAttributes();
        attrs.SetColorMatrix(matrix);
        return attrs;
    }

    /// <summary>画鱼本体：有 tilt 就绕鱼心转，RedTint 时套色彩矩阵。离线预览也调这个。</summary>
    public static void PaintFish(
        Graphics g, Bitmap source, PoseStyle pose, Rectangle dest, ImageAttributes tint)
    {
        if (source == null || dest.Width <= 0 || dest.Height <= 0) { return; }
        GraphicsState state = null;
        Rectangle box = dest;
        if (Math.Abs(pose.TiltDeg) > 0.01f)
        {
            state = g.Save();
            g.TranslateTransform(dest.X + dest.Width / 2f, dest.Y + dest.Height / 2f);
            g.RotateTransform(pose.TiltDeg);
            box = new Rectangle(-dest.Width / 2, -dest.Height / 2, dest.Width, dest.Height);
        }
        try
        {
            if (pose.RedTint && tint != null)
            {
                g.DrawImage(
                    source, box,
                    0, 0, source.Width, source.Height,
                    GraphicsUnit.Pixel, tint);
            }
            else
            {
                g.DrawImage(source, box);
            }
        }
        finally
        {
            if (state != null) { g.Restore(state); }
        }
    }

    /// <summary>状态标记 → 中文。标记由服务端给（chat_web.PET_STATUSES），这里只管画。</summary>
    static string StatusLabel(string token)
    {
        switch (token ?? "")
        {
            case "think": return "在想";
            case "search": return "在搜";
            case "memory": return "在翻记忆";
            case "look": return "在看图";
            case "work": return "在忙";
            default: return "";
        }
    }

    /// <summary>
    /// 状态药丸：三个呼吸的点 + 一句短词，紧贴鱼头。带高由 BubbleMetrics.PillH 定。
    /// 动效按系统时间算（和环境无关），桌宠本来就 60fps 重画，不用另开定时器。
    /// </summary>
    public static void PaintStatus(
        Graphics g, BubbleMetrics m, int windowWidth, int bubbleArea, string token)
    {
        string label = StatusLabel(token);
        if (label.Length == 0) { return; }
        g.SmoothingMode = SmoothingMode.AntiAlias;
        g.PixelOffsetMode = PixelOffsetMode.HighQuality;
        g.CompositingMode = CompositingMode.SourceOver;
        g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;

        int fontPx = Math.Max(9, (int)Math.Round(PILL_FONT_CSS * m.Scale));
        int pillH = m.PillH;
        int dotR = Math.Max(2, pillH / 9);
        int dotGap = Math.Max(2, dotR);
        int dotsW = dotR * 6 + dotGap * 2;
        int padX = Math.Max(7, pillH / 3);
        int textGap = Math.Max(5, (int)Math.Round(6 * m.Scale));

        using (var font = new Font("Microsoft YaHei", fontPx, FontStyle.Regular, GraphicsUnit.Pixel))
        using (var fmt = StringFormat.GenericTypographic)
        {
            SizeF textSize = g.MeasureString(label, font, PointF.Empty, fmt);
            int textW = (int)Math.Ceiling(textSize.Width);
            int pillW = padX + dotsW + textGap + textW + padX;
            int pillX = (windowWidth - pillW) / 2;
            int pillY = bubbleArea - pillH - Math.Max(0, (m.PillGap - 2) / 2);
            if (pillX < 2) { pillX = 2; }

            var box = new Rectangle(pillX, pillY, pillW, pillH);
            using (var path = RoundedRect(box, pillH / 2))
            using (var fill = new SolidBrush(Color.FromArgb(214, 11, 17, 25)))
            using (var edge = new Pen(Color.FromArgb(210, 70, 104, 138), Math.Max(1f, m.Scale)))
            using (var dot = new SolidBrush(Color.White))
            using (var text = new SolidBrush(Color.FromArgb(238, 233, 241, 248)))
            {
                g.FillPath(fill, path);
                g.DrawPath(edge, path);

                // 三个点轮流亮：看着像"还在动"，同时不引入新资源
                double phase = (Environment.TickCount % 900) / 900.0;
                int active = Math.Min(2, (int)(phase * 3.0));
                int cx = pillX + padX;
                for (int i = 0; i < 3; i += 1)
                {
                    int alpha = i == active ? 255 : 92;
                    dot.Color = Color.FromArgb(alpha, 255, 255, 255);
                    g.FillEllipse(dot, cx, pillY + (pillH - dotR * 2) / 2, dotR * 2, dotR * 2);
                    cx += dotR * 2 + dotGap;
                }

                float ty = pillY + (pillH - font.GetHeight(g)) / 2f;
                g.DrawString(label, font, text, pillX + padX + dotsW + textGap, ty, fmt);
            }
        }
    }


        /// <summary>
        /// 两个按钮的图标都用手画的矢量，不用 emoji：GDI+ 的彩色 emoji 支持不可靠，
        /// 一旦回退成黑白的反而更难看。左边＝对话气泡（打字），右边＝麦克风（语音）。
        /// （public 是为了能被离线预览工具复用，保证"预览画的就是屏幕上画的"。）
        /// </summary>
        public static void PaintIconButton(
            Graphics g, Rectangle r, bool chatIcon, float scale, bool hot = false, float alpha = 1f)
        {
            if (r.Width <= 0 || r.Height <= 0 || alpha <= 0.01f) { return; }
            float a = Math.Max(0f, Math.Min(1f, alpha));
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;
            g.CompositingMode = CompositingMode.SourceOver;

            float cx = r.X + r.Width / 2f;
            float cy = r.Y + r.Height / 2f;
            // 奶白 + 电光蓝浅色方案：悬停时描边亮起 #3B82F6，图标切到 #2563EB
            int edgeAlpha = (int)Math.Round((hot ? 255 : 200) * a);
            Color edgeColor = hot
                ? Color.FromArgb(edgeAlpha, 59, 130, 246)
                : Color.FromArgb(edgeAlpha, 210, 222, 236);
            Color fillColor = Color.FromArgb((int)Math.Round((hot ? 248 : 238) * a), 247, 248, 252);
            int inkAlpha = (int)Math.Round((hot ? 255 : 244) * a);
            Color inkColor = hot
                ? Color.FromArgb(inkAlpha, 37, 99, 235)
                : Color.FromArgb(inkAlpha, 38, 43, 54);
            using (var fill = new SolidBrush(fillColor))
            using (var edge = new Pen(edgeColor, Math.Max(1f, (hot ? 2.2f : 1.5f) * scale)))
            using (var ink = new Pen(inkColor, Math.Max(1.3f, 1.9f * scale)))
            using (var inkFill = new SolidBrush(inkColor))
            {
                g.FillEllipse(fill, r);
                g.DrawEllipse(edge, r);

                if (chatIcon)
                {
                    // 对话气泡：圆角框 + 三个点
                    int w = (int)(r.Width * 0.50f);
                    int h = (int)(r.Height * 0.36f);
                    var box = new Rectangle(
                        (int)(cx - w / 2f), (int)(cy - h / 2f - r.Height * 0.06f), w, h);
                    using (var path = RoundedRect(box, Math.Max(2, h / 2)))
                    {
                        g.DrawPath(ink, path);
                    }
                    int dotR = Math.Max(1, h / 8);
                    for (int i = 0; i < 3; i += 1)
                    {
                        float dx = box.Left + box.Width * (0.28f + 0.22f * i);
                        g.FillEllipse(inkFill, dx - dotR, cy - dotR - r.Height * 0.06f, dotR * 2, dotR * 2);
                    }
                }
                else
                {
                    // 麦克风：胶囊 + 托架弧 + 短柄
                    int w = Math.Max(3, (int)(r.Width * 0.24f));
                    int h = (int)(r.Height * 0.34f);
                    var capsule = new Rectangle(
                        (int)(cx - w / 2f), (int)(cy - h / 2f - r.Height * 0.08f), w, h);
                    using (var path = RoundedRect(capsule, Math.Max(2, w / 2)))
                    {
                        g.DrawPath(ink, path);
                    }
                    int arcW = (int)(r.Width * 0.42f);
                    int arcH = (int)(r.Height * 0.30f);
                    g.DrawArc(ink,
                        (int)(cx - arcW / 2f), capsule.Bottom - arcH / 3, arcW, arcH, 0, 180);
                    g.DrawLine(ink, cx, capsule.Bottom + arcH * 0.55f, cx, capsule.Bottom + arcH * 0.85f);
                }
            }
        }

    static GraphicsPath RoundedRect(Rectangle rect, int radius)
    {
        var path = new GraphicsPath();
        int d = Math.Max(1, radius * 2);
        path.AddArc(rect.Left, rect.Top, d, d, 180, 90);
        path.AddArc(rect.Right - d, rect.Top, d, d, 270, 90);
        path.AddArc(rect.Right - d, rect.Bottom - d, d, d, 0, 90);
        path.AddArc(rect.Left, rect.Bottom - d, d, d, 90, 90);
        path.CloseFigure();
        return path;
    }

    class PetForm : Form
    {
        readonly Bitmap _source;
        readonly RigAnimator _rig;      // 非 null = 数据驱动形象（pet.data.json）
        double _rigLastSec = -1;
        string _rigExpr = "";           // 当前表情（由 _pose 映射而来）
        bool _rigSitting;
        Bitmap _prescaled;          // 预缩到 2×目标尺寸：每帧再从 2013×2082 原图双三次缩放太贵
        Bitmap _canvas;             // 画布，背后是常驻 DIB
        IntPtr _dib;                // 常驻 DIB 的 HBITMAP，直接喂给 UpdateLayeredWindow
        IntPtr _memDc;              // 常驻兼容内存 DC，预选 _dib，每帧直接 UpdateLayeredWindow
        IntPtr _oldDib;             // 销毁前还原选入 _memDc 的旧位图
        readonly int _fishWidth;    // 鱼画多宽
        int _fishHeight;            // 鱼占的高度；窗口比它高出一条气泡区
        // —— Live2D（第一刀：待机 = 呼吸 + 眨眼 + 头/眼跟鼠标）——
        Live2DPet _live;
        Bitmap _liveBmp;
        bool _liveReady;
        Motion3 _motion;              // pet.json 的 idleMotion；null = 不播动作
        double _motionStart;          // 动作开始的相位（秒），用来算淡入
        double _motionGap = 8.0;      // 播完停顿多久再播（秒）；pet.json 的 motionGap
        double _motionGapCur = 8.0;   // 本轮的停顿（带一点随机，别太机械）
        HashSet<string> _motionMute;  // 动作不许写的参数（关道具/关表情闪）；pet.json 的 motionMute
        Dictionary<string, float> _motionAdd;   // 动作播放期间强制打开的开关；pet.json 的 motionAdd
        int[] _orderBumpDs = new int[0];        // 抬手时要抬高的图层（按 cdi3 部件名找出来）
        int _orderBumpDelta = 300;              // 抬高多少 order（抬到胸口之上）
        const double MOTION_FADE = 1.2;   // 动作淡入/淡出秒数（避免突然跳一下）
        // 视线归一化半径：鼠标离桌宠中心多远算"满幅"。窗口本身只有 ~474px 宽，
        // 用窗宽的一半归一化会让鼠标一动就顶到 ±1（头钉死一边），所以改成固定的感知半径。
        const float GAZE_RADIUS_X = 520f;
        const float GAZE_RADIUS_Y = 420f;
        double _liveAt;             // 上次渲染 Live2D 的时刻
        double _liveStepMs = 33.0;  // Live2D 步长：33 = 30fps（默认保险），16 = 60fps（实测扛得住才升）
        double _blinkStart, _blinkUntil, _nextBlink;
        readonly Random _rnd = new Random();
        // 驱动管线（§10.26）：分级写参数 + 统一 commit 平滑
        readonly DriverPipeline _driver = new DriverPipeline();
        readonly DriverContext _driverCtx = new DriverContext();
        PoseStyle _curPose = new PoseStyle();
        double _lastLiveMs = -1.0;
        bool _driverBuilt;
        CubismPhysics _physics;      // 物理（null = 这个模型没有/解析失败/被关掉）
        // 用独立线程做节拍，而不是 WinForms Timer：WM_TIMER 会被消息循环合并，
        // 每一帧的实际周期变成「处理耗时 + 定时器间隔」，正好卡在 ~27ms（37fps）。
        System.Threading.Timer _pacer;
        System.Threading.Thread _vsyncThread;
        volatile bool _pacerStop;
        bool _timerPeriodActive;
        int _pending;               // 1 = 已排了一帧还没画完，避免堆积
        // 健康检查改为后台线程池定时器，禁止在 UI 线程同步调用 WebClient
        System.Threading.Timer _health;
        int _healthBusy;
        int _closing;
        readonly string _healthUrl;
        // 气泡：服务端存最近一句回复，这里轮询（桌宠不是网页，收不到 SSE）
        readonly string _stateUrl;
        System.Threading.Timer _statePoll;
        // 右键菜单：点一项就往这个地址 POST 一个动作名，具体做什么在服务端
        readonly string _actionUrl;
        ContextMenuStrip _menu;
        PetMenuRenderer _menuRenderer;
        // —— 触摸互动（Step 2.3：戳 / 摸头 / 拎起甩出）——
        readonly string _eventUrl;          // 互动事件发到这里（POST {"kind":...}）
        // —— 命令通道（Phase 3）：服务端在轮询响应头里下命令 ——
        readonly string _answerUrl;         // pet_ask 的选项答案发到这里（POST {"id","index"}）
        int _cmdSeq;                        // 执行到第几号；同一号只执行一次
        // —— 头顶输入条（Phase 4.6）：Enter 直接 POST /api/send ——
        readonly string _sendUrl;
        PetInputBar _input;
        // 平滑走位（pet_move_to）：按距离算时长，从当前位置走过去
        bool _gliding;
        Point _glideFrom, _glideTo;
        long _glideStart, _glideUntil;
        // 朝向与转身（预览页那套：原图朝左，往右走才镜像，240ms 扫过去、顺势下沉 5px）
        double _facing = 1;                 // 1 = 原样（朝左），-1 = 镜像（朝右）
        double _rigFacing = 1;              // 当前帧实际绘制朝向（含转身过渡）
        int _lastDrawX;
        int _lastDrawW;
        long _turnStart, _turnUntil;
        double _turnFrom = 1, _turnTo = 1;
        // 自主走动：待机够久就自己走一段（距离随机），不是被命令才动
        readonly Random _rng = new Random();
        bool _roamEnabled = true;           // 允许自主走动（来自 --pet-roam= 与右键菜单）
        ToolStripMenuItem _roamMenuItem;
        long _nextWanderAt;                 // 下一次允许自主走的时刻；long.MaxValue = 等这次走完
        bool _glideAuto;                    // 这次滑行是不是自主走的（决定速度）
        double _glideSpeedPx;               // 这次滑行用的速度（像素/秒），步频按它算
        readonly double _walkSpeedAuto = 115.0;   // 自主走：像素/秒（慢悠悠逛）
        readonly double _walkSpeedCmd = 200.0;    // 命令触发：稍快一点
        // 待机小表情（现有 5 套表情）
        static readonly string[] _idleExprs = { "开心", "害羞", "兴奋", "生气", "张嘴" };
        long _idleExprUntil;                // 当前这个小表情什么时候收
        string _idleExprId = "";
        string _lastIdleExpr = "";          // 避免连续两次同一个表情
        // 待机自动坐下（由轻量状态机统一驱动）
        bool _autoSit;
        // 轻量待机状态机（每 8~18 秒决策一次，不连续重复）
        enum IdleState { Wait, LookAround, Hop, IdleExpr, Sit, Drowse, Walk }
        IdleState _idleState = IdleState.Wait;
        IdleState _lastIdleState = IdleState.Wait;
        long _idleStateStartTicks;
        long _idleStateUntilTicks;
        long _idleNextDecisionTicks;
        long _drowseAtTicks;                // 坐下后切入打盹的时刻（0 = 本轮不打盹）
        double _drowseAlpha;                // 打盹进度 0..1（平滑闭眼 + 放慢呼吸 + 头微前倾 + Zzz）
        double _hopHeightDip = 20.0;
        bool _hopActive;
        int _hopBaseY;
        bool _hopTakenOff;
        bool _hopLanded;
        // 自然连眨状态（每次眨眼后 20% 概率 240ms 后连眨第二下）
        long _blinkStartTicks;
        long _blinkNextTicks;
        bool _blinkDoublePending;
        // 发呆眼神乱瞟（鼠标静止 >2s，每 2~4.5s 平滑切换视线与轻转头）
        Point _lastCursorScreen = Point.Empty;
        long _lastCursorMoveTicks;
        long _nextGlanceTicks;
        double _glanceEyeX, _glanceEyeY, _glanceHeadTilt;
        double _glanceTgtEyeX, _glanceTgtEyeY, _glanceTgtHeadTilt;
        // 姿势（pet_act）：空 = 站立；_poseUntil > 0 才自动恢复
        string _pose = "";
        long _poseUntil;
        // 姿势 → 表情/下沉/呼吸（来自模型目录的 pet.json；null = 用内置表）
        Dictionary<string, PoseSpec> _poseMap;
        // 转头幅度（默认 ±26°/±22°；模型可以在 pet.json 里用 maxAngleX/maxAngleY 收窄）
        float _maxAngleX = 26f, _maxAngleY = 22f;
        // 表情 / 口型（第二刀）：表情跟着姿势走；口型由 mouth 命令驱动一小段包络
        string _exprWant = "";
        double _mouthStart;
        int _mouthDur;
        // 提问卡（pet_ask）：不为空 = 头顶正在等主人点选项
        AskCard _ask;
        long _askUntil;
        AskLayout _askLayout;
        int _askHover = -1;
        // 生气时整条鱼染红：ColorMatrix 只改颜色，alpha 原样带过（透明像素还是透明）
        ImageAttributes _angryTint;
        bool _dragging;                     // 自己拖，不用系统拖标题栏（要算甩出速度）
        Point _downScreen, _downWindow;
        long _downTicks;
        int _dragMax;                       // 累计位移，用来区分「戳」和「拖」
        readonly List<long> _sampleTicks = new List<long>();
        readonly List<Point> _samplePos = new List<Point>();
        bool _flying;                       // 甩出去之后还在飞
        float _flyVx, _flyVy;
        long _flyLastTicks;
        int _flyBounces;
        int _anim;                          // 0 无 / 1 戳（挤压）/ 2 摸头（飘心）/ 3 摔晕（晃）
        long _animStart, _animUntil;
        int _patDir, _patSwings, _patLastX;
        long _patLastTicks;
        int _stateSeq;
        string _bubbleText = "";
        // 服务端发的状态标记（think/search/memory/look/work），空 = 空闲
        string _status = "";
        // 气泡内联表情（<开心>/<害羞>/<委屈>/<惊讶>）：气泡展示期间同步切换表情
        string _bubbleExpr = "";
        long _bubbleExprUntil;
        // 钟摆物理所需的水平加速度采样
        bool _physHasPrev;
        double _physPrevX;
        double _physPrevVx;
        // 悬停小按钮：悬停 0.25s 浮现、移开 0.4s 渐隐，和状态药丸共用底部那条带
        bool _hover;
        bool _buttonsVisible;
        long _hoverSinceTicks;
        long _buttonsHideTicks;
        long _hoverLastTicks;
        double _buttonsAlpha;
        Rectangle _btnType;
        Rectangle _btnVoice;
        long _bubbleUntilTicks;
        int _misses;
        // 服务端没了多少次（400ms 的 /api/pet/state 轮询失败计数）。
        // 为什么不信 _health 那个 3 秒的 WinForms Timer：WM_TIMER 优先级最低，60fps 重绘一多
        // 就被饿着 —— 实测托盘退出后桌宠要 9.7 秒才关（22:17:19 服务停 → 22:17:28 才关窗）。
        int _pollFails;
        // —— 位置存档（data\config\pet_pos.json）——
        // 只有"停稳 700ms"才写一次：拖动、甩出、走位过程中每帧都在动，边动边写没意义。
        Point _posSaved = Point.Empty;   // 已经落盘的位置
        Point _posSeen = Point.Empty;    // 这一轮看到的静止位置
        double _posAt;                   // 它是从什么时候开始不动的
        int _frames;
        double _workMs;              // 累计每帧绘制耗时，用来区分「画得慢」还是「拍得慢」
        int _pacerPeriodMs = 15;
        int _ticks;
        double _tickMs;              // 实测节拍间隔：验证定时器真的按预期触发
        long _lastTickTicks;
        readonly System.Diagnostics.Stopwatch _clock = System.Diagnostics.Stopwatch.StartNew();
        readonly System.Diagnostics.Stopwatch _fpsClock = System.Diagnostics.Stopwatch.StartNew();
        const int BUBBLE_MS = 7000;      // 一句话显示多久

        // 气泡度量（设备像素）：CSS 常数 × 真实 DPI，构造时算一次
        readonly float _fontMul;
        readonly float _widthMul;
        readonly float _scale;
        readonly BubbleMetrics _metrics;
        BubbleLayout _layout;

        // 呼吸周期与形变幅度来自 Breath（命令行可覆盖）。
        // 形变刻意做成**非等比**：横向微微撑开、纵向略压，再加一点下移 ——
        // 这是初版 WebView 版的观感（肚子起伏），等比缩放看起来只是"整体放大缩小"。
        readonly Breath _breath;

        /// <summary>
        /// 位置停稳 700ms 后写一次存档。拖动/甩出/滑走的过程中不写（每帧都在动）。
        /// 每帧调用，代价是两次比较。
        /// </summary>
        void MaybeSavePos(double ms)
        {
            if (_dragging || _flying || _gliding || _hopActive) { return; }
            Point here = Location;
            if (here == _posSaved) { return; }
            if (here != _posSeen)
            {
                _posSeen = here;
                _posAt = ms;
                return;
            }
            if (ms - _posAt < 700.0) { return; }
            if (WritePos(PosFile(), here.X, here.Y))
            {
                _posSaved = here;
                Log("pos saved " + here.X + "," + here.Y);
            }
        }

        /// <summary>模型 id → 绝对目录；空 / "__static__" / 目录不在 → null（走静态图）。</summary>
        static string ResolveModelDir(string modelId)
        {
            string id = (modelId ?? "").Trim();
            if (id.Length == 0 || id == "__static__") { return null; }
            foreach (char c in id)
            {
                // 只放行安全字符：这个值会拼进路径，别搞出 ..\..\
                if (!(char.IsLetterOrDigit(c) || c == '_' || c == '-')) { return null; }
            }
            string dir = Path.GetFullPath(Path.Combine(
                AppDomain.CurrentDomain.BaseDirectory, "..", "..", "assets", "live2d", id));
            return Directory.Exists(dir) ? dir : null;
        }

        public PetForm(
            Bitmap source, int fishWidth, int windowWidth,
            string healthUrl, string stateUrl, string actionUrl, string eventUrl,
            string answerUrl, string sendUrl, string title, Breath breath,
            float bubbleFont, float bubbleWidth, string modelDir, RigData rig, bool roamEnabled)
        {
            _source = source;
            _roamEnabled = roamEnabled;
            // 数据驱动形象（pet.data.json）：给了就用逐帧分件合成，不用静态图 / Live2D
            _rig = rig == null ? null : new RigAnimator(rig, Log);
            _healthUrl = healthUrl;
            _stateUrl = stateUrl;
            _actionUrl = actionUrl ?? "";
            _eventUrl = eventUrl ?? "";
            _answerUrl = answerUrl ?? "";
            _sendUrl = sendUrl ?? "";
            _breath = breath;
            _fontMul = bubbleFont > 0f ? bubbleFont : 1f;
            _widthMul = bubbleWidth > 0f ? bubbleWidth : 1f;
            // 进程一启动就已经是 SYSTEM_DPI_AWARE（链接 PresentationCore 的副作用），
            // 所以不用等句柄也能拿到正确的系统 DPI：这台机器 144
            _scale = DpiScale(IntPtr.Zero);
            _metrics = BubbleMetrics.Compute(_scale, _fontMul, _widthMul);
            // 必须给标题：宿主侧靠窗口标题等它出现（_wait_for_window 用 GetWindowText）
            Text = title;
            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            TopMost = true;
            StartPosition = FormStartPosition.Manual;
            // 窗口可以比鱼宽：气泡需要横向空间，鱼居中画在下面。
            // 第一版把窗口宽度锁死成鱼宽，气泡被挤成一条窄条、字小得看不清。
            int fishHeight;
            if (_rig != null && _rig.RawBox.Width > 0 && _rig.Box.Width > 0)
            {
                // 分件画布加了左右/顶部安全透明留白：按 _box.Width / _rawBox.Width 放大绘制框，
                // 让 pet_width 对应的仍是角色本体视觉宽度（不缩水），同时保持 _box 真实高宽比
                _fishWidth = (int)Math.Round(fishWidth * (double)_rig.Box.Width / _rig.RawBox.Width);
                fishHeight = (int)Math.Round(_fishWidth * (double)_rig.Box.Height / _rig.Box.Width);
                Log(string.Format("rig padded draw: bodyW={0} -> draw={1}x{2}", fishWidth, _fishWidth, fishHeight));
            }
            else
            {
                _fishWidth = fishWidth;
                fishHeight = (int)Math.Round((double)fishWidth * source.Height / source.Width);
            }
            // Live2D 优先：模型就绪就把鱼高换成模型渲染高度
            _live = new Live2DPet();
            string liveDir = ResolveModelDir(modelDir);
            // 姿势 → 表情的表跟着模型走（pet.json）；没有就返 null，用内置那张 DS 专用的
            _poseMap = ReadPoseMap(liveDir, Log);
            // 转头幅度（默认 ±26°/±22°，模型可在 pet.json 里收窄）
            _maxAngleX = ReadFloat(liveDir, "maxAngleX", 26f);
            _maxAngleY = ReadFloat(liveDir, "maxAngleY", 22f);
            // 光栅化条带数（pet.json 的 "bands"）：0/缺省 = 自动（min(核数,16)），1 = 串行。
            // 输出逐像素与串行一致，只影响速度/CPU 占用；机器吃力就调小。
            int bands = (int)ReadFloat(liveDir, "bands", 0f);
            if (bands >= 0) { Live2DPet.BandCount = bands; }
            // 物理输出参数：这些由 physics3.json 驱动，手写会被物理覆盖 —— 记录并告警（不拦）
            string[] physOut = ReadPhysicsOutputs(liveDir);
            if (physOut.Length > 0)
            {
                _driver.SetPhysicsOutputs(physOut);
                string brief = physOut.Length > 6
                    ? string.Join(" ", physOut, 0, 6) + " …共 " + physOut.Length + " 个"
                    : string.Join(" ", physOut);
                Log("live2d 物理输出：" + brief);
            }
            // 上限 = 屏幕工作区减去气泡区：高瘦模型（全身像）会被自动缩到装得下
            int liveMax = Screen.PrimaryScreen.WorkingArea.Height - _metrics.Area - 16;
            if (liveDir != null && _live.Load(liveDir, fishWidth, liveMax, Log))
            {
                _liveReady = true;
                fishHeight = _live.Height;
                _liveBmp = new Bitmap(_live.Width, _live.Height, PixelFormat.Format32bppPArgb);
                Log("桌宠形象：Live2D " + Path.GetFileName(liveDir) + "（" + _live.Width + "x" + _live.Height + "）");
                // 只压模型自己声明的道具参数（pet.json 的 hideParameters），不再全量压
                string[] hide = ReadStringList(liveDir, "hideParameters");
                if (hide.Length > 0)
                {
                    int n = _live.HideParameters(hide);
                    Log("live2d 隐藏参数 " + n + "/" + hide.Length + " 个：" + string.Join(" ", hide));
                }
                // 藏掉点名的 drawable（模型自带的静态标记网格：没有参数能关，只能按索引藏）
                int[] hideDrawables = ReadIntList(liveDir, "hideDrawables");
                if (hideDrawables.Length > 0)
                {
                    int n = _live.HideDrawables(hideDrawables);
                    Log("live2d 隐藏 drawable " + n + "/" + hideDrawables.Length + " 个："
                        + string.Join(" ", Array.ConvertAll(hideDrawables, v => v.ToString())));
                }
                // 物理：C 版 core 不带物理，按官方 CubismPhysics 算法自己算（physics.cs）。
                // 每帧在 csmUpdateModel 之前写输出参数，头发的形变才会跟着动。
                AttachPhysics(liveDir);
                AttachMotion(liveDir);
                // 画布留白：模型自带 canvas 只是静止姿势的包围盒，尾巴/头发一摆就出框被裁。
                // pet.json 的 canvasPad 可调（0 = 不留白，0.12 = 每边 12%）。
                Live2DPet.CanvasPad = ReadFloat(liveDir, "canvasPad", 0.08f);
                // 驱动管线：装阶段并落一行日志 —— 上次就是这里漏了调用，
                // 导致鼠标跟随/呼吸/眨眼/动作全部静默失效（见 TickLive 的注释）。
                BuildDriverStages();
                Log("live2d 驱动管线 " + _driver.StageCount + " 级：" + string.Join(" ", _driver.StageNames));
            }
            else
            {
                Log("Live2D 不可用，退回静态图：" + _live.LastError);
                _live = null;
            }
            _fishHeight = fishHeight;
            int width = Math.Max(Math.Max(_fishWidth, windowWidth), _metrics.WindowWidth(_fishWidth));
            Rectangle work = Screen.PrimaryScreen.WorkingArea;
            Width = Math.Min(width, work.Width);
            Height = fishHeight + _metrics.Area;
            // 上次拖到哪儿就回哪儿（没有存档 = 和以前一样，底部居中）
            int savedX, savedY;
            if (TryReadPos(PosFile(), out savedX, out savedY))
            {
                // 按「看得见的模型」夹，不是按整窗：窗口顶部是气泡区、四周还有画布留白
                // （canvasPad），用户摆的是"鱼"的位置。按整窗夹会把鱼往上顶 ——
                // 2026-11-06 修的"每次重启往上偏移"就是这个：存档 y=809 被夹成 713。
                int insetX = 0, insetY = 0;
                if (_liveReady && _live != null)
                {
                    float pad = Live2DPet.CanvasPad;
                    if (pad > 0f)
                    {
                        insetX = (int)Math.Round(pad * _live.Width);
                        insetY = (int)Math.Round(pad * _live.Height);
                    }
                }
                Location = ClampVisible(savedX, savedY, Width, Height, insetX, insetY);
                _posSaved = Location;
                Log("pos restored " + Location.X + "," + Location.Y +
                    "（存档 " + savedX + "," + savedY + "；留白 " + insetX + "x" + insetY + "）");
            }
            else
            {
                Location = new Point(
                    work.Left + (work.Width - Width) / 2,
                    work.Bottom - Height - 12);
                _posSaved = Location;
            }
            // 画布 = 常驻 DIB。GDI+ 直接往里画，UpdateLayeredWindow 直接用同一块内存，
            // 每帧不再新建位图（第一版每帧 GetHbitmap 分配 ~370KB，是掉帧主因）。
            int stride = Width * 4;
            var bmi = new BITMAPINFO();
            bmi.bmiHeader.biSize = (uint)Marshal.SizeOf(typeof(BITMAPINFOHEADER));
            bmi.bmiHeader.biWidth = Width;
            bmi.bmiHeader.biHeight = -Height;   // 负值 = 自上而下
            bmi.bmiHeader.biPlanes = 1;
            bmi.bmiHeader.biBitCount = 32;
            bmi.bmiHeader.biCompression = 0;    // BI_RGB
            IntPtr bits;
            _dib = CreateDIBSection(IntPtr.Zero, ref bmi, DIB_RGB_COLORS, out bits, IntPtr.Zero, 0);
            if (_dib == IntPtr.Zero || bits == IntPtr.Zero)
            {
                throw new InvalidOperationException("CreateDIBSection failed");
            }
            _canvas = new Bitmap(Width, Height, stride, PixelFormat.Format32bppPArgb, bits);
            // 常驻内存 DC 并预先选入 _dib：每帧只调用 UpdateLayeredWindow，避免 60 次/秒内核对象创建销毁
            IntPtr initScreenDc = GetDC(IntPtr.Zero);
            try
            {
                _memDc = CreateCompatibleDC(initScreenDc);
                if (_memDc != IntPtr.Zero)
                {
                    _oldDib = SelectObject(_memDc, _dib);
                }
            }
            finally
            {
                ReleaseDC(IntPtr.Zero, initScreenDc);
            }
            // 呼吸只在 1.5% 范围里缩放，2× 预缩放足够，边缘也不会糊；
            // 关键是每帧不用再碰 4M 像素的原图。只存鱼，不含头顶气泡区。
            _prescaled = new Bitmap(_fishWidth * 2, _fishHeight * 2, PixelFormat.Format32bppPArgb);
            using (var g = Graphics.FromImage(_prescaled))
            {
                g.InterpolationMode = InterpolationMode.HighQualityBicubic;
                g.PixelOffsetMode = PixelOffsetMode.HighQuality;
                g.CompositingMode = CompositingMode.SourceCopy;
                g.DrawImage(source, new Rectangle(0, 0, _fishWidth * 2, _fishHeight * 2));
            }

            _pacerPeriodMs = 16;
        }

        protected override CreateParams CreateParams
        {
            get
            {
                CreateParams cp = base.CreateParams;
                cp.ExStyle |= WS_EX_LAYERED | WS_EX_TOOLWINDOW;   // 分层 + 不进 Alt-Tab
                return cp;
            }
        }

        protected override void OnLoad(EventArgs e)
        {
            base.OnLoad(e);
            RenderFrame();
            _lastTickTicks = _clock.ElapsedTicks;
            StartPacer();
            // 气泡轮询：400ms 一次，比 SSE 慢但够用，且不用给桌宠开 HTTP 服务端
            if (_stateUrl.Length > 0)
            {
                _statePoll = new System.Threading.Timer(delegate { PollState(); }, null, 800, 400);
            }
            // 健康检查：3000ms 一次跑在后台线程池，避免阻塞 UI 渲染
            if (_healthUrl.Length > 0)
            {
                _health = new System.Threading.Timer(delegate { CheckHealth(); }, null, 3000, 3000);
            }
            Log(string.Format(
                "pet window ready {0}x{1} at {2},{3}",
                Width, Height, Location.X, Location.Y));
            // 这两行是「量出来」的证据：DeviceDpi 与真实 DPI 各是多少、气泡按哪个算
            Log(DpiReport(Handle, DeviceDpi));
            Log(_metrics.Describe());
            float winScale = DpiScale(Handle);
            if (Math.Abs(winScale - _scale) > 0.01f)
            {
                Log(string.Format(
                    "dpi mismatch: ctor={0:0.00} window={1:0.00}（气泡仍按 ctor 的算）",
                    _scale, winScale));
            }
        }

        /// <summary>优先用 DwmFlush 对齐 VSync；失败时回退 timeBeginPeriod(1) + 16ms 定时。</summary>
        void StartPacer()
        {
            bool dwmOk = false;
            try { dwmOk = DwmFlush() == 0; }
            catch { dwmOk = false; }
            if (dwmOk)
            {
                _pacerStop = false;
                _vsyncThread = new System.Threading.Thread(VsyncPacerLoop);
                _vsyncThread.IsBackground = true;
                _vsyncThread.Name = "PetVsyncPacer";
                _vsyncThread.Start();
                Log("pacer: DwmFlush VSync");
                return;
            }
            StartFallbackTimerPacer();
        }

        void StartFallbackTimerPacer()
        {
            if (_pacer != null || _pacerStop) { return; }
            if (!_timerPeriodActive)
            {
                try { _timerPeriodActive = timeBeginPeriod(1) == 0; }
                catch { _timerPeriodActive = false; }
            }
            _pacer = new System.Threading.Timer(OnPacer, null, 0, _pacerPeriodMs);
            Log("pacer: fallback timer " + _pacerPeriodMs + "ms (timeBeginPeriod=" + _timerPeriodActive + ")");
        }

        void VsyncPacerLoop()
        {
            double freq = System.Diagnostics.Stopwatch.Frequency;
            long lastEmit = _clock.ElapsedTicks;
            while (!_pacerStop)
            {
                int hr;
                try { hr = DwmFlush(); }
                catch { hr = -1; }
                if (_pacerStop) { break; }
                if (hr != 0)
                {
                    Log("DwmFlush failed hr=" + hr + ", switching to timer fallback");
                    StartFallbackTimerPacer();
                    break;
                }
                long now = _clock.ElapsedTicks;
                // 高刷屏（120Hz/144Hz/240Hz）按约 13.5ms 下限分频，保持 60~72fps 且不空转 CPU
                if ((now - lastEmit) * 1000.0 / freq < 13.5) { continue; }
                lastEmit = now;
                OnPacer(null);
            }
        }

        void StopPacer()
        {
            _pacerStop = true;
            if (_pacer != null) { _pacer.Dispose(); _pacer = null; }
            if (_timerPeriodActive)
            {
                _timerPeriodActive = false;
                try { timeEndPeriod(1); } catch { }
            }
        }

        /// <summary>节拍线程：只负责把一个「该画了」排到 UI 线程，上一帧没画完就跳过。</summary>
        void OnPacer(object state)
        {
            long now = _clock.ElapsedTicks;
            _ticks += 1;
            _tickMs += (now - _lastTickTicks) * 1000.0 / System.Diagnostics.Stopwatch.Frequency;
            _lastTickTicks = now;
            if (System.Threading.Interlocked.Exchange(ref _pending, 1) == 1)
            {
                return;
            }
            try
            {
                BeginInvoke((Action)delegate
                {
                    try { RenderFrame(); }
                    finally { System.Threading.Volatile.Write(ref _pending, 0); }
                });
            }
            catch (InvalidOperationException)
            {
                System.Threading.Volatile.Write(ref _pending, 0);   // 窗口已销毁
            }
        }

        /// <summary>
        /// 画一帧。相位按**真实经过时间**算，不用"每帧加固定量"——
        /// 定时器抖动不会累积成整体变速，掉帧只表现为少画几帧，不会越跑越快/越慢。
        /// 形变复刻初版 CSS：横向撑开、纵向压一点、整体下移，底边基本不动。
        /// </summary>
        void RenderFrame()
        {
            long started = _clock.ElapsedTicks;   // 只用来量耗时，不影响相位
            // 甩出去之后每帧要挪窗口，所以放在画面计算之前
            UpdateFlight();
            UpdateGlide();
            MaybeWander();          // 待机够久就自己走一段（随机距离、会转身）
            UpdateExpiry();
            MaybeSavePos(_clock.Elapsed.TotalMilliseconds);
            float animSx, animSy;
            int shakeX;
            double heartsT;
            UpdateAnim(out animSx, out animSy, out shakeX, out heartsT);

            PoseStyle pose = PoseStyle.For(_pose, _clock.Elapsed.TotalMilliseconds, _liveReady, _poseMap);
            // 睡着时呼吸放慢（乘倍率），其它姿势 1.0 = 原来的节奏
            double period = Math.Max(400.0, _breath.PeriodMs * pose.BreathMul);
            double phase = (_clock.Elapsed.TotalMilliseconds % period) / period;
            float s = (float)Math.Sin(phase * Math.PI * 2);   // -1..1
            float scaleX = (1f + _breath.Widen * s) * animSx * pose.ScaleX;
            float scaleY = (1f - _breath.Shorten * s) * animSy * pose.ScaleY;
            if (_rig != null)
            {
                // 分件动画自己在画布坐标里做呼吸/摆动，这里只保留抖动（不然会叠两次呼吸）
                scaleX = animSx;
                scaleY = animSy;
            }
            int drop = (int)Math.Round(_breath.Drop * s);
            int drawW = (int)Math.Round(_fishWidth * scaleX);
            int drawH = (int)Math.Round(_fishHeight * scaleY);
            int drawX = (Width - drawW) / 2 + shakeX + (int)Math.Round(pose.ShiftFrac * drawW);
            // 底部留出下移的余量，保证任何相位都不会被窗口下边界裁掉
            int drawY = Height - drawH - _breath.Drop + drop - (int)Math.Round(pose.LiftFrac * drawH);
            if (_liveReady)
            {
                // Live2D 自己会呼吸，姿势也不再缩放整条鱼（第二刀）：
                // 这里只叠"下沉 / 上抬 / 横向抖"，表情和呼吸倍率在 TickLive 里交给模型。
                // 宽高用模型自己的（高瘦模型会被 screen 高度钳窄，跟 _fishWidth 不是一回事）
                drawW = _live.Width;
                drawH = _live.Height;
                drawX = (Width - drawW) / 2 + shakeX + (int)Math.Round(pose.ShiftFrac * drawW);
                drawY = Height - drawH - (int)Math.Round(pose.LiftFrac * drawH)
                        + (int)Math.Round(pose.SinkFrac * drawH);
            }

            using (var g = Graphics.FromImage(_canvas))
            {
                g.Clear(Color.Transparent);
                // 从 2× 预缩放图取，双线性就够（源和目标只差 1.5%）
                g.InterpolationMode = InterpolationMode.Bilinear;
                g.PixelOffsetMode = PixelOffsetMode.Half;
                g.SmoothingMode = SmoothingMode.None;
                g.CompositingMode = CompositingMode.SourceCopy;
                if (_liveReady)
                {
                    TickLive(pose);
                    // 原尺寸贴上去：DrawImageUnscaled 比带矩形的 DrawImage 少一次缩放采样
                    g.DrawImageUnscaled(_liveBmp, drawX, drawY);
                }
                else if (_rig != null)
                {
                    _lastDrawX = drawX;
                    _lastDrawW = drawW;
                    DrawRig(g, drawX, drawY, drawW, drawH);
                    if (_drowseAlpha > 0.05)
                    {
                        PaintDrowseZzz(g, new Rectangle(drawX, drawY, drawW, drawH), _drowseAlpha, _clock.Elapsed.TotalSeconds);
                    }
                }
                else
                {
                    DrawFish(g, pose, drawX, drawY, drawW, drawH);
                    // 姿势的装饰（害羞的腮红记号 / 睡着的小 z）只落在鱼头顶的空白处
                    if (pose.Any)
                    {
                        PaintPoseExtras(g, pose, new Rectangle(drawX, drawY, drawW, drawH), _scale);
                    }
                }
                // 鱼画完了才能判悬停（分层窗的命中测试就是看 alpha，跟这里完全一致）
                UpdateHover();
                Point cp = PointToClient(Cursor.Position);
                bool upper = _hover && cp.Y >= 0 && cp.Y < _metrics.Area + _fishHeight / 2;
                UpdatePat(cp, upper);
                if (_ask != null)
                {
                    // 提问卡占掉整条气泡带：状态药丸和悬停按钮都让位，别打架
                    UpdateAskHover(cp);
                    PaintAskCard(g, _askLayout, _askHover);
                }
                else
                {
                    // 有状态药丸时气泡整体上移，别叠在一起
                    int reserved = _status.Length > 0 ? _metrics.PillH + _metrics.PillGap : 0;
                    // 复用同一个 Graphics：每帧少建一次 GDI+ 上下文
                    PaintBubble(g, reserved);
                    if (_buttonsAlpha > 0.02)
                    {
                        LayoutButtons();
                        PaintHoverButtons(g);
                    }
                    else if (_status.Length > 0)
                    {
                        PaintStatus(g, _metrics, Width, _metrics.Area, _status);
                    }
                }
                if (heartsT >= 0)
                {
                    PaintHearts(g, heartsT);
                }
            }
            ApplyLayered();

            _frames += 1;
            _workMs += (_clock.ElapsedTicks - started) * 1000.0 / System.Diagnostics.Stopwatch.Frequency;
            if (_fpsClock.ElapsedMilliseconds >= 5000)
            {
                double avgWork = _frames > 0 ? _workMs / _frames : 0.0;
                // 顺手把"现场数值"打出来：排查"鼠标跟随/动作有没有生效"时不用再猜
                string diag = "";
                if (_live != null && _liveReady)
                {
                    diag = string.Format(
                        " gaze=({0:0.00},{1:0.00}) ParamAngleX={2:0.0} AngleX={3:0.0} eye=({4:0.0},{5:0.0})"
                        + " maxA=({6:0.#},{7:0.#}) tgtAngleX={8:0.0} tgtEyeX={9:0.0} sup={10} bands={11}{12}{13}",
                        _driverCtx.Nx, _driverCtx.Ny,
                        _live.Peek("ParamAngleX"), _live.Peek("AngleX"),
                        _live.Peek("ParamEyeBallX"), _live.Peek("ParamEyeBallY"),
                        _maxAngleX, _maxAngleY,
                        _driver.Current("AngleX"), _driver.Current("ParamEyeBallX"),
                        _live.SuppressedWrites, Live2DPet.BandCount,
                        _motion != null ? " motion=" + _motion.Name : " motion=(none)",
                        _live.LastBandError != null ? " bandErr=" + _live.LastBandError : "");
                }
                Log(string.Format(
                    "pet fps={0:0.0} (frames={1}) work={2:0.0}ms tick={3:0.0}ms live={4}{5}",
                    _frames * 1000.0 / _fpsClock.ElapsedMilliseconds,
                    _frames,
                    avgWork,
                    _ticks > 0 ? _tickMs / _ticks : 0.0,
                    _liveStepMs < 20.0 ? "60fps" : "30fps",
                    diag));
                AdaptLiveRate(avgWork);
                _frames = 0;
                _workMs = 0;
                _ticks = 0;
                _tickMs = 0;
                _fpsClock.Restart();
            }
        }

        /// <summary>
        /// 30fps ↔ 60fps 自适应。看的是一帧**总共**花多久（work 平均），不是 Live2D 单独多久 ——
        /// 60fps 的预算是 16.6ms，得留 2ms 给系统抖动，所以：>15ms 退回 30fps，<13ms 才升 60fps。
        /// 13~15ms 之间不动（滞回区），避免来回抖。启动时是 30fps，跑满 5 秒才做第一次判断。
        /// </summary>
        void AdaptLiveRate(double avgWorkMs)
        {
            double want = _liveStepMs;
            if (avgWorkMs > 15.0) { want = 33.0; }
            else if (avgWorkMs < 13.0) { want = 16.0; }
            if (Math.Abs(want - _liveStepMs) < 0.5) { return; }
            _liveStepMs = want;
            Log(string.Format(
                "live2d 切到 {0}fps（平均一帧 {1:0.0}ms，60fps 的预算是 16.6ms）",
                want < 20.0 ? 60 : 30, avgWorkMs));
        }

        /// <summary>
        /// 画鱼本体（带姿势）。逻辑放在外层静态方法里，离线预览工具画的才是屏幕上那一份像素。
        /// </summary>
        /// <summary>
        /// 挂动作：pet.json 里 "idleMotion": "脱捕" → 加载 Animation/脱捕.motion3.json，循环播放。
        /// 不给这个字段就不播（老行为）。角度曲线按 maxAngleX/Y 压缩，见 Motion3 的注释。
        /// </summary>
        void AttachMotion(string liveDir)
        {
            if (string.IsNullOrEmpty(liveDir) || _live == null) { return; }
            string name = null;
            try
            {
                string petJson = Path.Combine(liveDir, "pet.json");
                if (File.Exists(petJson))
                {
                    string json = File.ReadAllText(petJson, Encoding.UTF8);
                    name = Live2DPet.ObjString(json, "idleMotion");
                    float gap;
                    if (Live2DPet.ObjFloatOr(json, "motionGap", out gap) && gap >= 0f) { _motionGap = gap; }
                    string mute = Live2DPet.ObjString(json, "motionMute");
                    if (!string.IsNullOrEmpty(mute))
                    {
                        _motionMute = new HashSet<string>(StringComparer.Ordinal);
                        foreach (string part in mute.Split(','))
                        {
                            string s = part.Trim();
                            if (s.Length > 0) { _motionMute.Add(s); }
                        }
                    }
                    // motionAdd: "Movement2=1,ParamX=0.5" —— 动作播放期间强制写的开关
                    string add = Live2DPet.ObjString(json, "motionAdd");                    if (!string.IsNullOrEmpty(add))
                    {
                        _motionAdd = new Dictionary<string, float>(StringComparer.Ordinal);
                        foreach (string part in add.Split(','))
                        {
                            string s = part.Trim();
                            int eq = s.IndexOf('=');
                            if (eq <= 0) { continue; }
                            float v;
                            if (float.TryParse(s.Substring(eq + 1).Trim(), NumberStyles.Float,
                                CultureInfo.InvariantCulture, out v))
                            {
                                _motionAdd[s.Substring(0, eq).Trim()] = v;
                            }
                        }
                    }
                }
            }
            catch { }
            if (string.IsNullOrEmpty(name)) { return; }

            // 抬手时要抬高的图层：按 cdi3 的部件名找（例如 "手臂" → 前臂那 20 层）。
            // 模型里前臂画在胸口之前，抬手就被上半身挡住；只能在抬手期间临时抬高。
            try
            {
                string petJson2 = Path.Combine(liveDir, "pet.json");
                if (File.Exists(petJson2))
                {
                    string j2 = File.ReadAllText(petJson2, Encoding.UTF8);
                    string bumpParts = Live2DPet.ObjString(j2, "orderBumpParts");
                    if (!string.IsNullOrEmpty(bumpParts))
                    {
                        float delta;
                        if (!Live2DPet.ObjFloatOr(j2, "orderBumpDelta", out delta) || delta <= 0f) { delta = 300f; }
                        _orderBumpDelta = (int)delta;
                        _orderBumpDs = _live.DrawablesInParts(bumpParts);
                        Log("live2d 图层抬升：部件「" + bumpParts + "」共 " + _orderBumpDs.Length
                            + " 层，抬手时 +" + _orderBumpDelta + "（画到胸口之上）");
                    }
                }
            }
            catch { }

            try
            {
                string dir = Path.Combine(liveDir, "Animation");
                if (!Directory.Exists(dir)) { Log("live2d 动作：没有 Animation 目录"); return; }
                string file = Path.Combine(dir, name);
                if (!file.EndsWith(".motion3.json", StringComparison.OrdinalIgnoreCase)) { file += ".motion3.json"; }
                if (!File.Exists(file))
                {
                    Log("live2d 动作：找不到 " + Path.GetFileName(file));
                    return;
                }
                float limX = _maxAngleX, limY = _maxAngleY;
                var m = new Motion3();
                if (!m.Load(file, name, delegate(string id)
                {
                    if (string.Equals(id, "AngleX", StringComparison.Ordinal)) { return limX; }
                    if (string.Equals(id, "AngleY", StringComparison.Ordinal)) { return limY; }
                    if (string.Equals(id, "AngleZ", StringComparison.Ordinal)) { return limX; }
                    return 0f;      // 不限
                }))
                {
                    Log("live2d 动作解析失败：" + m.LastError);
                    return;
                }
                _motion = m;
                _motionStart = 0.0;
                _motionGapCur = _motionGap;
                Log("live2d 动作 " + name + "：" + m.CurveCount + " 条曲线，时长 "
                    + m.Duration.ToString("0.00") + "s，每遍之间停 "
                    + _motionGap.ToString("0.#") + "s（±30% 随机）"
                    + (_motionMute != null ? "，屏蔽 " + _motionMute.Count + " 个参数" : "")
                    + "（角度曲线压到 ±" + limX.ToString("0") + "° 以内）");
            }
            catch (Exception ex)
            {
                Log("live2d 动作挂了：" + ex.GetType().Name + " " + ex.Message);
                _motion = null;
            }
        }

        /// <summary>
        /// 挂物理：读 physics3.json → CubismPhysics → 挂到 _live.PreUpdate。
        /// pet.json 里写 "physics": 0 可以关掉（默认开）。
        /// </summary>
        void AttachPhysics(string liveDir)
        {
            if (string.IsNullOrEmpty(liveDir)) { return; }
            if (ReadFloat(liveDir, "physics", 1f) < 0.5f) { Log("live2d 物理：pet.json 关掉了"); return; }
            try
            {
                string[] files = Directory.GetFiles(liveDir, "*.physics3.json");
                if (files.Length == 0) { Log("live2d 物理：这个模型没有 physics3.json"); return; }
                string json = File.ReadAllText(files[0], Encoding.UTF8);
                var physics = new CubismPhysics();
                if (!physics.Load(json, delegate(string id) { return _live.ParamIndexOf(id); }))
                {
                    Log("live2d 物理解析失败：" + physics.LastError);
                    return;
                }
                _physics = physics;
                _live.PreUpdate = delegate(double dt) { _physics.Step(_live, dt); };
                Log("live2d 物理 " + physics.SettingCount + " 组（输入 " + physics.InputCount
                    + " / 输出 " + physics.OutputCount + "）");
                // 这个模型是 VTube 导出的：ParamAngleX/Y/Z 是**物理输出**，驱动写它们会被
                // PreUpdate 立刻覆盖（鼠标跟随"没反应"就是这么来的）。改写源头 AngleX/Y/Z，
                // 物理再算回来，挂在角度上的尾巴/头发次级链也就跟着动了。
                string[] angled = { "ParamAngleX", "ParamAngleY", "ParamAngleZ" };
                for (int ai = 0; ai < angled.Length; ai++)
                {
                    string src = physics.SourceFor(angled[ai]);
                    if (src == null) { continue; }
                    if (_live.ParamIndexOf(src) < 0) { continue; }
                    _live.SetParamRedirect(angled[ai], src);
                    Log("live2d 角度改投：" + angled[ai] + " → " + src + "（前者是物理输出，直写会被覆盖）");
                }
            }
            catch (Exception ex)
            {
                Log("live2d 物理挂了：" + ex.GetType().Name + " " + ex.Message);
                _physics = null;
            }
        }

        /// <summary>
        /// 建驱动管线（只建一次）。分级照「鲸语」的 DriverPipeline：
        ///   idle(10) 呼吸 → gaze(20) 眼球 → pose(30) 头身角度 → blink(40) 眨眼。
        /// blink 用 SetIfFree：谁在前面显式占了眼睛（表情/姿势），眨眼就让路。
        /// </summary>
        /// <summary>
        /// 角度参数"叠加写"：动作可能已经在 AngleX 里放了基础值（物理输出会被改投到那里，
        /// 见 AttachPhysics），鼠标跟随应该叠在它上面，而不是整块覆盖。
        /// 没有改投、也没有动作时，base 为 0，行为和以前完全一样。
        /// </summary>
        void AddAngle(DriverContext c, string param, float delta)
        {
            string key = param;
            if (_live != null)
            {
                string r = _live.RedirectOf(param);
                if (r != null) { key = r; }
            }
            float baseV;
            if (!c.Target.TryGetValue(key, out baseV)) { baseV = 0f; }
            c.Set(key, baseV + delta);
        }

        void BuildDriverStages()
        {            if (_driverBuilt) { return; }
            _driverBuilt = true;

            // 动作（motion3）：最低优先级，谁都能盖它 —— 它只是"背景里在动"。
            // 放在 idle 之前，所以呼吸/眨眼/鼠标跟随照旧压得住它。
            // 节奏：播一遍 → 淡出 → 静默 gap 秒 → 再播（不再无缝循环，否则像多动症）。
            _driver.Add("motion", 5, delegate(DriverContext c)
            {
                if (_motion == null) { return; }
                double now = c.Phase;
                double t = now - _motionStart;
                if (t < 0.0) { return; }
                double dur = _motion.Duration;
                if (dur <= 0.0) { return; }
                if (t >= dur + _motionGapCur)
                {
                    _motionStart = now;
                    // 下一轮停顿抖一下（±30%），免得节拍太机械
                    _motionGapCur = _motionGap * (0.7 + 0.6 * _rnd.NextDouble());
                    t = 0.0;
                }
                double w;
                if (t < MOTION_FADE) { w = t / MOTION_FADE; }
                else if (t < dur) { w = 1.0; }
                else if (t < dur + MOTION_FADE) { w = 1.0 - (t - dur) / MOTION_FADE; }
                else { w = 0.0; }          // 静默段：把参数写回默认，保持站立
                double local = t < dur ? t : dur;
                _motion.Sample(local, delegate(string id, float v)
                {
                    if (_motionMute != null && _motionMute.Contains(id)) { return; }
                    int idx = _live != null ? _live.ParamIndexOf(id) : -1;
                    if (idx < 0) { return; }
                    float def = _live.ParamDefaultAt(idx);
                    c.SetIfFree(id, (float)(def + (v - def) * w));
                });
                // 动作播放期间强制打开的开关（pet.json 的 motionAdd，例如 Movement2=1）。
                // 这个模型有两套手：默认手（order 73~95，在身体后面）和「举手」层（order 675~680，
                // 画在最上面）。动作把手臂抬起来时，只有打开这个开关手才会跑到身体前面。
                if (w > 0.0 && _motionAdd != null && _motionAdd.Count > 0)
                {
                    foreach (KeyValuePair<string, float> kv in _motionAdd) { c.SetIfFree(kv.Key, kv.Value); }
                }
                // 抬手时把前臂层抬到胸口之上（不然前臂被上半身挡住）；
                // 手臂放下（w=0，含每遍之间的停顿）就恢复，保持"自然下垂时手在身后"。
                if (_orderBumpDs.Length > 0) { _live.SetOrderBoost(w > 0.0 ? _orderBumpDs : null, _orderBumpDelta); }
            });

            _driver.Add("idle", 10, delegate(DriverContext c)
            {
                double period = Math.Max(400.0, 3500.0 * _curPose.BreathMul);
                double ph = (c.Phase * 1000.0 % period) / period;
                c.Set("ParamBreath", (float)(0.5 + 0.5 * Math.Sin(ph * Math.PI * 2)));
            });

            _driver.Add("gaze", 20, delegate(DriverContext c)
            {
                c.Set("ParamEyeBallX", c.Nx * 0.9f);
                c.Set("ParamEyeBallY", -c.Ny * 0.9f);
            });

            _driver.Add("pose", 30, delegate(DriverContext c)
            {
                // 转头幅度默认 ±26°；模型可以在 pet.json 里用 maxAngleX/maxAngleY 收窄
                // （example_model_full 的脸皮蒙版过了 ±20° 会滑开，见 HANDOFF §10.23）。
                // 用"叠在已有值上"而不是直接盖：动作（motion）也在写这批角度参数，
                // 直接盖会把动作的头摆整块抹掉。
                AddAngle(c, "ParamAngleX", c.Nx * _maxAngleX);
                AddAngle(c, "ParamAngleY", -c.Ny * _maxAngleY);
                AddAngle(c, "ParamAngleZ", c.Nx * -4f);
            });

            _driver.Add("blink", 40, delegate(DriverContext c)
            {
                double ms = c.Phase * 1000.0;
                if (_nextBlink <= 0.0) { _nextBlink = ms + 1200 + _rnd.Next(2000); }
                if (ms >= _nextBlink)
                {
                    _blinkStart = ms;
                    _blinkUntil = ms + 160.0;
                    _nextBlink = ms + 2500 + _rnd.Next(4000);
                }
                float eye = 1f;
                if (ms < _blinkUntil)
                {
                    double t = (ms - _blinkStart) / 160.0;
                    eye = (float)Math.Abs(1.0 - 2.0 * t);   // 1 → 0 → 1
                }
                c.SetIfFree("ParamEyeLOpen", eye);
                c.SetIfFree("ParamEyeROpen", eye);
            });
        }

        /// <summary>
        /// Live2D：待机 = 呼吸 + 眨眼 + 头/眼跟鼠标；第二刀再加表情和口型。
        /// 30fps（软件光栅化 420px 约 19ms）。
        ///
        /// **顺序**（见 live2d.cs 文件头）：
        ///   ① SetExpression + BeginFrame（表情）→ ② 驱动管线（呼吸/眼球/角度/眨眼）
        ///   → ③ 口型 → ④ Tick。
        /// ① 必须在 ② 之前：表情占住的参数（调皮的右眼、晕晕的眯眼）靠 Set() 让路保住。
        /// </summary>
        void TickLive(PoseStyle pose)
        {
            // 驱动管线必须先建起来。**这里曾经漏了调用**：BuildDriverStages() 只有定义、
            // 没有任何地方调用，于是 _driver 里一个阶段都没有 → 鼠标跟随 / 呼吸 / 眨眼 /
            // 动作全部静默失效（模型只剩默认姿势 + 表情 + 物理）。
            // 放在这里而不是构造里：无论从哪条路径进到渲染循环，都保证阶段已装好。
            if (!_driverBuilt) { BuildDriverStages(); }

            double ms = _clock.Elapsed.TotalMilliseconds;
            if (ms - _liveAt < _liveStepMs) { return; }   // 30fps / 60fps 自适应节流
            _liveAt = ms;

            // ① 表情：姿势换了才换表情（200ms 交叉淡入淡出在 BeginFrame 里走）
            string want = pose.Expression ?? "";
            if (!string.Equals(want, _exprWant, StringComparison.Ordinal))
            {
                _exprWant = want;
                _live.SetExpression(want);
                string miss = _live.LastExpressionMiss;
                Log(miss.Length > 0
                    ? "live2d 表情 " + miss + " 这个模型没有（停在 " + _live.ExpressionName + "）"
                    : "live2d 表情 " + (want.Length == 0 ? "(摘掉) (none)" : _live.OwnedSummary));
            }
            _live.BeginFrame(ms);

            // ② 驱动管线：idle(10) → gaze(20) → pose(30) → blink(40)，最后 commit 统一平滑。
            //    分级的意义：后面的级别用 SetIfFree，不覆盖前面显式占过的参数
            //    （以前眨眼是硬写 EyeLOpen/ROpen，把表情的眯眼抹平过）。
            DriverContext ctx = _driverCtx;
            ctx.Target.Clear();
            ctx.Explicit.Clear();
            double dtSec = (ms - _lastLiveMs) / 1000.0;
            if (dtSec < 0.0 || dtSec > 0.5) { dtSec = 0.033; }   // 第一帧/卡顿：给个安全值
            _lastLiveMs = ms;
            ctx.Dt = dtSec;
            _live.SetFrameDelta(dtSec);
            ctx.Phase = ms / 1000.0;
            ctx.Nx = 0f;
            ctx.Ny = 0f;
            _curPose = pose;

            // 鼠标位置（gaze/pose 两级都要用）
            //
            // 归一化半径**不能取窗宽的一半**：桌宠窗只有 ~474px 宽，鼠标只要离开窗口
            // 就被夹到 ±1，头一直钉在最左边/最右边 —— 看起来就是"根本不跟随"。
            // 改成"离桌宠多远算满幅"的固定感知半径（取窗宽和 520 的较大值），
            // 在屏幕常规区域移动时才有连续的变化。
            Point cp = PointToClient(Cursor.Position);
            float refW = Math.Max(Width * 0.5f, GAZE_RADIUS_X);
            float refH = Math.Max(_fishHeight * 0.45f, GAZE_RADIUS_Y);
            float nx = (cp.X - Width / 2f) / refW;
            float ny = (cp.Y - (Height - _fishHeight * 0.55f)) / refH;
            if (nx < -1f) { nx = -1f; } else if (nx > 1f) { nx = 1f; }
            if (ny < -1f) { ny = -1f; } else if (ny > 1f) { ny = 1f; }
            ctx.Nx = nx;
            ctx.Ny = ny;

            _driver.Run(ctx);
            _driver.Commit(ctx, delegate(string id, float v) { _live.Set(id, v); });

            // ③ 口型：显式命令，最后写（说话优先，表情也得让路）
            UpdateMouth(ms);

            try
            {
                _live.Tick();
            }
            catch (Exception ex)
            {
                _liveReady = false;
                Log("Live2D 渲染失败，退回静态图：" + ex.GetType().Name + " " + ex.Message);
                return;
            }

            // 拷进 Bitmap：Frame 是预乘 BGRA，正好是 Format32bppPArgb
            BitmapData bd = _liveBmp.LockBits(
                new Rectangle(0, 0, _live.Width, _live.Height),
                ImageLockMode.WriteOnly, PixelFormat.Format32bppPArgb);
            try
            {
                int rowBytes = _live.Width * 4;
                if (bd.Stride == rowBytes)
                {
                    // 整块一次拷（30/60fps 下每帧省掉 460 次 interop）
                    Marshal.Copy(_live.Frame, 0, bd.Scan0, rowBytes * _live.Height);
                }
                else
                {
                    for (int y = 0; y < _live.Height; y++)
                    {
                        Marshal.Copy(_live.Frame, y * rowBytes,
                            IntPtr.Add(bd.Scan0, y * bd.Stride), rowBytes);
                    }
                }
            }
            finally { _liveBmp.UnlockBits(bd); }
        }

        /// <summary>mouth 命令：口型动这么长时间（ms）。不带参数 = 一次 200ms 的 0→1→0。</summary>
        void StartMouth(int ms)
        {
            if (ms < 100) { ms = 100; }
            if (ms > 8000) { ms = 8000; }
            if (!_liveReady && _rig == null) { return; }   // 静态图没有嘴可动；分件形象有
            _mouthStart = _clock.Elapsed.TotalMilliseconds;
            _mouthDur = ms;
            Log("mouth " + ms + "ms");
        }

        /// <summary>
        /// 口型包络：短命令（200ms）就是"动一下"；长命令（一条 TTS 的时长）就是"一直在说话"。
        /// </summary>
        void UpdateMouth(double ms)
        {
            if (_mouthDur <= 0) { return; }
            double u = (ms - _mouthStart) / _mouthDur;
            if (u < 0.0) { return; }
            if (u >= 1.0)
            {
                _live.SetMouth(0f);               // 收工：嘴闭上，之后每帧不再写
                _mouthDur = 0;
                return;
            }
            _live.SetMouth(MouthCurve(u));
        }

        /// <summary>
        /// 数据驱动形象：逐帧分件合成。呼吸/摆动/连眨/发呆眼神/待机状态机/口型/钟摆物理都在这里驱动。
        /// </summary>
        void DrawRig(Graphics g, int drawX, int drawY, int drawW, int drawH)
        {
            double t = _clock.Elapsed.TotalMilliseconds;
            long nowTicks = _clock.ElapsedTicks;
            long sec = System.Diagnostics.Stopwatch.Frequency;
            double nowSec = t / 1000.0;
            if (_rigLastSec < 0) { _rigLastSec = nowSec; }
            double dt = Math.Max(0, Math.Min(0.1, nowSec - _rigLastSec));
            _rigLastSec = nowSec;

            // 走的时候把整体摇摆压小（预览里就是 1.6 → 0.35）：大摇摆 + 迈步会显得整个人在歪
            bool movingNow = _gliding && nowTicks >= _glideStart && nowTicks < _glideUntil;

            // —— 1. 轻量待机状态机（每 8~18 秒决策一次，不连续重复）——
            double hopSquash = 1.0;
            double lookEyeX = 0.0;
            double lookHeadTilt = 0.0;
            bool canIdle = _pose.Length == 0 && !_gliding && !_dragging && !_flying
                && _ask == null && _bubbleText.Length == 0;
            if (!canIdle)
            {
                if (_hopActive) { CancelHop(true); }
                if (_idleState == IdleState.Drowse || _idleState == IdleState.Sit)
                {
                    _autoSit = false;
                    _drowseAtTicks = 0;
                }
                if (_idleState != IdleState.Wait)
                {
                    _idleState = IdleState.Wait;
                    _idleNextDecisionTicks = nowTicks + (long)((8.0 + _rng.NextDouble() * 10.0) * sec);
                }
            }
            else
            {
                if (_idleNextDecisionTicks == 0)
                {
                    _idleNextDecisionTicks = nowTicks + (long)((8.0 + _rng.NextDouble() * 10.0) * sec);
                }
                double stateElapsed = (nowTicks - _idleStateStartTicks) / (double)sec;
                switch (_idleState)
                {
                    case IdleState.Wait:
                        if (nowTicks >= _idleNextDecisionTicks)
                        {
                            StartNextIdleState(nowTicks, sec);
                        }
                        break;
                    case IdleState.LookAround:
                        if (stateElapsed < 0.8)
                        {
                            lookEyeX = -12.0;
                            lookHeadTilt = -3.5;
                        }
                        else if (stateElapsed < 1.6)
                        {
                            lookEyeX = 12.0;
                            lookHeadTilt = 3.5;
                        }
                        else if (stateElapsed < 2.15)
                        {
                            lookEyeX = 0.0;
                            lookHeadTilt = 0.0;
                        }
                        else
                        {
                            FinishIdleState(nowTicks, sec);
                        }
                        break;
                    case IdleState.Hop:
                        if (stateElapsed < 0.14)
                        {
                            double u = stateElapsed / 0.14;
                            hopSquash = 1.0 - 0.13 * Math.Sin(u * Math.PI * 0.5);
                        }
                        else if (stateElapsed < 0.48)
                        {
                            if (!_hopTakenOff)
                            {
                                _hopTakenOff = true;
                                _rig.KickSquash(2.4);
                                _rig.AddImpulse(-95.0);
                            }
                            double u = (stateElapsed - 0.14) / 0.34;
                            int hopPx = (int)Math.Round(_hopHeightDip * _scale * Math.Sin(u * Math.PI));
                            int targetY = _hopBaseY - hopPx;
                            if (Location.Y != targetY)
                            {
                                Location = new Point(Location.X, targetY);
                            }
                        }
                        else
                        {
                            if (Location.Y != _hopBaseY)
                            {
                                Location = new Point(Location.X, _hopBaseY);
                            }
                            _hopActive = false;
                            if (!_hopLanded)
                            {
                                _hopLanded = true;
                                _rig.KickSquash(-3.2);
                                _rig.AddImpulse(115.0);
                            }
                            FinishIdleState(nowTicks, sec);
                        }
                        break;
                    case IdleState.IdleExpr:
                        if (nowTicks >= _idleStateUntilTicks)
                        {
                            _idleExprId = "";
                            _idleExprUntil = 0;
                            FinishIdleState(nowTicks, sec);
                        }
                        break;
                    case IdleState.Sit:
                        _autoSit = true;
                        if (_drowseAtTicks > 0 && nowTicks >= _drowseAtTicks)
                        {
                            _idleState = IdleState.Drowse;
                            _drowseAtTicks = 0;
                            Log("idle drowse（坐着打盹）");
                        }
                        else if (nowTicks >= _idleStateUntilTicks)
                        {
                            _autoSit = false;
                            FinishIdleState(nowTicks, sec);
                        }
                        break;
                    case IdleState.Drowse:
                        _autoSit = true;
                        if (nowTicks >= _idleStateUntilTicks)
                        {
                            _autoSit = false;
                            FinishIdleState(nowTicks, sec);
                        }
                        break;
                    case IdleState.Walk:
                        // Walk 进入时会启动 BeginGlide；若未能起走则直接回到 Wait
                        if (!_gliding)
                        {
                            FinishIdleState(nowTicks, sec);
                        }
                        break;
                }
            }

            // 打盹平滑过渡：0..1（同时支持待机 Drowse 与服务端显式 sleep 姿势）
            double drowseTarget = (_pose == "sleep" || (_idleState == IdleState.Drowse && canIdle)) ? 1.0 : 0.0;
            double drowseRate = drowseTarget > _drowseAlpha ? 1.2 : 3.6;
            if (_drowseAlpha < drowseTarget) { _drowseAlpha = Math.Min(drowseTarget, _drowseAlpha + dt * drowseRate); }
            else if (_drowseAlpha > drowseTarget) { _drowseAlpha = Math.Max(drowseTarget, _drowseAlpha - dt * drowseRate); }

            // —— 2. 呼吸与摆动（打盹时呼吸放慢、头微前倾）——
            double breathPeriodMs = 3600.0 * (1.0 + 0.75 * _drowseAlpha);
            double breath = (Math.Sin(t / breathPeriodMs * Math.PI * 2) + 1) / 2;
            double swayAmp = movingNow ? 0.35 : (1.6 * (1.0 - 0.55 * _drowseAlpha));
            double sway = Math.Sin(t / 7000 * Math.PI * 2) * swayAmp;

            // —— 3. 发呆眼神乱瞟（鼠标静止 >2s，每 2~4.5s 切换视线）——
            Point curMouse = Cursor.Position;
            if (curMouse != _lastCursorScreen)
            {
                _lastCursorScreen = curMouse;
                _lastCursorMoveTicks = nowTicks;
            }
            if (_lastCursorMoveTicks == 0) { _lastCursorMoveTicks = nowTicks; }
            double mouseStillSec = (nowTicks - _lastCursorMoveTicks) / (double)sec;
            if (_idleState == IdleState.LookAround)
            {
                _glanceTgtEyeX = lookEyeX;
                _glanceTgtEyeY = 0.0;
                _glanceTgtHeadTilt = lookHeadTilt;
            }
            else if (_drowseAlpha > 0.1 || movingNow)
            {
                _glanceTgtEyeX = 0.0;
                _glanceTgtEyeY = 0.0;
                _glanceTgtHeadTilt = 0.0;
            }
            else if (mouseStillSec >= 2.0)
            {
                if (_nextGlanceTicks == 0 || nowTicks >= _nextGlanceTicks)
                {
                    _nextGlanceTicks = nowTicks + (long)((2.0 + _rng.NextDouble() * 2.5) * sec);
                    if (_rng.NextDouble() < 0.45)
                    {
                        _glanceTgtEyeX = 0.0;
                        _glanceTgtEyeY = 0.0;
                        _glanceTgtHeadTilt = 0.0;
                    }
                    else
                    {
                        double gx = (_rng.NextDouble() * 2.0 - 1.0) * 9.0;
                        double gy = (_rng.NextDouble() * 2.0 - 1.0) * 4.5;
                        _glanceTgtEyeX = gx;
                        _glanceTgtEyeY = gy;
                        _glanceTgtHeadTilt = Math.Max(-2.5, Math.Min(2.5, gx * 0.28));
                    }
                }
            }
            else
            {
                _glanceTgtEyeX = 0.0;
                _glanceTgtEyeY = 0.0;
                _glanceTgtHeadTilt = 0.0;
            }
            double glanceLerp = 1.0 - Math.Exp(-7.5 * dt);
            _glanceEyeX += (_glanceTgtEyeX - _glanceEyeX) * glanceLerp;
            _glanceEyeY += (_glanceTgtEyeY - _glanceEyeY) * glanceLerp;
            _glanceHeadTilt += (_glanceTgtHeadTilt - _glanceHeadTilt) * glanceLerp;

            double drowseTilt = 3.2 * _drowseAlpha + Math.Sin(t / 2400.0) * 1.1 * _drowseAlpha;
            double headTilt = sway * 0.6 + Math.Sin(t / 2600) * 0.5 + _glanceHeadTilt + drowseTilt;
            double headY = (-breath * 4) * 1.6 + 8.0 * _drowseAlpha;
            double hairLag = -headTilt * 0.5;

            // —— 4. 自然连眨（眨眼后 20% 概率 240ms 后连眨第二下）——
            double blink = StepNaturalBlink(nowTicks, sec);
            blink = Math.Max(blink, _drowseAlpha);

            // 说话：_mouthDur 内按包络张合（频率与预览一致）
            bool talking = _mouthDur > 0;
            double mouthK = 0;
            if (talking)
            {
                double u = (t - _mouthStart) / _mouthDur;
                if (u >= 0 && u < 1) { mouthK = (Math.Sin(t / 90.0) + 1) / 2; }
                else { talking = false; }
            }

            if (_autoSit && _pose.Length > 0) { _autoSit = false; }
            bool sit = _pose == "sit" || _pose == "sleep" || _autoSit;

            string expr = "";
            if (_pose == "happy") { expr = "开心"; }
            else if (_pose == "shy") { expr = "害羞"; }
            else if (_pose == "angry") { expr = "生气"; }
            else if (_pose == "excited") { expr = "兴奋"; }

            if (_idleExprUntil > 0 && nowTicks >= _idleExprUntil)
            {
                _idleExprUntil = 0;
                _idleExprId = "";
            }
            if (_bubbleExprUntil > 0 && nowTicks >= _bubbleExprUntil)
            {
                _bubbleExpr = "";
                _bubbleExprUntil = 0;
            }
            if (expr.Length == 0 && _bubbleExpr.Length > 0 && nowTicks < _bubbleExprUntil)
            {
                expr = _bubbleExpr;
            }
            if (expr.Length == 0 && _idleExprId.Length > 0 && !sit && !movingNow)
            {
                expr = _idleExprId;
            }

            // 水平移动加速度冲量：走路启停或拖动甩动时，头发/衣摆自然往运动反方向拖尾
            double accelImpulse = 0.0;
            if (dt > 0.001)
            {
                double curX = Location.X;
                if (_physHasPrev)
                {
                    double vx = (curX - _physPrevX) / dt;
                    double ax = (vx - _physPrevVx) / dt;
                    // 限幅避免瞬移或跨屏跳变打飞钟摆；镜像朝右时方向保持与视觉拖尾一致
                    double clampedAx = Math.Max(-3600.0, Math.Min(3600.0, ax));
                    double dirSign = _facing <= -0.999 ? -1.0 : 1.0;
                    accelImpulse = -clampedAx * 0.06 * dirSign;
                    _physPrevVx = vx * 0.7 + _physPrevVx * 0.3;
                }
                _physPrevX = curX;
                _physHasPrev = true;
            }

            if (sit != _rig.PoseTargetSit) { _rig.SetPose(sit, false); }
            if (expr != _rigExpr) { _rigExpr = expr; _rig.SetExpression(expr, false); }
            _rig.Tick(dt, accelImpulse);
            blink = Math.Max(blink, _rig.ForcedBlink);

            var viz = new RigViz
            {
                Breath = breath,
                Sway = sway,
                HeadTilt = headTilt,
                HeadY = headY,
                HairLag = hairLag,
                EyeX = _glanceEyeX,
                EyeY = _glanceEyeY,
                Blink = blink,
                MouthK = mouthK,
                Squash = hopSquash,
                // 用户要求"坐姿不用说话"；数据里真给了坐姿说话嘴素材时才会自动放开
                Talking = talking && (!sit || _rig.CanTalkWhileSitting),
            };

            // 朝向：转身动画（0.24s scaleX 从 1 扫到 -1）+ 顺势下沉 5px；原图朝左，往右走才镜像
            double facing = _facing;
            double turnDip = 0;
            if (_turnUntil > 0)
            {
                if (nowTicks >= _turnUntil)
                {
                    _facing = _turnTo;
                    _turnUntil = 0;
                    facing = _facing;
                }
                else
                {
                    double span = Math.Max(1.0, (double)(_turnUntil - _turnStart));
                    double k = Math.Min(1.0, (nowTicks - _turnStart) / span);
                    double e = k < 0.5 ? 2 * k * k : 1 - Math.Pow(-2 * k + 2, 2) / 2;
                    facing = _turnFrom + (_turnTo - _turnFrom) * e;
                    turnDip = Math.Sin(k * Math.PI) * 5;
                }
            }
            _rigFacing = facing;
            viz.Facing = facing;
            viz.TurnDip = turnDip;

            // 走位：转身结束后才开始迈步；步频跟速度成比例（步幅近似固定 → 走得慢迈得也慢）
            if (_gliding && nowTicks >= _glideStart && nowTicks < _glideUntil)
            {
                double walkedSec = (nowTicks - _glideStart) / (double)System.Diagnostics.Stopwatch.Frequency;
                viz.Walking = true;
                viz.WalkDir = _glideTo.X >= _glideFrom.X ? 1 : -1;
                double speedPx = _glideSpeedPx > 1 ? _glideSpeedPx : 150.0;
                viz.WalkPhase = walkedSec * speedPx * 0.0524;   // 150px/s ≈ 7.9 rad/s（≈2.5 步/秒）
            }
            _rig.Draw(g, new Rectangle(drawX, drawY, drawW, drawH), viz);
        }

        /// <summary>自然连眨：单次闭眼 220ms；完成后 20% 概率 240ms 后连眨第二下。</summary>
        double StepNaturalBlink(long nowTicks, long sec)
        {
            const double blinkDurSec = 0.22;
            if (_blinkNextTicks == 0)
            {
                _blinkNextTicks = nowTicks + (long)((2.5 + _rng.NextDouble() * 3.0) * sec);
            }
            if (_blinkStartTicks > 0)
            {
                double elapsed = (nowTicks - _blinkStartTicks) / (double)sec;
                if (elapsed >= blinkDurSec)
                {
                    _blinkStartTicks = 0;
                    if (_blinkDoublePending)
                    {
                        _blinkDoublePending = false;
                        _blinkNextTicks = nowTicks + (long)((2.8 + _rng.NextDouble() * 3.2) * sec);
                    }
                    else if (_rng.NextDouble() < 0.20)
                    {
                        _blinkDoublePending = true;
                        _blinkNextTicks = nowTicks + (long)(0.24 * sec);
                    }
                    else
                    {
                        _blinkNextTicks = nowTicks + (long)((2.8 + _rng.NextDouble() * 3.2) * sec);
                    }
                    return 0.0;
                }
                return Math.Sin(elapsed / blinkDurSec * Math.PI);
            }
            if (nowTicks >= _blinkNextTicks)
            {
                _blinkStartTicks = nowTicks;
                return 0.0;
            }
            return 0.0;
        }

        void StartNextIdleState(long nowTicks, long sec)
        {
            var choices = new List<IdleState>();
            IdleState[] pool = { IdleState.LookAround, IdleState.Hop, IdleState.IdleExpr, IdleState.Sit, IdleState.Wait };
            for (int i = 0; i < pool.Length; i++)
            {
                if (pool[i] != _lastIdleState) { choices.Add(pool[i]); }
            }
            if (_roamEnabled && _lastIdleState != IdleState.Walk) { choices.Add(IdleState.Walk); }
            IdleState pick = choices[_rng.Next(choices.Count)];
            _lastIdleState = pick;
            _idleState = pick;
            _idleStateStartTicks = nowTicks;
            _drowseAtTicks = 0;

            switch (pick)
            {
                case IdleState.LookAround:
                    _idleStateUntilTicks = nowTicks + (long)(2.2 * sec);
                    break;
                case IdleState.Hop:
                    _hopHeightDip = 18.0 + _rng.NextDouble() * 6.0;
                    _hopBaseY = Location.Y;
                    _hopActive = true;
                    _hopTakenOff = false;
                    _hopLanded = false;
                    _idleStateUntilTicks = nowTicks + (long)(0.55 * sec);
                    break;
                case IdleState.IdleExpr:
                    string exprPick = _idleExprs[_rng.Next(_idleExprs.Length)];
                    if (exprPick == _lastIdleExpr && _idleExprs.Length > 1)
                    {
                        exprPick = _idleExprs[(_rng.Next(_idleExprs.Length) + 1) % _idleExprs.Length];
                    }
                    _lastIdleExpr = exprPick;
                    _idleExprId = exprPick;
                    double exprDur = 3.0 + _rng.NextDouble() * 1.0;
                    _idleExprUntil = nowTicks + (long)(exprDur * sec);
                    _idleStateUntilTicks = _idleExprUntil;
                    Log("idle expr " + exprPick + "（停留 " + exprDur.ToString("0.0") + "s）");
                    break;
                case IdleState.Sit:
                    double sitDur = 12.0 + _rng.NextDouble() * 13.0;
                    _autoSit = true;
                    _idleStateUntilTicks = nowTicks + (long)(sitDur * sec);
                    if (_rng.NextDouble() < 0.60)
                    {
                        double toDrowse = Math.Min(sitDur * 0.45, 3.5 + _rng.NextDouble() * 2.5);
                        _drowseAtTicks = nowTicks + (long)(toDrowse * sec);
                    }
                    Log("auto sit（待机坐下 " + sitDur.ToString("0") + "s）");
                    break;
                case IdleState.Walk:
                    if (!TryStartAutoWalk(nowTicks))
                    {
                        FinishIdleState(nowTicks, sec);
                    }
                    break;
                default:
                    FinishIdleState(nowTicks, sec);
                    break;
            }
        }

        void FinishIdleState(long nowTicks, long sec)
        {
            if (_hopActive) { CancelHop(true); }
            _idleState = IdleState.Wait;
            _drowseAtTicks = 0;
            _idleNextDecisionTicks = nowTicks + (long)((8.0 + _rng.NextDouble() * 10.0) * sec);
        }

        /// <summary>立即结束小蹦状态；按需把窗口纵坐标归位到地面 _hopBaseY，避免半空坐标残留。</summary>
        void CancelHop(bool restoreY)
        {
            if (_hopActive)
            {
                _hopActive = false;
                if (restoreY && Location.Y != _hopBaseY)
                {
                    Location = new Point(Location.X, _hopBaseY);
                }
            }
            if (_idleState == IdleState.Hop)
            {
                _idleState = IdleState.Wait;
            }
        }

        /// <summary>打盹时头顶缓升淡出的 3 个小 Zzz（纯矢量文字，无额外贴图）。</summary>
        void PaintDrowseZzz(Graphics g, Rectangle fishRect, double alpha, double secNow)
        {
            float baseX = fishRect.Left + fishRect.Width * 0.64f;
            float baseY = fishRect.Top + fishRect.Height * 0.16f;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.AntiAliasGridFit;
            g.CompositingMode = CompositingMode.SourceOver;
            for (int i = 0; i < 3; i++)
            {
                double phase = (secNow * 0.42 + i / 3.0) % 1.0;
                double fade = Math.Sin(phase * Math.PI) * alpha;
                int a = (int)Math.Round(215 * fade);
                if (a < 8) { continue; }
                float sizePx = Math.Max(9f, (float)((10.0 + phase * 6.0) * _scale));
                float x = baseX + (float)((phase * 18.0 + Math.Sin(phase * Math.PI * 2 + i) * 4.0) * _scale);
                float y = baseY - (float)(phase * 34.0 * _scale);
                using (var font = new Font("Segoe UI", sizePx, FontStyle.Bold, GraphicsUnit.Pixel))
                using (var outline = new SolidBrush(Color.FromArgb((int)(a * 0.65), 24, 34, 52)))
                using (var brush = new SolidBrush(Color.FromArgb(a, 232, 242, 255)))
                {
                    g.DrawString("z", font, outline, x + 1f, y + 1f);
                    g.DrawString("z", font, brush, x, y);
                }
            }
        }

        void DrawFish(Graphics g, PoseStyle pose, int drawX, int drawY, int drawW, int drawH)
        {
            if (pose.RedTint && _angryTint == null) { _angryTint = MakeAngryTint(); }
            PaintFish(g, _prescaled, pose, new Rectangle(drawX, drawY, drawW, drawH), _angryTint);
        }

        void ApplyLayered()
        {
            if (_memDc == IntPtr.Zero || _canvas == null || IsDisposed) { return; }
            var size = new Size(_canvas.Width, _canvas.Height);
            var pointSource = new Point(0, 0);
            var topPos = new Point(Location.X, Location.Y);
            var blend = new BLENDFUNCTION
            {
                BlendOp = AC_SRC_OVER,
                BlendFlags = 0,
                SourceConstantAlpha = 255,
                AlphaFormat = AC_SRC_ALPHA,
            };
            UpdateLayeredWindow(
                Handle, IntPtr.Zero, ref topPos, ref size,
                _memDc, ref pointSource, 0, ref blend, ULW_ALPHA);
        }

        /// <summary>头顶气泡：圆角矩形 + 下方尖角，宽度够就自动换行，超高截断。</summary>
        void PaintBubble(Graphics g, int reservedBottom)
        {
            if (_bubbleText.Length == 0)
            {
                return;
            }
            if (_clock.ElapsedTicks > _bubbleUntilTicks)
            {
                _bubbleText = "";
                _layout = null;
                return;
            }
            PaintBubbleCore(g, EnsureLayout(g), Width, _metrics.Area, reservedBottom);
        }

        /// <summary>
        /// 悬停判定：用画布 alpha 判断"鼠标是不是落在鱼身上"。
        /// 这跟分层窗自己的命中测试完全一致 —— 透明像素本来就点不到，
        /// 所以不需要 TrackMouseEvent，也不需要别的地方再维护一套区域。
        ///
        /// 两个「够不着」的坑（2026-10-27 用户实测）：
        ///   1. 按钮之间的空隙、按钮四周也是透明像素 —— 鼠标从鱼身往上走经过空隙，
        ///      alpha 变 0，按钮当场消失，根本点不到。所以按钮**整块外扩一圈**都算悬停；
        ///   2. 即使这样，人眼也需要一点时间反应 —— 离开后延迟 600ms 再收起。
        /// </summary>
        void UpdateHover()
        {
            bool onBody = false;
            Point p = Cursor.Position;
            if (Visible && WindowState != FormWindowState.Minimized)
            {
                p = PointToClient(p);
                if (p.X >= 0 && p.Y >= 0 && p.X < Width && p.Y < Height)
                {
                    try { onBody = _canvas.GetPixel(p.X, p.Y).A > 24; }
                    catch { onBody = false; }
                }
                if (!onBody && (_buttonsVisible || _buttonsAlpha > 0.05))
                {
                    Rectangle hot = Rectangle.Union(_btnType, _btnVoice);
                    if (hot.Width > 0)
                    {
                        int pad = Math.Max(8, _metrics.PillGap + 4);
                        hot.Inflate(pad, pad);
                        if (hot.Contains(p))
                        {
                            onBody = true;
                        }
                    }
                }
            }
            _hover = onBody;
            long nowTicks = _clock.ElapsedTicks;
            double freq = System.Diagnostics.Stopwatch.Frequency;
            double hoverDt = _hoverLastTicks > 0 ? Math.Max(0.0, Math.Min(0.1, (nowTicks - _hoverLastTicks) / freq)) : 0.016;
            _hoverLastTicks = nowTicks;

            bool inputOpen = _input != null && !_input.IsDisposed && _input.Visible;
            bool idle = _bubbleText.Length == 0 && _status.Length == 0 && _ask == null && !inputOpen;
            if (!idle)
            {
                // 她开始说话/干活了：立刻收，别让按钮压在气泡上
                _buttonsVisible = false;
                _hoverSinceTicks = 0;
                _buttonsHideTicks = 0;
                _buttonsAlpha = 0.0;
                return;
            }
            if (onBody)
            {
                _buttonsHideTicks = 0;
                if (_hoverSinceTicks == 0) { _hoverSinceTicks = nowTicks; }
                // 悬停超过 0.25s 才浮现，避免鼠标路过误闪
                if ((nowTicks - _hoverSinceTicks) / freq >= 0.25)
                {
                    _buttonsVisible = true;
                }
            }
            else
            {
                _hoverSinceTicks = 0;
                if (_buttonsVisible)
                {
                    if (_buttonsHideTicks == 0)
                    {
                        // 移开后延迟 0.4s 再收起
                        _buttonsHideTicks = nowTicks + (long)(0.40 * freq);
                    }
                    else if (nowTicks >= _buttonsHideTicks)
                    {
                        _buttonsVisible = false;
                        _buttonsHideTicks = 0;
                    }
                }
            }
            double targetAlpha = _buttonsVisible ? 1.0 : 0.0;
            double fadeSpeed = _buttonsVisible ? 7.5 : 5.5;
            if (_buttonsAlpha < targetAlpha)
            {
                _buttonsAlpha = Math.Min(targetAlpha, _buttonsAlpha + hoverDt * fadeSpeed);
            }
            else if (_buttonsAlpha > targetAlpha)
            {
                _buttonsAlpha = Math.Max(targetAlpha, _buttonsAlpha - hoverDt * fadeSpeed);
            }
        }

        /// <summary>角色头部在窗口客户区内的视觉水平中心 X。</summary>
        int VisualCenterX()
        {
            if (_rig != null)
            {
                int dx = _lastDrawW > 0 ? _lastDrawX : (Width - _fishWidth) / 2;
                int dw = _lastDrawW > 0 ? _lastDrawW : _fishWidth;
                return dx + (int)Math.Round(dw * _rig.VisualCenterXFrac(_rigFacing));
            }
            return Width / 2;
        }

        /// <summary>两个按钮的矩形：按角色头部视觉中心居中并排，落在气泡区底部那条带上。</summary>
        void LayoutButtons()
        {
            int size = Math.Max(22, (int)Math.Round(34 * _scale));
            int gap = Math.Max(6, (int)Math.Round(12 * _scale));
            int totalW = size * 2 + gap;
            int centerX = VisualCenterX();
            int maxLeft = Math.Max(4, Width - totalW - 4);
            int x0 = Math.Max(4, Math.Min(maxLeft, centerX - totalW / 2));
            int y = _metrics.Area - _metrics.PillH - Math.Max(2, _metrics.PillGap / 2);
            _btnType = new Rectangle(x0, y, size, size);
            _btnVoice = new Rectangle(x0 + size + gap, y, size, size);
        }

        void PaintHoverButtons(Graphics g)
        {
            Point p = PointToClient(Cursor.Position);
            float a = (float)_buttonsAlpha;
            PaintIconButton(g, _btnType, true, _scale, _btnType.Contains(p), a);
            PaintIconButton(g, _btnVoice, false, _scale, _btnVoice.Contains(p), a);
        }

        /// <summary>排版只在换句子/换宽度时做一次；60fps 的循环里只画缓存好的行。</summary>
        BubbleLayout EnsureLayout(Graphics g)
        {
            if (_layout != null && _layout.Text == _bubbleText
                && ReferenceEquals(_layout.Metrics, _metrics) && _layout.WindowWidth == Width)
            {
                return _layout;
            }
            _layout = LayoutBubble(g, _bubbleText, Width, _metrics);
            return _layout;
        }

        /// <summary>
        /// 轮询服务端：气泡（X-Pet-Seq）、状态（X-Pet-Status）、命令（X-Pet-Cmd + 序号）。
        /// 三条线是**互相独立**的 —— 工具调用只换状态、命令只换命令号，看一个头就 return 会漏。
        /// </summary>
        void PollState()
        {
            if (_stateUrl.Length == 0)
            {
                return;
            }
            try
            {
                using (var client = new WebClient())
                {
                    client.Encoding = System.Text.Encoding.UTF8;
                    string body = client.DownloadString(_stateUrl);
                    _pollFails = 0;     // 通了就清零：偶发一次失败不算数
                    // 状态和气泡是两条独立的线：一次工具调用会换状态但不换序号
                    string statusRaw = (client.ResponseHeaders["X-Pet-Status"] ?? "").Trim();
                    string seqRaw = client.ResponseHeaders["X-Pet-Seq"];
                    int seq;
                    if (!int.TryParse(seqRaw, out seq))
                    {
                        return;
                    }
                    // —— 命令通道：序号变了才执行，且只执行一次 ——
                    string cmdRaw = (client.ResponseHeaders["X-Pet-Cmd"] ?? "").Trim();
                    string cmdArgRaw = client.ResponseHeaders["X-Pet-Cmd-Arg"] ?? "";
                    int cmdSeq;
                    if (!int.TryParse(client.ResponseHeaders["X-Pet-Cmd-Seq"], out cmdSeq))
                    {
                        cmdSeq = 0;
                    }
                    if (cmdRaw.Length > 0 && cmdSeq != _cmdSeq)
                    {
                        // 先记序号再排队：UI 线程忙不过来时宁可丢这一条，也不重播
                        // （move_to 重播一次不算灾难，ask 重播一次会弹两次卡）
                        _cmdSeq = cmdSeq;
                        Dictionary<string, string> cmdArgs = DecodeCmdArgs(cmdArgRaw);
                        Log("cmd #" + cmdSeq + " " + cmdRaw + " " + DescribeCmdArgs(cmdArgs));
                        string cmdName = cmdRaw;
                        BeginInvoke((Action)delegate
                        {
                            if (_canvas == null || IsDisposed) { return; }
                            ExecuteCommand(cmdName, cmdArgs);
                        });
                    }
                    bool statusChanged = !string.Equals(statusRaw, _status, StringComparison.Ordinal);
                    bool seqChanged = seq > 0 && seq != _stateSeq;
                    if (!statusChanged && !seqChanged)
                    {
                        return;
                    }
                    string text = (body ?? "").Trim();
                    BeginInvoke((Action)delegate
                    {
                        if (_canvas == null || IsDisposed) { return; }   // 关窗途中别再碰画布
                        if (statusChanged)
                        {
                            _status = statusRaw;
                            Log("status: " + (statusRaw.Length == 0 ? "(idle)" : statusRaw));
                        }
                        if (seqChanged)
                        {
                            _stateSeq = seq;
                            if (text.Length == 0)
                            {
                                return;
                            }
                            string inlineExpr;
                            string cleanText = ParseBubbleInlineExpression(text, out inlineExpr);
                            _bubbleText = cleanText;
                            _bubbleUntilTicks = _clock.ElapsedTicks + BUBBLE_MS * System.Diagnostics.Stopwatch.Frequency / 1000;
                            if (inlineExpr.Length > 0)
                            {
                                _bubbleExpr = inlineExpr;
                                _bubbleExprUntil = _bubbleUntilTicks;
                                Log("bubble expr: " + inlineExpr);
                            }
                            Log("bubble: " + cleanText);
                            // 排一次版并把实测尺寸打进日志：字号/宽度/行数/有没有截断
                            using (var g = Graphics.FromImage(_canvas))
                            {
                                _layout = LayoutBubble(g, _bubbleText, Width, _metrics);
                            }
                            Log(_layout.Describe());
                        }
                    });
                }
            }
            catch
            {
                // 连不上不影响呼吸，下一轮再试；但连 8 次（≈3.2 秒，轮询是 400ms 一次）
                // 都连不上，就是服务端真没了 —— 自己收摊，别留个孤儿窗在桌面上。
                _pollFails++;
                if (_pollFails >= 8)
                {
                    Log("server gone (poll x" + _pollFails + "), closing pet");
                    ShutdownPet();
                }
            }
        }

        /// <summary>
        /// 把自己关掉。**可以从任意线程调用**（轮询跑在线程池上，Close 必须在 UI 线程）。
        /// 正常退出时服务端会直接 terminate 这个进程，走不到这里；这里是"服务端被强杀/崩溃"
        /// 或桌宠是 `--pet` 手启动（服务端没有句柄）时的兜底。
        /// </summary>
        void ShutdownPet()
        {
            if (System.Threading.Interlocked.Exchange(ref _closing, 1) == 1) { return; }
            StopPacer();
            if (_health != null) { _health.Dispose(); _health = null; }
            try
            {
                BeginInvoke((Action)delegate
                {
                    if (IsDisposed) { return; }
                    Close();
                });
            }
            catch (InvalidOperationException) { /* 窗口已经没了 */ }
        }

        /// <summary>命令参数压成一行日志：中文原样，别把 base64 抄进日志。</summary>
        static string DescribeCmdArgs(Dictionary<string, string> args)
        {
            if (args == null || args.Count == 0)
            {
                return "(no args)";
            }
            var sb = new StringBuilder();
            foreach (KeyValuePair<string, string> pair in args)
            {
                if (sb.Length > 0) { sb.Append(' '); }
                sb.Append(pair.Key).Append('=').Append(pair.Value);
            }
            return sb.ToString();
        }

        /// <summary>
        /// 执行一条服务端命令（都在 UI 线程里跑）。三条命令的"业务"都在服务端，
        /// 这里只负责动：换姿势、滑过去、弹选项卡。日志是给实机核对用的。
        /// </summary>
        void ExecuteCommand(string cmd, Dictionary<string, string> args)
        {
            TouchActivity();      // 有命令就把"下一次自己走"往后推
            switch (cmd)
            {
                case "act":
                    StartPose(args);
                    break;
                case "move_to":
                    StartMove(args);
                    break;
                case "ask":
                    StartAsk(args);
                    break;
                case "input":
                    ShowInput();
                    break;
                case "mouth":
                    StartMouth(MouthMs(args));
                    break;
                default:
                    Log("cmd ignored: " + cmd);
                    break;
            }
        }

        /// <summary>mouth 命令的时长：ms 参数（缺省/非法 → 200ms，即"动一下"）。</summary>
        static int MouthMs(Dictionary<string, string> args)
        {
            int ms;
            if (!int.TryParse(CmdArg(args, "ms"), NumberStyles.Integer, CultureInfo.InvariantCulture, out ms)
                || ms <= 0)
            {
                ms = 200;
            }
            return ms;
        }

        void StartPose(Dictionary<string, string> args)
        {
            string pose = CmdArg(args, "action").Trim().ToLowerInvariant();
            if (pose.Length == 0) { pose = "stand"; }
            if (pose != "stand" && pose != "sit" && pose != "sleep"
                && pose != "happy" && pose != "shy" && pose != "angry" && pose != "excited")
            {
                Log("act ignored: " + pose);
                return;
            }
            int ms;
            if (!int.TryParse(CmdArg(args, "ms"), NumberStyles.Integer, CultureInfo.InvariantCulture, out ms))
            {
                ms = 0;
            }
            if (pose == "stand") { ms = 0; }
            _pose = pose == "stand" ? "" : pose;
            _poseUntil = ms > 0
                ? _clock.ElapsedTicks + (long)ms * System.Diagnostics.Stopwatch.Frequency / 1000L
                : 0;
            Log("act " + pose + (ms > 0 ? " hold " + ms + "ms" : " hold"));
        }

        /// <summary>
        /// 走位：目标位置由系统 API 现算（和甩出用同一套 FlyBounds），最后一定 clamp 回来，
        /// 所以换分辨率、换副屏都不会走到屏幕外面去。
        /// </summary>
        void StartMove(Dictionary<string, string> args)
        {
            string target = CmdArg(args, "target").Trim().ToLowerInvariant();
            if (target.Length == 0) { target = "center"; }
            int minX, maxX, minY, restBottom;
            FlyBounds(out minX, out maxX, out minY, out restBottom);
            Rectangle work = CurrentScreen().WorkingArea;
            int fishLeft = (Width - _fishWidth) / 2;
            int fishTop = Height - _fishHeight;
            int tx, ty;
            switch (target)
            {
                case "left":
                    tx = work.Left - fishLeft;              // 鱼贴屏幕左沿
                    ty = Location.Y;
                    break;
                case "right":
                    tx = work.Right - fishLeft - _fishWidth;   // 鱼贴屏幕右沿
                    ty = Location.Y;
                    break;
                case "center":
                    tx = work.Left + (work.Width - Width) / 2;
                    ty = Location.Y;
                    break;
                case "cursor":
                    {
                        Point cursor = Cursor.Position;
                        // 让鱼身中心落在光标处（鱼在窗口里的中心：宽正中、从鱼顶往下半个鱼高）
                        tx = cursor.X - Width / 2;
                        ty = cursor.Y - (fishTop + _fishHeight / 2);
                        break;
                    }
                default:
                    {
                        float fx, fy;
                        bool okX = float.TryParse(
                            CmdArg(args, "x"), NumberStyles.Float,
                            CultureInfo.InvariantCulture, out fx);
                        bool okY = float.TryParse(
                            CmdArg(args, "y"), NumberStyles.Float,
                            CultureInfo.InvariantCulture, out fy);
                        if (!okX && !okY)
                        {
                            Log("move ignored: " + target);
                            return;
                        }
                        int px = okX ? (int)Math.Round(fx) : Location.X + Width / 2;
                        int py = okY ? (int)Math.Round(fy) : Location.Y + Height - fishTop;
                        // x,y 理解为"想让鱼身中心贴到的屏幕坐标"
                        tx = px - _fishWidth / 2 - fishLeft;
                        ty = py - _fishHeight / 2 - fishTop;
                        break;
                    }
            }
            tx = Math.Max(minX, Math.Min(maxX, tx));
            ty = Math.Max(minY, Math.Min(restBottom, ty));
            BeginGlide(tx, ty, false);
            Log(string.Format(
                "move_to {0} -> ({1},{2}) from ({3},{4}) bounds x={5}..{6} y={7}..{8}",
                target, tx, ty, Location.X, Location.Y, minX, maxX, minY, restBottom));
        }

        /// <summary>统一的"开始走"入口：先按需要转身，再按距离算时长走过去。</summary>
        void BeginGlide(int tx, int ty, bool autoWalk)
        {
            CancelHop(true);
            long now = _clock.ElapsedTicks;
            int dir = tx >= Location.X ? 1 : -1;                  // +1 往右
            double want = dir > 0 ? -1.0 : 1.0;                   // 原图朝左：往右走要镜像
            double turnMs = 0;
            if (Math.Abs(want - _facing) > 0.01)
            {
                _turnFrom = _facing;
                _turnTo = want;
                _turnStart = now;
                _turnUntil = now + (long)(240.0 * System.Diagnostics.Stopwatch.Frequency / 1000.0);
                turnMs = 240.0;
                // 转身瞬间给一个反向甩动脉冲，让后发和发饰自然甩出
                if (_rig != null) { _rig.AddImpulse((want - _facing) * 95.0); }
            }
            _glideAuto = autoWalk;
            _gliding = true;
            _glideFrom = Location;
            _glideTo = new Point(tx, ty);
            double speed = autoWalk ? _walkSpeedAuto : _walkSpeedCmd;
            _glideSpeedPx = speed;
            int gdx = tx - Location.X, gdy = ty - Location.Y;
            double dist = Math.Sqrt((double)gdx * gdx + (double)gdy * gdy);
            double walkMs = dist / speed * 1000.0;
            if (walkMs < 240.0) { walkMs = 240.0; }
            if (walkMs > 9000.0) { walkMs = 9000.0; }
            // 转身那 240ms 站着不动：滑行从转身结束才开始
            _glideStart = now + (long)(turnMs * System.Diagnostics.Stopwatch.Frequency / 1000.0);
            _glideUntil = _glideStart + (long)(walkMs * System.Diagnostics.Stopwatch.Frequency / 1000.0);
            Log(string.Format("glide {0:0}px in {1:0}ms（约 {2:0} 像素/秒，{3}{4}）",
                dist, walkMs, dist / Math.Max(0.001, walkMs / 1000.0),
                autoWalk ? "自主" : "命令", turnMs > 0 ? "，含转身" : ""));
        }

        /// <summary>排下一次自主走动：随机 100~190 秒后溜达一段，节奏更自然。</summary>
        void ScheduleWander(long now)
        {
            double waitSec = 100.0 + _rng.NextDouble() * 90.0;
            _nextWanderAt = now + (long)(waitSec * System.Diagnostics.Stopwatch.Frequency);
        }

        /// <summary>有命令/互动就把"下一次自己走"往后推，并从坐下/打盹平滑唤醒。</summary>
        void TouchActivity()
        {
            CancelHop(true);
            long now = _clock.ElapsedTicks;
            long sec = System.Diagnostics.Stopwatch.Frequency;
            _idleExprUntil = 0;
            _idleExprId = "";
            _drowseAtTicks = 0;
            _idleState = IdleState.Wait;
            _idleNextDecisionTicks = now + (long)((8.0 + _rng.NextDouble() * 10.0) * sec);
            if (_autoSit) { _autoSit = false; Log("auto stand（有互动）"); }
            if (!_gliding) { ScheduleWander(now); }
        }

        /// <summary>尝试发起一次自主散步；成功返回 true。</summary>
        bool TryStartAutoWalk(long now)
        {
            if (!_roamEnabled || _gliding || _ask != null || _pose.Length > 0) { return false; }
            int minX, maxX, minY, restBottom;
            FlyBounds(out minX, out maxX, out minY, out restBottom);
            int span = 260 + _rng.Next(0, 641);
            int dir = _rng.Next(0, 2) == 0 ? -1 : 1;
            int tx = Location.X + dir * span;
            if (tx < minX || tx > maxX) { tx = Location.X - dir * span; }   // 撞边反向
            tx = Math.Max(minX, Math.Min(maxX, tx));
            if (Math.Abs(tx - Location.X) < 120) { return false; }
            if (_autoSit)
            {
                _autoSit = false;
                _drowseAtTicks = 0;
                Log("auto stand（自主走动）");
            }
            Log(string.Format("wander {0}px -> {1}", tx - Location.X, tx));
            _nextWanderAt = long.MaxValue;               // 到达后由 UpdateGlide 重新排
            BeginGlide(tx, Location.Y, true);
            return true;
        }

        /// <summary>待机到点就自己走一段：距离随机（260~900px），撞边就反方向。</summary>
        void MaybeWander()
        {
            if (!_roamEnabled) { return; }
            long now = _clock.ElapsedTicks;
            if (_nextWanderAt == 0) { ScheduleWander(now); return; }
            if (_gliding || _ask != null || _pose.Length > 0) { return; }
            if (now < _nextWanderAt) { return; }
            if (!TryStartAutoWalk(now)) { ScheduleWander(now); }
        }

        void StartAsk(Dictionary<string, string> args)
        {
            string id = CmdArg(args, "id");
            string question = CmdArg(args, "q");
            if (question.Length == 0)
            {
                Log("ask ignored: empty question");
                return;
            }
            var options = new List<string>();
            string[] keys = { "o1", "o2", "o3" };
            for (int i = 0; i < keys.Length; i += 1)
            {
                string value = CmdArg(args, keys[i]).Trim();
                if (value.Length > 0) { options.Add(value); }
            }
            if (options.Count < 2)
            {
                Log("ask ignored: options=" + options.Count);
                return;
            }
            var card = new AskCard();
            card.Id = id;
            card.Question = question;
            card.Options = options.ToArray();
            int ms;
            if (!int.TryParse(CmdArg(args, "ms"), NumberStyles.Integer, CultureInfo.InvariantCulture, out ms)
                || ms <= 0)
            {
                ms = 60000;
            }
            _ask = card;
            _askHover = -1;
            _askUntil = _clock.ElapsedTicks + (long)ms * System.Diagnostics.Stopwatch.Frequency / 1000L;
            using (var g = Graphics.FromImage(_canvas))
            {
                _askLayout = LayoutAsk(g, card, Width, _metrics.Area, _metrics);
            }
            Log(card.Describe());
            Log(_askLayout.Describe());
        }

        /// <summary>主人点了第几个选项：本地先给反馈，再把答案发回服务端。</summary>
        void AnswerAsk(int index)
        {
            AskCard card = _ask;
            if (card == null || index < 1 || index > card.Options.Length) { return; }
            string label = card.Options[index - 1];
            Log("ask answer " + index + " " + label);
            PostAnswer(card.Id, index);
            _ask = null;
            _askLayout = null;
            _askHover = -1;
            _askUntil = 0;
            // 点了立刻看得见：不用等服务端下一轮回复
            _bubbleText = index + "· " + label;
            _bubbleUntilTicks = _clock.ElapsedTicks + 1800L * System.Diagnostics.Stopwatch.Frequency / 1000L;
            _layout = null;
        }

        void PostAnswer(string id, int index)
        {
            if (_answerUrl.Length == 0)
            {
                Log("ask answer skipped (no url)");
                return;
            }
            string url = _answerUrl;
            string body = "{\"id\":\"" + id + "\",\"index\":" + index.ToString(CultureInfo.InvariantCulture) + "}";
            System.Threading.ThreadPool.QueueUserWorkItem(delegate
            {
                try
                {
                    using (var client = new WebClient())
                    {
                        client.Encoding = System.Text.Encoding.UTF8;
                        client.Headers[HttpRequestHeader.ContentType] = "application/json; charset=utf-8";
                        string reply = client.UploadString(url, "POST", body);
                        Log("ask answer -> " + reply);
                    }
                }
                catch (Exception ex)
                {
                    Log("ask answer failed: " + ex.Message);
                }
            });
        }

        /// <summary>走位的补间：smoothstep，起步和落地都软一点，看着像"走"过去。</summary>
        void UpdateGlide()
        {
            if (!_gliding) { return; }
            long now = _clock.ElapsedTicks;
            if (now >= _glideUntil)
            {
                Location = _glideTo;
                _gliding = false;
                Log(string.Format("move done ({0},{1})", Location.X, Location.Y));
                ScheduleWander(now);          // 走到地方了，重新开始"待机多久再自己走"
                return;
            }
            if (now < _glideStart) { return; }   // 转身那 240ms 站着不动
            double span = Math.Max(1.0, (double)(_glideUntil - _glideStart));
            double t = Math.Min(1.0, (now - _glideStart) / span);
            double k = t * t * (3.0 - 2.0 * t);
            Location = new Point(
                (int)Math.Round(_glideFrom.X + (_glideTo.X - _glideFrom.X) * k),
                (int)Math.Round(_glideFrom.Y + (_glideTo.Y - _glideFrom.Y) * k));
        }

        /// <summary>姿势/提问卡到点自动收：服务端的超时是它的，宿主不能靠它。</summary>
        void UpdateExpiry()
        {
            long now = _clock.ElapsedTicks;
            if (_pose.Length > 0 && _poseUntil > 0 && now >= _poseUntil)
            {
                Log("act " + _pose + " expired");
                _pose = "";
                _poseUntil = 0;
            }
            if (_ask != null && now >= _askUntil)
            {
                Log("ask expired");
                _ask = null;
                _askLayout = null;
                _askHover = -1;
                _askUntil = 0;
            }
        }

        /// <summary>鼠标指着第几个选项（-1 = 没指着）。命中矩形和画卡用的是同一份。</summary>
        void UpdateAskHover(Point client)
        {
            int hover = -1;
            if (_askLayout != null && _askLayout.Options != null)
            {
                for (int i = 0; i < _askLayout.Options.Length; i += 1)
                {
                    if (_askLayout.Options[i].Contains(client))
                    {
                        hover = i;
                        break;
                    }
                }
            }
            _askHover = hover;
        }

        /// <summary>
        /// 右键菜单。宿主只负责「标签 → 动作名」，点完往服务端 POST 一个动作名，
        /// 具体行为（聚焦主窗、开关麦克风、切面板、隐藏、退出）都在 chat_web 里。
        /// 这样以后加菜单项不用改这里，改服务端就行。
        /// </summary>
        void ShowMenu()
        {
            if (_menu == null)
            {
                int pad = Math.Max(5, (int)Math.Round(6f * _scale));
                int itemW = Math.Max(204, (int)Math.Round(224f * _scale));
                int itemH = Math.Max(30, (int)Math.Round(34f * _scale));
                int sepH = Math.Max(9, (int)Math.Round(11f * _scale));

                _menuRenderer = new PetMenuRenderer(_scale);
                _menu = new ContextMenuStrip();
                _menu.Renderer = _menuRenderer;
                _menu.ShowImageMargin = false;
                _menu.ShowCheckMargin = false;
                _menu.Padding = new Padding(pad);
                _menu.BackColor = PetMenuRenderer.MenuBack;
                _menu.DropShadowEnabled = true;
                _menu.HandleCreated += delegate { PetWindow.ApplyMenuDwm(_menu, _menuRenderer); };
                _menu.Opening += delegate { _menuRenderer.HoveredItem = null; PetWindow.ApplyMenuDwm(_menu, _menuRenderer); };
                _menu.MouseMove += delegate(object s, MouseEventArgs me)
                {
                    ToolStripItem hit = _menu.GetItemAt(me.Location);
                    if (hit is ToolStripSeparator) { hit = null; }
                    if (!ReferenceEquals(hit, _menuRenderer.HoveredItem))
                    {
                        _menuRenderer.HoveredItem = hit;
                        _menu.Cursor = hit != null ? Cursors.Hand : Cursors.Default;
                        _menu.Invalidate();
                    }
                };
                _menu.MouseLeave += delegate
                {
                    if (_menuRenderer.HoveredItem != null)
                    {
                        _menuRenderer.HoveredItem = null;
                        _menu.Cursor = Cursors.Default;
                        _menu.Invalidate();
                    }
                };
                _menu.Closed += delegate
                {
                    _menuRenderer.HoveredItem = null;
                    _menu.Cursor = Cursors.Default;
                };

                _menu.Items.Add(MenuItem("打字", "type", "Ctrl ×2", itemW, itemH, false));
                _menu.Items.Add(MenuItem("语音", "voice", "Alt ×2", itemW, itemH, false));

                _roamMenuItem = new ToolStripMenuItem("自主走动");
                _roamMenuItem.AutoSize = false;
                _roamMenuItem.Size = new Size(itemW, itemH);
                _roamMenuItem.Margin = new Padding(0);
                _roamMenuItem.CheckOnClick = true;
                _roamMenuItem.Checked = _roamEnabled;
                _roamMenuItem.Tag = new PetMenuTag { Action = "roam", IsToggle = true };
                _roamMenuItem.Click += delegate
                {
                    _roamEnabled = _roamMenuItem.Checked;
                    if (_roamEnabled)
                    {
                        long now = _clock.ElapsedTicks;
                        ScheduleWander(now);
                        if (_idleState == IdleState.Wait)
                        {
                            _idleNextDecisionTicks = now + (long)(3.0 * System.Diagnostics.Stopwatch.Frequency);
                        }
                    }
                    else if (_gliding && _glideAuto)
                    {
                        _gliding = false;
                    }
                    Log("roam toggled: " + (_roamEnabled ? "on" : "off"));
                    PostAction(_roamEnabled ? "roam_on" : "roam_off");
                };
                _menu.Items.Add(_roamMenuItem);

                _menu.Items.Add(MenuItem("设置", "settings", null, itemW, itemH, false));
                _menu.Items.Add(MenuItem("隐藏", "hide", "习惯中恢复", itemW, itemH, false));

                var sep = new ToolStripSeparator();
                sep.AutoSize = false;
                sep.Size = new Size(itemW, sepH);
                sep.Margin = new Padding(0);
                _menu.Items.Add(sep);

                _menu.Items.Add(MenuItem("退出 Veyra", "quit", null, itemW, itemH, true));
            }
            if (_roamMenuItem != null)
            {
                _roamMenuItem.Checked = _roamEnabled;
            }
            // 菜单挂在本窗口上：桌宠是置顶窗，菜单自然也在最前面
            _menu.Show(this, PointToClient(Cursor.Position));
        }

        ToolStripMenuItem MenuItem(string text, string action, string hint, int width, int height, bool isDanger)
        {
            var item = new ToolStripMenuItem(text);
            item.AutoSize = false;
            item.Size = new Size(width, height);
            item.Margin = new Padding(0);
            item.Tag = new PetMenuTag { Action = action, Hint = hint, IsDanger = isDanger };
            item.Click += delegate
            {
                var tag = item.Tag as PetMenuTag;
                string act = tag != null ? tag.Action : "";
                // 「打字」不再让服务端把主窗叫出来 —— 直接在头顶弹输入条（Phase 4.6）
                if (act == "type") { ShowInput(); return; }
                PostAction(act);
            };
            return item;
        }

        /// <summary>
        /// 头顶输入条：Ctrl×2（服务端发 input 命令）、右键「打字」、悬停打字按钮都走这里。
        /// 第一次用时才创建 —— 不打字的人永远不多个窗口。
        /// </summary>
        void ShowInput()
        {
            if (_sendUrl.Length == 0)
            {
                Log("input ignored (no send url)");
                return;
            }
            if (_input == null || _input.IsDisposed)
            {
                _input = new PetInputBar(this, _sendUrl, _scale, Log, ShowNote, VisualCenterX);
            }
            // 锚点 = 鱼顶（窗口高 - 鱼高）；直接用窗口顶边会飘到气泡区上面去。
            // 还要让开头顶那两个悬停按钮：它们在气泡区底部那条带上（1.5 倍下 y=272、高 51），
            // 比鱼顶（315）还高 —— 只按鱼顶贴会把它们整个盖住（2026-10-28 用户实测）。
            if (_btnType.Height == 0) { LayoutButtons(); }
            int anchor = Height - _fishHeight;
            if (_btnType.Height > 0) { anchor = Math.Min(anchor, _btnType.Top); }
            _input.Open(anchor);
            Log("input open (anchor " + anchor + "px, bar top " + _input.Top
                + ", bottom " + (_input.Top + _input.Height) + ")");
        }

        /// <summary>在她头顶临时说一句（发送失败之类，不进服务端的气泡通道）。</summary>
        void ShowNote(string text)
        {
            if (string.IsNullOrEmpty(text) || _canvas == null)
            {
                return;
            }
            _bubbleText = text;
            _bubbleUntilTicks = _clock.ElapsedTicks
                + 5000L * System.Diagnostics.Stopwatch.Frequency / 1000L;
            using (var g = Graphics.FromImage(_canvas))
            {
                _layout = LayoutBubble(g, _bubbleText, Width, _metrics);
            }
            Log("note: " + text);
        }

        /// <summary>
        /// 把动作名发给服务端。走后台线程：WebClient 会阻塞，
        /// 放在 UI 线程上会让呼吸卡一下。
        /// </summary>
        void PostAction(string action)
        {
            if (_actionUrl.Length == 0)
            {
                Log("pet action skipped (no url): " + action);
                return;
            }
            string url = _actionUrl;
            string body = "{\"action\":\"" + action + "\"}";
            System.Threading.ThreadPool.QueueUserWorkItem(delegate
            {
                try
                {
                    using (var client = new WebClient())
                    {
                        client.Encoding = System.Text.Encoding.UTF8;
                        client.Headers[HttpRequestHeader.ContentType] = "application/json; charset=utf-8";
                        string reply = client.UploadString(url, "POST", body);
                        Log("pet action " + action + " -> " + reply);
                    }
                }
                catch (Exception ex)
                {
                    // 菜单点了没反应，最可能是服务端已经不在了（健康检查会自己收窗）
                    Log("pet action " + action + " failed: " + ex.Message);
                }
            });
        }

        /// <summary>
        /// 互动动画：戳=压扁再弹回；摸头=飘心；摔晕=左右晃。
        /// 都叠在呼吸之上算倍率/偏移，不改呼吸本身。
        /// </summary>
        void UpdateAnim(out float sx, out float sy, out int shakeX, out double heartsT)
        {
            sx = 1f;
            sy = 1f;
            shakeX = 0;
            heartsT = -1.0;
            if (_anim == 0)
            {
                return;
            }
            long now = _clock.ElapsedTicks;
            if (now >= _animUntil)
            {
                _anim = 0;
                return;
            }
            double t = (now - _animStart) / (double)Math.Max(1L, _animUntil - _animStart);
            if (_anim == 1)
            {
                // 戳：sin(0..pi) 走一个来回，先压扁再弹回，比线性自然
                double k = Math.Sin(Math.Min(1.0, t) * Math.PI);
                sy = (float)(1.0 - 0.14 * k);
                sx = (float)(1.0 + 0.11 * k);
            }
            else if (_anim == 2)
            {
                heartsT = t;
            }
            else
            {
                shakeX = (int)Math.Round(6.0 * Math.Sin(t * Math.PI * 8.0) * (1.0 - t));
            }
        }

        /// <summary>摸头的小爱心：三颗错开时间往上飘、渐隐。</summary>
        void PaintHearts(Graphics g, double t)
        {
            if (t < 0 || t > 1)
            {
                return;
            }
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.CompositingMode = CompositingMode.SourceOver;
            int baseY = _metrics.Area - _metrics.PillH - 6;
            int size = Math.Max(8, (int)(12 * _scale));
            for (int i = 0; i < 3; i += 1)
            {
                double ph = t + i * 0.22;
                if (ph > 1.35)
                {
                    continue;
                }
                double rise = Math.Min(1.0, ph / 1.2);
                int alpha = (int)(230 * (1.0 - rise));
                int y = baseY - (int)(rise * _metrics.Area * 0.55);
                int x = Width / 2 + (i - 1) * (int)(26 * _scale);
                DrawHeart(g, x, y, size, alpha);
            }
        }

        /// <summary>一个简单的爱心形状：两个圆 + 一个向下的三角。</summary>
        public static void DrawHeart(Graphics g, int cx, int cy, int size, int alpha)
        {
            int a = Math.Min(255, Math.Max(0, alpha));
            if (a <= 4)
            {
                return;
            }
            int r = Math.Max(2, size / 3);
            using (var brush = new SolidBrush(Color.FromArgb(a, 255, 118, 148)))
            {
                g.FillEllipse(brush, cx - r, cy - r, r * 2, r * 2);
                g.FillEllipse(brush, cx, cy - r, r * 2, r * 2);
                g.FillPolygon(brush, new[]
                {
                    new PointF(cx - r, cy),
                    new PointF(cx + r * 2, cy),
                    new PointF(cx + r / 2f, cy + r * 2f),
                });
            }
        }

        /// <summary>
        /// 拖动与触摸互动。**不再用系统的「拖标题栏」** —— 那条路拿不到鼠标轨迹，
        /// 也就没法判断"这是戳一下还是拖走"、更算不出甩出去的速度。
        /// 现在自己拖：按下记起点、移动就挪窗口、松手看位移和速度分三种结局
        /// （戳 / 普通拖动 / 甩出）。
        /// </summary>
        protected override void WndProc(ref Message m)
        {
            if (m.Msg == WM_RBUTTONUP)
            {
                ShowMenu();
                return;
            }
            if (m.Msg == WM_LBUTTONDOWN)
            {
                if (_ask != null && _askLayout != null && _askLayout.Options != null)
                {
                    // 点的是提问卡的选项：把答案发回去，别进入拖动/戳
                    Point ap = PointToClient(Cursor.Position);
                    for (int i = 0; i < _askLayout.Options.Length; i += 1)
                    {
                        if (_askLayout.Options[i].Contains(ap))
                        {
                            AnswerAsk(i + 1);
                            return;
                        }
                    }
                }
                if (_buttonsVisible)
                {
                    // 点在悬停按钮上：发动作，别把它当成「拖窗口」
                    Point hp = PointToClient(Cursor.Position);
                    if (_btnType.Contains(hp))
                    {
                        // 悬停按钮的「打字」同样走头顶输入条（Phase 4.6）
                        Log("hover button: type");
                        ShowInput();
                        return;
                    }
                    if (_btnVoice.Contains(hp))
                    {
                        Log("hover button: voice");
                        PostAction("voice");
                        return;
                    }
                }
                if (_flying)
                {
                    // 还在飞就按住：直接停下来，免得抓不住
                    _flying = false;
                    _flyVx = _flyVy = 0;
                }
                // 手动抓起来就接管位置：走位或小蹦到一半被抓住，立刻结束并归位再开始拖动
                CancelHop(true);
                _gliding = false;
                _dragging = true;
                _downScreen = Cursor.Position;
                _downWindow = Location;
                _downTicks = _clock.ElapsedTicks;
                _dragMax = 0;
                _sampleTicks.Clear();
                _samplePos.Clear();
                _sampleTicks.Add(_downTicks);
                _samplePos.Add(_downScreen);
                Capture = true;
                return;
            }
            if (m.Msg == WM_MOUSEMOVE && _dragging)
            {
                // 鼠标捕获可能被系统抢走（弹出 UAC、切窗口…），那时收不到 LBUTTONUP，
                // 不补这一句窗口会"粘"在鼠标上跟着跑
                if ((Control.MouseButtons & MouseButtons.Left) == 0)
                {
                    EndDrag();
                    return;
                }
                MoveDrag();
                return;
            }
            if (m.Msg == WM_LBUTTONUP && _dragging)
            {
                EndDrag();
                return;
            }
            base.WndProc(ref m);
        }

        /// <summary>跟手挪窗口，同时记轨迹（只留最近 150ms，用来算甩出速度）。</summary>
        void MoveDrag()
        {
            Point now = Cursor.Position;
            Location = new Point(
                _downWindow.X + (now.X - _downScreen.X),
                _downWindow.Y + (now.Y - _downScreen.Y));
            _dragMax = Math.Max(
                _dragMax, Math.Max(Math.Abs(now.X - _downScreen.X), Math.Abs(now.Y - _downScreen.Y)));
            long t = _clock.ElapsedTicks;
            _sampleTicks.Add(t);
            _samplePos.Add(now);
            double freq = System.Diagnostics.Stopwatch.Frequency;
            while (_sampleTicks.Count > 2 && (t - _sampleTicks[0]) * 1000.0 / freq > 150.0)
            {
                _sampleTicks.RemoveAt(0);
                _samplePos.RemoveAt(0);
            }
        }

        /// <summary>松手：位移小且没停留 → 戳；速度快 → 甩出去；其余就是普通拖动（不发事件）。</summary>
        void EndDrag()
        {
            _dragging = false;
            Capture = false;
            double freq = System.Diagnostics.Stopwatch.Frequency;
            long elapsedMs = (_clock.ElapsedTicks - _downTicks) * 1000L / (long)freq;

            float vx = 0f, vy = 0f;
            int n = _sampleTicks.Count;
            if (n >= 2)
            {
                double dt = (_sampleTicks[n - 1] - _sampleTicks[0]) / freq;
                if (dt > 0.02)
                {
                    vx = (float)((_samplePos[n - 1].X - _samplePos[0].X) / dt);
                    vy = (float)((_samplePos[n - 1].Y - _samplePos[0].Y) / dt);
                }
            }
            float speed = (float)Math.Sqrt(vx * (double)vx + vy * (double)vy);

            if (speed > 700f)
            {
                _flying = true;
                _gliding = false;    // 甩出去就别再自己走了
                _flyVx = vx;
                _flyVy = vy;
                _flyLastTicks = _clock.ElapsedTicks;
                _flyBounces = 0;
                int minX, maxX, minY, restBottom;
                FlyBounds(out minX, out maxX, out minY, out restBottom);
                Screen scr = CurrentScreen();
                Log(string.Format(
                    "interact throw v={0:0}px/s window={1}x{2} screen={3}x{4} bounds x={5}..{6} y={7}..{8}",
                    speed, Width, Height, scr.Bounds.Width, scr.Bounds.Height,
                    minX, maxX, minY, restBottom));
                PostEvent("throw");
                return;
            }
            if (_dragMax <= 5 && elapsedMs <= 400)
            {
                TouchActivity();
                StartAnim(1, 420);   // 戳：压扁再弹回
                if (_rig != null)
                {
                    _rig.KickSquash(-3.0);
                    _rig.AddImpulse(65.0);
                }
                string zone = PokeZoneFor(_downScreen);
                Log("interact poke (" + zone + ")");
                PostEvent("poke", zone);
                return;
            }
            // 普通拖动松手落地：触发落地 Squash 弹簧 + 头发惯性冲量
            TouchActivity();
            if (_rig != null)
            {
                _rig.KickSquash(-2.6);
                double kick = Math.Max(-140.0, Math.Min(140.0, -vx * 0.12));
                if (Math.Abs(kick) < 18.0) { kick = 28.0; }
                _rig.AddImpulse(kick);
            }
            // 普通拖动：挪了就挪了，不发事件
        }

        /// <summary>按点击纵坐标粗分部位：head（头顶）/ face（脸颊）/ body（身体）。</summary>
        string PokeZoneFor(Point screenPt)
        {
            Point client = PointToClient(screenPt);
            int fishTop = Height - _fishHeight;
            double relY = _fishHeight > 0 ? (client.Y - fishTop) / (double)_fishHeight : 0.5;
            if (relY < 0.28) { return "head"; }
            if (relY < 0.52) { return "face"; }
            return "body";
        }

        /// <summary>解析气泡内联表情标记（&lt;开心&gt;/&lt;害羞&gt;/&lt;委屈&gt;/&lt;惊讶&gt;），返回过滤后的正文与目标表情。</summary>
        string ParseBubbleInlineExpression(string raw, out string exprId)
        {
            exprId = "";
            if (string.IsNullOrEmpty(raw)) { return ""; }
            string[][] tags = new string[][]
            {
                new[] { "<开心>", "开心", "开心" },
                new[] { "<害羞>", "害羞", "害羞" },
                new[] { "<委屈>", "委屈", "害羞" },
                new[] { "<惊讶>", "惊讶", "兴奋" },
                new[] { "<生气>", "生气", "生气" },
                new[] { "<兴奋>", "兴奋", "兴奋" },
            };
            string cleaned = raw;
            for (int i = 0; i < tags.Length; i++)
            {
                if (cleaned.IndexOf(tags[i][0], StringComparison.Ordinal) >= 0)
                {
                    if (exprId.Length == 0)
                    {
                        string primary = tags[i][1];
                        string fallback = tags[i][2];
                        exprId = (_rig != null && _rig.HasExpression(primary)) ? primary : fallback;
                    }
                    cleaned = cleaned.Replace(tags[i][0], "");
                }
            }
            return cleaned.Trim();
        }

        void StartAnim(int kind, int ms)
        {
            _anim = kind;
            _animStart = _clock.ElapsedTicks;
            _animUntil = _animStart + (long)(ms * System.Diagnostics.Stopwatch.Frequency / 1000.0);
        }

        /// <summary>
        /// 甩出时的活动边界。**按鱼的身位算，不按窗口**：窗口上方有整条气泡区（~315px）、
        /// 左右各有透明留白（~87px）。按窗口算的话，鱼离屏幕边还差一大截就先弹回来了
        /// （2026-10-27 用户实测："没撞到边缘就弹回来了，高宽都不对"）。
        ///
        /// 边界全是**算出来的**，没有一个写死的分辨率：屏幕来自系统 API（`WorkingArea` 已经
        /// 扣掉了任务栏，任务栏在上/下/左/右都对），鱼和窗口的尺寸来自当前 DPI 和倍率。
        /// 屏幕取的是**桌宠当前所在那一块**，不是主屏 —— 拖到副屏甩，就按副屏算。
        /// </summary>
        void FlyBounds(out int minX, out int maxX, out int minY, out int restBottom)
        {
            Rectangle work = CurrentScreen().WorkingArea;
            int fishLeft = (Width - _fishWidth) / 2;
            int fishTop = Height - _fishHeight;          // = 气泡区高度
            minX = work.Left - fishLeft;                 // 鱼贴到屏幕左沿
            maxX = work.Right - fishLeft - _fishWidth;   // 鱼贴到屏幕右沿
            minY = work.Top - fishTop;                   // 鱼顶到屏幕上沿
            restBottom = work.Bottom - Height - 12;      // 和启动落点一致
        }

        /// <summary>桌宠现在在哪块屏上（多屏/副屏都按那块算；找不到就退回主屏）。</summary>
        Screen CurrentScreen()
        {
            try
            {
                var center = new Point(Location.X + Width / 2, Location.Y + Height / 2);
                Screen screen = Screen.FromPoint(center);
                if (screen != null && screen.WorkingArea.Width > 0)
                {
                    return screen;
                }
            }
            catch
            {
                // 取不到就按主屏，别让抛出的动画因此停摆
            }
            return Screen.PrimaryScreen;
        }

        /// <summary>甩出去的抛物线：重力 + 边界反弹，落回屏幕底边就停。</summary>
        void UpdateFlight()
        {
            if (!_flying)
            {
                return;
            }
            long now = _clock.ElapsedTicks;
            double dt = (now - _flyLastTicks) / (double)System.Diagnostics.Stopwatch.Frequency;
            _flyLastTicks = now;
            if (dt <= 0 || dt > 0.25)
            {
                dt = 0.016;
            }
            const double gravity = 2600.0;
            float nx = Location.X + (float)(_flyVx * dt);
            float ny = Location.Y + (float)(_flyVy * dt);
            _flyVy += (float)(gravity * dt);

            Rectangle work = Screen.PrimaryScreen.WorkingArea;
            int minX, maxX, minY, restBottom;
            FlyBounds(out minX, out maxX, out minY, out restBottom);
            GC.KeepAlive(work);
            if (ny > restBottom)
            {
                ny = restBottom;
                if (_rig != null)
                {
                    _rig.KickSquash(-3.6);
                    double dirSign = _flyVx >= 0 ? 1.0 : -1.0;
                    _rig.AddImpulse(dirSign * 75.0);
                }
                if (_flyBounces == 0 && Math.Abs(_flyVy) > 900f)
                {
                    _flyVy = -_flyVy * 0.32f;
                    _flyVx *= 0.7f;
                    _flyBounces = 1;
                }
                else
                {
                    _flying = false;
                    _flyVx = _flyVy = 0f;
                    StartAnim(3, 800);   // 摔晕：晃几下
                }
            }
            if (ny < minY)
            {
                ny = minY;
                _flyVy = -_flyVy * 0.4f;
            }
            if (nx < minX)
            {
                nx = minX;
                _flyVx = -_flyVx * 0.5f;
            }
            if (nx > maxX)
            {
                nx = maxX;
                _flyVx = -_flyVx * 0.5f;
            }
            Location = new Point((int)nx, (int)ny);
        }

        /// <summary>
        /// 摸头判定：鼠标在鱼上半身来回横划。不用按键，所以每帧从光标位置看方向反转，
        /// 反转三次就算摸头（和 Coopanion 的"来回划"同一个意思）。
        /// </summary>
        void UpdatePat(Point p, bool onUpperBody)
        {
            long now = _clock.ElapsedTicks;
            double freq = System.Diagnostics.Stopwatch.Frequency;
            if (!onUpperBody || _dragging || _flying)
            {
                _patSwings = 0;
                _patDir = 0;
                return;
            }
            if (_patLastX == 0)
            {
                _patLastX = p.X;
                _patLastTicks = now;
                return;
            }
            int dx = p.X - _patLastX;
            if (Math.Abs(dx) >= 10)
            {
                int dir = Math.Sign(dx);
                bool quick = (now - _patLastTicks) * 1000.0 / freq < 2000.0;
                if (_patDir != 0 && dir != _patDir && quick)
                {
                    _patSwings += 1;
                }
                _patDir = dir;
                _patLastX = p.X;
                _patLastTicks = now;
            }
            if ((now - _patLastTicks) * 1000.0 / freq > 2500.0)
            {
                _patSwings = 0;   // 停手太久就当没在摸
                _patDir = 0;
            }
            if (_patSwings >= 3)
            {
                _patSwings = 0;
                _patDir = 0;
                StartAnim(2, 1400);   // 飘心
                Log("interact pat");
                PostEvent("pat");
            }
        }

        /// <summary>把互动事件发给服务端（措辞、要不要开口都在那边决定）。</summary>
        void PostEvent(string kind, string zone = "")
        {
            if (_eventUrl.Length == 0)
            {
                return;
            }
            string url = _eventUrl;
            string body = string.IsNullOrEmpty(zone)
                ? "{\"kind\":\"" + kind + "\"}"
                : "{\"kind\":\"" + kind + "\",\"zone\":\"" + zone + "\"}";
            System.Threading.ThreadPool.QueueUserWorkItem(delegate
            {
                try
                {
                    using (var client = new WebClient())
                    {
                        client.Encoding = System.Text.Encoding.UTF8;
                        client.Headers[HttpRequestHeader.ContentType] = "application/json; charset=utf-8";
                        client.UploadString(url, "POST", body);
                    }
                }
                catch (Exception ex)
                {
                    Log("pet event " + kind + " failed: " + ex.Message);
                }
            });
        }

        void CheckHealth()
        {
            if (_healthUrl.Length == 0 || System.Threading.Volatile.Read(ref _closing) != 0)
            {
                return;
            }
            // 防重入锁：上次请求未结束时跳过本轮，避免线程池堆积
            if (System.Threading.Interlocked.Exchange(ref _healthBusy, 1) == 1)
            {
                return;
            }
            try
            {
                using (var client = new WebClient())
                {
                    string body = client.DownloadString(_healthUrl);
                    _misses = body.IndexOf("\"ok\"", StringComparison.Ordinal) >= 0 ? 0 : _misses + 1;
                }
            }
            catch
            {
                _misses += 1;
            }
            finally
            {
                System.Threading.Volatile.Write(ref _healthBusy, 0);
            }
            if (_misses >= 2)
            {
                Log("server gone, closing pet");
                ShutdownPet();
            }
        }

        protected override void OnFormClosed(FormClosedEventArgs e)
        {
            System.Threading.Volatile.Write(ref _closing, 1);
            StopPacer();
            if (_health != null) { _health.Dispose(); _health = null; }
            base.OnFormClosed(e);
        }

        /// <summary>桌宠被拖动/走位时，头顶那条输入框跟着走（它是个独立 HWND，不会自己跟）。</summary>
        protected override void OnLocationChanged(EventArgs e)
        {
            base.OnLocationChanged(e);
            if (_input != null && !_input.IsDisposed && _input.Visible)
            {
                _input.FollowOwner();
            }
        }

        /// <summary>桌宠收起来时，输入条也别飘在桌面上。</summary>
        protected override void OnVisibleChanged(EventArgs e)
        {
            base.OnVisibleChanged(e);
            if (!Visible && _input != null && !_input.IsDisposed && _input.Visible)
            {
                _input.Hide();
            }
        }

        protected override void Dispose(bool disposing)
        {
            if (disposing)
            {
                System.Threading.Volatile.Write(ref _closing, 1);
                StopPacer();
                if (_input != null) { _input.Dispose(); _input = null; }
                if (_live != null) { _live.Dispose(); _live = null; }
                if (_liveBmp != null) { _liveBmp.Dispose(); _liveBmp = null; }
                if (_statePoll != null) { _statePoll.Dispose(); _statePoll = null; }
                if (_health != null) { _health.Dispose(); _health = null; }
                if (_menu != null) { _menu.Dispose(); _menu = null; }
                if (_menuRenderer != null) { _menuRenderer.Dispose(); _menuRenderer = null; }
                if (_angryTint != null) { _angryTint.Dispose(); _angryTint = null; }
                // 顺序要紧：先释放 Bitmap，再从常驻 _memDc 还原并销毁 DC，最后删 DIB
                if (_canvas != null) { _canvas.Dispose(); _canvas = null; }
                if (_memDc != IntPtr.Zero)
                {
                    if (_oldDib != IntPtr.Zero) { SelectObject(_memDc, _oldDib); _oldDib = IntPtr.Zero; }
                    DeleteDC(_memDc);
                    _memDc = IntPtr.Zero;
                }
                if (_dib != IntPtr.Zero) { DeleteObject(_dib); _dib = IntPtr.Zero; }
                if (_prescaled != null) { _prescaled.Dispose(); _prescaled = null; }
            }
            base.Dispose(disposing);
        }
    }

    internal sealed class PetMenuTag
    {
        public string Action;
        public string Hint;
        public bool IsToggle;
        public bool IsDanger;
    }

    /// <summary>给右键菜单套上 Win11 原生圆角与淡色边框（桌宠菜单与托盘菜单共用）。</summary>
    internal static void ApplyMenuDwm(ContextMenuStrip menu, PetMenuRenderer renderer)
    {
        if (menu == null || menu.IsDisposed || !menu.IsHandleCreated) { return; }
        try
        {
            int pref = 2; // DWMWCP_ROUND
            bool ok = PetMenuRenderer.DwmSetWindowAttribute(menu.Handle, 33, ref pref, 4) == 0;
            if (renderer != null) { renderer.DwmRounded = ok; }
            int borderColorRef = 0x00EEE2DC; // #DCE2EE in 0x00BBGGRR
            PetMenuRenderer.DwmSetWindowAttribute(menu.Handle, 34, ref borderColorRef, 4);
        }
        catch
        {
            if (renderer != null) { renderer.DwmRounded = false; }
        }
    }

    /// <summary>
    /// 桌宠右键菜单自定义渲染器：奶白 + 电光蓝浅色风格，与头顶输入框及悬停圆钮保持一致。
    /// </summary>
    internal sealed class PetMenuRenderer : ToolStripProfessionalRenderer, IDisposable
    {
        [DllImport("dwmapi.dll")]
        internal static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

        internal static readonly Color MenuBack = Color.FromArgb(247, 248, 252);       // #F7F8FC
        static readonly Color MenuBorder = Color.FromArgb(220, 226, 238);              // #DCE2EE
        static readonly Color SepColor = Color.FromArgb(229, 234, 243);                // #E5EAF3
        static readonly Color HoverBg = Color.FromArgb(220, 232, 255);                 // #DCE8FF
        static readonly Color HoverBorder = Color.FromArgb(195, 216, 255);             // #C3D8FF
        static readonly Color PressedBg = Color.FromArgb(199, 220, 255);               // #C7DCFF
        static readonly Color DangerHoverBg = Color.FromArgb(253, 226, 226);           // #FDE2E2
        static readonly Color DangerHoverBorder = Color.FromArgb(249, 198, 198);       // #F9C6C6
        static readonly Color DangerPressedBg = Color.FromArgb(249, 206, 206);         // #F9CECE
        static readonly Color TextMain = Color.FromArgb(28, 32, 41);                   // #1C2029
        static readonly Color TextHover = Color.FromArgb(29, 78, 216);                 // #1D4ED8
        static readonly Color TextDanger = Color.FromArgb(198, 40, 40);                // #C62828
        static readonly Color TextDangerHover = Color.FromArgb(185, 28, 28);           // #B91C1C
        static readonly Color TextHint = Color.FromArgb(140, 149, 166);                // #8C95A6
        static readonly Color TextHintHover = Color.FromArgb(59, 114, 220);            // #3B72DC
        static readonly Color ToggleOn = Color.FromArgb(59, 130, 246);                 // #3B82F6
        static readonly Color ToggleOff = Color.FromArgb(203, 213, 225);               // #CBD5E1

        readonly float _scale;
        readonly Font _mainFont;
        readonly Font _hintFont;
        public bool DwmRounded;
        public ToolStripItem HoveredItem;

        public PetMenuRenderer(float scale)
        {
            _scale = scale > 0f ? scale : 1f;
            float mainPx = Math.Max(13f, (float)Math.Round(13.5f * _scale));
            float hintPx = Math.Max(11f, (float)Math.Round(11.5f * _scale));
            _mainFont = new Font("Microsoft YaHei", mainPx, FontStyle.Regular, GraphicsUnit.Pixel);
            _hintFont = new Font("Microsoft YaHei", hintPx, FontStyle.Regular, GraphicsUnit.Pixel);
        }

        public void Dispose()
        {
            _mainFont.Dispose();
            _hintFont.Dispose();
        }

        protected override void OnRenderToolStripBackground(ToolStripRenderEventArgs e)
        {
            using (var brush = new SolidBrush(MenuBack))
            {
                e.Graphics.FillRectangle(brush, e.AffectedBounds);
            }
        }

        protected override void OnRenderToolStripBorder(ToolStripRenderEventArgs e)
        {
            if (DwmRounded) { return; }
            using (var pen = new Pen(MenuBorder, 1f))
            {
                e.Graphics.DrawRectangle(pen, 0, 0, e.AffectedBounds.Width - 1, e.AffectedBounds.Height - 1);
            }
        }

        protected override void OnRenderItemCheck(ToolStripItemImageRenderEventArgs e)
        {
            // 右侧自绘拨动开关，不画系统复古勾框
        }

        protected override void OnRenderSeparator(ToolStripSeparatorRenderEventArgs e)
        {
            int inset = Math.Max(8, (int)Math.Round(10f * _scale));
            int y = e.Item.Height / 2;
            using (var pen = new Pen(SepColor, 1f))
            {
                e.Graphics.DrawLine(pen, inset, y, e.Item.Width - inset, y);
            }
        }

        bool IsHot(ToolStripItem item)
        {
            return item != null && item.Enabled
                && (item.Selected || item.Pressed || ReferenceEquals(item, HoveredItem));
        }

        protected override void OnRenderMenuItemBackground(ToolStripItemRenderEventArgs e)
        {
            var g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            var tag = e.Item.Tag as PetMenuTag;
            bool isDanger = tag != null && tag.IsDanger;
            if (IsHot(e.Item))
            {
                float insetX = Math.Max(5f, (float)Math.Round(6f * _scale));
                RectangleF rect = new RectangleF(insetX, 1f, e.Item.Width - insetX * 2f, e.Item.Height - 2f);
                float r = Math.Max(5f, 6.5f * _scale);
                Color fill = isDanger
                    ? (e.Item.Pressed ? DangerPressedBg : DangerHoverBg)
                    : (e.Item.Pressed ? PressedBg : HoverBg);
                Color border = isDanger ? DangerHoverBorder : HoverBorder;
                using (var path = RoundRectPath(rect, r))
                using (var brush = new SolidBrush(fill))
                using (var pen = new Pen(border, 1f))
                {
                    g.FillPath(brush, path);
                    g.DrawPath(pen, path);
                }
            }
        }

        protected override void OnRenderItemText(ToolStripItemTextRenderEventArgs e)
        {
            var g = e.Graphics;
            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.TextRenderingHint = System.Drawing.Text.TextRenderingHint.ClearTypeGridFit;

            var item = e.Item as ToolStripMenuItem;
            var tag = e.Item.Tag as PetMenuTag;
            bool selected = IsHot(e.Item);
            bool isDanger = tag != null && tag.IsDanger;
            int padX = Math.Max(12, (int)Math.Round(14f * _scale));
            int w = e.Item.Width;
            int h = e.Item.Height;

            Color mainColor = !e.Item.Enabled
                ? TextHint
                : (isDanger
                    ? (selected ? TextDangerHover : TextDanger)
                    : (selected ? TextHover : TextMain));

            using (var mainBrush = new SolidBrush(mainColor))
            using (var sfLeft = new StringFormat { LineAlignment = StringAlignment.Center, Alignment = StringAlignment.Near })
            {
                var leftRect = new RectangleF(padX, 0f, w - padX * 2, h);
                g.DrawString(e.Text ?? "", _mainFont, mainBrush, leftRect, sfLeft);
            }

            if (tag != null && tag.IsToggle && item != null)
            {
                float swW = Math.Max(26f, 30f * _scale);
                float swH = Math.Max(14f, 16f * _scale);
                float swX = w - padX - swW;
                float swY = (h - swH) * 0.5f;
                var trackRect = new RectangleF(swX, swY, swW, swH);
                using (var path = RoundRectPath(trackRect, swH * 0.5f))
                using (var trackBrush = new SolidBrush(item.Checked ? ToggleOn : ToggleOff))
                {
                    g.FillPath(trackBrush, path);
                }
                float knobPad = Math.Max(2f, 2.2f * _scale);
                float knobD = swH - knobPad * 2f;
                float knobX = item.Checked ? (swX + swW - knobPad - knobD) : (swX + knobPad);
                float knobY = swY + knobPad;
                using (var knobBrush = new SolidBrush(Color.White))
                {
                    g.FillEllipse(knobBrush, knobX, knobY, knobD, knobD);
                }
            }
            else if (tag != null && !string.IsNullOrEmpty(tag.Hint))
            {
                using (var hintBrush = new SolidBrush(selected ? TextHintHover : TextHint))
                using (var sfRight = new StringFormat { LineAlignment = StringAlignment.Center, Alignment = StringAlignment.Far })
                {
                    var rightRect = new RectangleF(padX, 0f, w - padX * 2, h);
                    g.DrawString(tag.Hint, _hintFont, hintBrush, rightRect, sfRight);
                }
            }
            else if (tag != null && tag.Action == "settings")
            {
                float cx = w - padX - 4f * _scale;
                float cy = h * 0.5f;
                float d = Math.Max(3f, 3.2f * _scale);
                using (var pen = new Pen(selected ? TextHover : TextHint, Math.Max(1.4f, 1.4f * _scale)))
                {
                    pen.StartCap = LineCap.Round;
                    pen.EndCap = LineCap.Round;
                    pen.LineJoin = LineJoin.Round;
                    g.DrawLines(pen, new[]
                    {
                        new PointF(cx - d * 0.5f, cy - d),
                        new PointF(cx + d * 0.6f, cy),
                        new PointF(cx - d * 0.5f, cy + d)
                    });
                }
            }
        }

        static GraphicsPath RoundRectPath(RectangleF rect, float radius)
        {
            float d = Math.Min(radius * 2f, Math.Min(rect.Width, rect.Height));
            var path = new GraphicsPath();
            path.AddArc(rect.X, rect.Y, d, d, 180f, 90f);
            path.AddArc(rect.Right - d, rect.Y, d, d, 270f, 90f);
            path.AddArc(rect.Right - d, rect.Bottom - d, d, d, 0f, 90f);
            path.AddArc(rect.X, rect.Bottom - d, d, d, 90f, 90f);
            path.CloseFigure();
            return path;
        }
    }

    /// <summary>
    /// 桌宠头顶的输入条（2026-10-28，Phase 4.6）。
    ///
    /// **为什么是独立小窗、而不是画进分层窗**：中文必须走系统输入法。分层窗是
    /// UpdateLayeredWindow 贴的一张位图，里面没有真正的 Edit —— 自己画字只能收
    /// WM_CHAR，打不了中文（IME 的组合串根本没地方接）。这里用一个真正的无边框
    /// Form + TextBox，输入法由系统给，中文/拼音/候选框全都正常。
    /// 代价是它是个独立 HWND，所以位置要跟着桌宠走（桌宠 Move 时重算）。
    ///
    /// 交互：Enter 发送 / Esc 关掉 / 点到别处自动关。
    /// 发送走 POST /api/send?t=…（和网页那条路完全一样）；她的回复照旧走气泡，
    /// 这里不重复处理。
    /// </summary>
    class PetInputBar : Form
    {
        const int EM_SETCUEBANNER = 0x1501;

        [DllImport("user32.dll", CharSet = CharSet.Unicode)]
        static extern IntPtr SendMessage(IntPtr hWnd, int msg, IntPtr wParam, string lParam);

        [DllImport("user32.dll")]
        static extern bool SetForegroundWindow(IntPtr hWnd);

        [DllImport("user32.dll")]
        static extern IntPtr GetForegroundWindow();

        [DllImport("user32.dll")]
        static extern uint GetWindowThreadProcessId(IntPtr hWnd, IntPtr processId);

        [DllImport("user32.dll")]
        static extern bool AttachThreadInput(uint idAttach, uint idAttachTo, bool attach);

        [DllImport("kernel32.dll")]
        static extern uint GetCurrentThreadId();

        [DllImport("dwmapi.dll")]
        static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int attrValue, int attrSize);

        const int DWMWA_WINDOW_CORNER_PREFERENCE = 33;
        const int DWMWA_BORDER_COLOR = 34;
        const int DWMWCP_ROUND = 2;

        // 奶白 + 电光蓝浅色方案
        static readonly Color BarBack = Color.FromArgb(247, 248, 252);       // #F7F8FC
        static readonly Color BarLine = Color.FromArgb(220, 226, 238);       // #DCE2EE
        static readonly Color BarLineFocus = Color.FromArgb(59, 130, 246);   // #3B82F6
        static readonly Color BarText = Color.FromArgb(28, 32, 41);          // #1C2029
        static readonly Color SendIdleBg = Color.FromArgb(0xE8, 0xEC, 0xF4); // #E8ECF4
        static readonly Color SendBusyBg = Color.FromArgb(0xDC, 0xE2, 0xEE); // #DCE2EE
        static readonly Color SendActiveBg = Color.FromArgb(59, 130, 246);   // #3B82F6
        static readonly Color SendHoverBg = Color.FromArgb(37, 99, 235);     // #2563EB
        static readonly Color SendArrowIdle = Color.FromArgb(140, 149, 166); // #8C95A6
        static readonly Color SendArrowActive = Color.FromArgb(255, 255, 255); // #FFFFFF

        readonly Form _owner;          // 定位锚：桌宠窗
        readonly string _sendUrl;
        readonly Action<string> _log;
        readonly Action<string> _say;  // 发失败时让桌宠说一句
        readonly Func<int> _centerX;   // 角色头部视觉水平中心（相对 _owner.Left）
        readonly TextBox _box;
        bool _sending;
        bool _dwmRounded;
        bool _focused;
        bool _btnHover;
        Rectangle _sendRect;
        int _headTop;      // 她的头顶在桌宠窗口内的 y（= 窗口高 - 鱼高）
        readonly float _scale;   // 真实 DPI 倍率（1.5 = 150%），和气泡同一把尺子
        readonly int _fontPx;
        readonly int _padX;
        readonly int _padRight;
        readonly int _btnSize;
        readonly int _btnGap;
        readonly int _barWidth;

        public PetInputBar(
            Form owner, string sendUrl, float scale, Action<string> log, Action<string> say,
            Func<int> centerX = null)
        {
            _owner = owner;
            _sendUrl = sendUrl ?? "";
            _log = log ?? delegate { };
            _say = say ?? delegate { };
            _centerX = centerX;
            _scale = scale > 0f ? scale : 1f;
            // 字号按**像素**给（和气泡同一个约定）：这台机器真实 DPI 144，但 WinForms 的
            // DeviceDpi 恒等于 96，用"磅"会渲染成 14px，比气泡的 24px 小一半（2026-10-28 修）。
            _fontPx = Math.Max(13, (int)Math.Round(14.5f * _scale));
            _padX = Math.Max(12, (int)Math.Round(16f * _scale));
            _padRight = Math.Max(6, (int)Math.Round(7f * _scale));
            _btnSize = Math.Max(22, (int)Math.Round(28f * _scale));
            _btnGap = Math.Max(6, (int)Math.Round(8f * _scale));
            _barWidth = Math.Max(220, (int)Math.Round(260f * _scale));
            int barHeight = Math.Max(_fontPx + (int)Math.Round(18f * _scale), (int)Math.Round(42f * _scale));

            FormBorderStyle = FormBorderStyle.None;
            ShowInTaskbar = false;
            TopMost = true;
            StartPosition = FormStartPosition.Manual;
            BackColor = BarBack;
            Opacity = 0.96;
            DoubleBuffered = true;
            Size = new Size(_barWidth, barHeight);

            _box = new TextBox();
            _box.BorderStyle = BorderStyle.None;
            _box.BackColor = BarBack;
            _box.ForeColor = BarText;
            _box.Font = new Font("Microsoft YaHei", _fontPx, FontStyle.Regular, GraphicsUnit.Pixel);
            _box.KeyDown += OnBoxKeyDown;
            _box.TextChanged += delegate { Invalidate(_sendRect); };
            _box.GotFocus += delegate { _focused = true; ApplyBorderColor(true); Invalidate(); };
            _box.LostFocus += delegate { _focused = false; ApplyBorderColor(false); Invalidate(); };
            Controls.Add(_box);

            // 点到别处就收起（正在发送时别收，不然错误提示没地方显示）
            Deactivate += delegate { if (!_sending) { Hide(); } };
        }

        bool HasText()
        {
            return _box != null && !string.IsNullOrWhiteSpace(_box.Text);
        }

        protected override void OnHandleCreated(EventArgs e)
        {
            base.OnHandleCreated(e);
            // Win11 原生抗锯齿圆角与柔和悬浮阴影（Win10 不支持时 catch 退回 Region 兜底）
            try
            {
                int pref = DWMWCP_ROUND;
                _dwmRounded = DwmSetWindowAttribute(Handle, DWMWA_WINDOW_CORNER_PREFERENCE, ref pref, 4) == 0;
            }
            catch
            {
                _dwmRounded = false;
            }
            ApplyBorderColor(_focused);
            // 灰字提示：输入法没在组合时也显示（wParam=1 = 有焦点也显示）
            SendMessage(_box.Handle, EM_SETCUEBANNER, (IntPtr)1, "跟她说点什么…");
        }

        void ApplyBorderColor(bool focused)
        {
            if (!IsHandleCreated) { return; }
            try
            {
                Color c = focused ? BarLineFocus : BarLine;
                int colorRef = c.R | (c.G << 8) | (c.B << 16);
                DwmSetWindowAttribute(Handle, DWMWA_BORDER_COLOR, ref colorRef, 4);
            }
            catch
            {
                // Win10 不支持 DWMWA_BORDER_COLOR：由 OnPaint 描边兜底
            }
        }

        protected override void OnResize(EventArgs e)
        {
            base.OnResize(e);
            // 构造函数里 Size 一赋值就会走到这里，那时 _box 还没建
            if (_box == null) { return; }
            _sendRect = new Rectangle(
                Math.Max(0, Width - _padRight - _btnSize),
                Math.Max(0, (Height - _btnSize) / 2),
                _btnSize,
                _btnSize);
            int boxHeight = _box.PreferredHeight;
            _box.Location = new Point(_padX, Math.Max(1, (Height - boxHeight) / 2));
            _box.Width = Math.Max(20, _sendRect.Left - _btnGap - _padX);
        }

        protected override void OnMouseMove(MouseEventArgs e)
        {
            base.OnMouseMove(e);
            bool hit = _sendRect.Contains(e.Location);
            if (hit != _btnHover)
            {
                _btnHover = hit;
                Invalidate(_sendRect);
            }
            Cursor = (hit && HasText() && !_sending) ? Cursors.Hand : Cursors.Default;
        }

        protected override void OnMouseLeave(EventArgs e)
        {
            base.OnMouseLeave(e);
            if (_btnHover)
            {
                _btnHover = false;
                Invalidate(_sendRect);
            }
            Cursor = Cursors.Default;
        }

        protected override void OnMouseUp(MouseEventArgs e)
        {
            base.OnMouseUp(e);
            if (e.Button == MouseButtons.Left && _sendRect.Contains(e.Location))
            {
                if (!_sending && HasText()) { Send(); }
            }
        }

        protected override void OnPaint(PaintEventArgs e)
        {
            base.OnPaint(e);
            Graphics g = e.Graphics;
            using (var bgBrush = new SolidBrush(BarBack))
            {
                g.FillRectangle(bgBrush, ClientRectangle);
            }
            // Win11 圆角与外边框完全由 DWM 负责，绝不再画胶囊路径；仅 Win10 回退 1px 矩形描边
            if (!_dwmRounded)
            {
                Color borderColor = _focused ? BarLineFocus : BarLine;
                using (var pen = new Pen(borderColor, 1f))
                {
                    g.DrawRectangle(pen, 0, 0, Math.Max(1, Width - 1), Math.Max(1, Height - 1));
                }
            }

            g.SmoothingMode = SmoothingMode.AntiAlias;
            g.PixelOffsetMode = PixelOffsetMode.HighQuality;

            // 右侧内置圆形「发送」按钮（↑）
            if (_sendRect.Width > 0 && _sendRect.Height > 0)
            {
                bool active = HasText() && !_sending;
                Color bg = _sending
                    ? SendBusyBg
                    : (active ? (_btnHover ? SendHoverBg : SendActiveBg) : SendIdleBg);
                Color fg = active ? SendArrowActive : SendArrowIdle;
                using (var fill = new SolidBrush(bg))
                {
                    g.FillEllipse(fill, _sendRect);
                }
                float cx = _sendRect.X + _sendRect.Width / 2f;
                float cy = _sendRect.Y + _sendRect.Height / 2f;
                float arm = _sendRect.Width * 0.21f;
                float topY = cy - arm * 1.05f;
                float botY = cy + arm * 1.15f;
                using (var arrowPen = new Pen(fg, Math.Max(1.6f, 2.0f * _scale)))
                {
                    arrowPen.StartCap = LineCap.Round;
                    arrowPen.EndCap = LineCap.Round;
                    arrowPen.LineJoin = LineJoin.Round;
                    g.DrawLine(arrowPen, cx, botY, cx, topY);
                    g.DrawLine(arrowPen, cx - arm, topY + arm, cx, topY);
                    g.DrawLine(arrowPen, cx + arm, topY + arm, cx, topY);
                }
            }
        }

        /// <summary>弹出来并抢焦点（用户刚按了 Ctrl×2，本来就是要打字）。</summary>
        /// <param name="headTopInOwner">"她的头顶"在桌宠窗口内的 y（= Height - _fishHeight）。
        /// 不能直接用窗口顶边：窗口比鱼高出一条气泡区，那样条子会飘到气泡上面去
        /// （2026-10-28 用户实测："太靠上了"）。</param>
        public void Open(int headTopInOwner)
        {
            _headTop = Math.Max(0, headTopInOwner);
            if (_owner == null || _owner.IsDisposed) { return; }
            FollowOwner();
            if (!Visible) { Show(); }
            ForceForeground();
            _box.Focus();
            _box.SelectAll();
        }

        /// <summary>
        /// 真的把窗口拿到前台（并交出键盘焦点）。
        ///
        /// `Activate()` 在这种场景经常不生效：热键是**别的窗口**收到输入后我们才被唤醒的，
        /// 我们不是前台进程、也没收到"最后一次输入"，Windows 的前台锁会直接把
        /// SetForegroundWindow 拒掉 —— 表现就是「输入条弹出来了，但打字进不去」。
        /// 和 app\window_host.py 的 `_raise()` 同一个办法：先 AttachThreadInput 跟当前
        /// 前台线程绑在一起，再抢，抢完解绑。
        /// </summary>
        void ForceForeground()
        {
            IntPtr fg = GetForegroundWindow();
            uint fgThread = fg == IntPtr.Zero ? 0u : GetWindowThreadProcessId(fg, IntPtr.Zero);
            uint myThread = GetCurrentThreadId();
            bool attached = false;
            try
            {
                if (fgThread != 0 && fgThread != myThread)
                {
                    attached = AttachThreadInput(myThread, fgThread, true);
                }
                SetForegroundWindow(Handle);
                Activate();
            }
            finally
            {
                if (attached)
                {
                    AttachThreadInput(myThread, fgThread, false);
                }
            }
        }

        /// <summary>
        /// 贴在头顶：底边离她头顶 6px。桌宠窗口的上半截是气泡区，所以锚点用
        /// `Height - _fishHeight`（鱼顶）而不是窗口顶边。
        /// </summary>
        public void FollowOwner()
        {
            if (_owner == null || _owner.IsDisposed) { return; }
            Rectangle work = Screen.FromControl(_owner).WorkingArea;
            Width = Math.Min(work.Width - 16, _barWidth);
            int cx = _centerX != null ? _centerX() : _owner.Width / 2;
            Left = _owner.Left + cx - Width / 2;
            Top = _owner.Top + _headTop - Height - 6;
            if (Top < work.Top) { Top = _owner.Top + 6; }   // 头顶放不下就退到窗口里侧
            Left = Math.Max(work.Left + 4, Math.Min(Left, work.Right - Width - 4));
        }

        void OnBoxKeyDown(object sender, KeyEventArgs e)
        {
            if (e.KeyCode == Keys.Enter)
            {
                e.SuppressKeyPress = true;   // 别让 TextBox 发出"叮"一声
                e.Handled = true;
                Send();
            }
            else if (e.KeyCode == Keys.Escape)
            {
                e.SuppressKeyPress = true;
                e.Handled = true;
                Hide();
            }
        }

        void Send()
        {
            string text = (_box.Text ?? "").Trim();
            if (text.Length == 0) { Hide(); return; }
            if (_sendUrl.Length == 0) { _say("没有服务端地址，发不出去"); return; }
            if (_sending) { return; }
            _sending = true;
            _box.Enabled = false;
            Invalidate(_sendRect);
            string body = "{\"text\":" + JsonQuote(text) + "}";
            _log("input send: " + text);
            System.Threading.ThreadPool.QueueUserWorkItem(delegate
            {
                string error = null;
                try
                {
                    using (var client = new WebClient())
                    {
                        client.Encoding = Encoding.UTF8;
                        client.Headers[HttpRequestHeader.ContentType] = "application/json; charset=utf-8";
                        string reply = client.UploadString(_sendUrl, "POST", body);
                        // 服务端成功是 {"ok": true ...}；忙/空话是 {"error": ...} + 4xx
                        if (reply.IndexOf("\"ok\": true", StringComparison.Ordinal) < 0
                            && reply.IndexOf("\"ok\":true", StringComparison.Ordinal) < 0)
                        {
                            error = reply;
                        }
                    }
                }
                catch (Exception ex)
                {
                    // 服务端忙会回 409，WebClient 直接抛 —— 消息里就是原因
                    error = ex.Message;
                }
                try
                {
                    BeginInvoke((Action)delegate
                    {
                        _sending = false;
                        _box.Enabled = true;
                        Invalidate(_sendRect);
                        if (error == null)
                        {
                            _box.Text = "";
                            Hide();
                            _log("input sent");
                        }
                        else
                        {
                            _log("input failed: " + error);
                            string shortMsg = error.Length > 40 ? error.Substring(0, 40) : error;
                            _say("没发出去：" + shortMsg);
                            _box.Focus();
                        }
                    });
                }
                catch
                {
                    // 窗口已经没了：忽略
                }
            });
        }

        static string JsonQuote(string value)
        {
            var sb = new StringBuilder("\"");
            foreach (char c in value)
            {
                switch (c)
                {
                    case '"': sb.Append("\\\""); break;
                    case '\\': sb.Append("\\\\"); break;
                    case '\n': sb.Append("\\n"); break;
                    case '\r': sb.Append("\\r"); break;
                    case '\t': sb.Append("\\t"); break;
                    default:
                        if (c < ' ') { sb.Append("\\u").Append(((int)c).ToString("x4")); }
                        else { sb.Append(c); }
                        break;
                }
            }
            return sb.Append('"').ToString();
        }
    }

    /// <summary>桌宠窗入口；返回进程退出码。</summary>
    public static int Run(
        string figurePath, string healthUrl, string stateUrl, string actionUrl, string eventUrl,
        string answerUrl, string sendUrl, int fishWidth, int windowWidth,
        string title, Breath breath, float bubbleFont, float bubbleWidth,
        string modelDir, string rigJson, bool roamEnabled, Action<string> log)
    {
        Log = log ?? Log;
        // 统一按逻辑像素（DIP）× 真实 DPI 缩放到物理像素，保证 100%/125%/150%/200% 屏视觉大小一致
        float dpiScale = DpiScale(IntPtr.Zero);
        int dipWidth = fishWidth;
        fishWidth = Math.Max(80, (int)Math.Round(dipWidth * dpiScale));
        Log(string.Format("pet width: {0} DIP x {1:0.00} = {2}px", dipWidth, dpiScale, fishWidth));
        Bitmap source;
        RigData rigData = null;
        try
        {
            if (!string.IsNullOrEmpty(rigJson))
            {
                // 数据驱动形象：读 pet.data.json，把 base 部件合成一张静态图（动画由 RigAnimator 逐帧合成）
                rigData = PetRig.Load(rigJson, Log);
                // 窗口按"站姿 + 坐姿"的并集放：坐姿更宽，只按站姿取景会裁掉她的腿。
                // 这里把鱼宽按并集/站姿的比例放大，站姿在屏幕上还是这么多像素。
                Rectangle unionBox = PetRig.UnionBox(rigData);
                Rectangle baseBox = PetRig.BaseBox(rigData);
                if (baseBox.Width > 0 && unionBox.Width > baseBox.Width)
                {
                    int widened = (int)Math.Round(fishWidth * (double)unionBox.Width / baseBox.Width);
                    Log(string.Format("rig 取景: 站姿 {0}x{1}，并集 {2}x{3} → 鱼宽 {4} → {5}",
                        baseBox.Width, baseBox.Height, unionBox.Width, unionBox.Height, fishWidth, widened));
                    fishWidth = widened;
                }
                source = PetRig.ComposeBase(rigData, true, Log);
            }
            else
            {
                source = LoadFigure(figurePath);
            }
        }
        catch (Exception ex)
        {
            Log("figure load failed: " + ex);
            return 3;
        }
        Log(string.Format(
            "figure loaded {0}x{1} from {2}; breath={3:0}ms widen={4:0.000} shorten={5:0.000} drop={6}px",
            source.Width, source.Height, figurePath,
            breath.PeriodMs, breath.Widen, breath.Shorten, breath.Drop));
        Application.EnableVisualStyles();
        uint timerRc = timeBeginPeriod(1);
        Log("timeBeginPeriod(1) rc=" + timerRc);
        try
        {
            using (var form = new PetForm(
                source, fishWidth, windowWidth, healthUrl, stateUrl, actionUrl, eventUrl,
                answerUrl, sendUrl, title, breath, bubbleFont, bubbleWidth, modelDir, rigData, roamEnabled))
            {
                Application.Run(form);
            }
        }
        finally
        {
            timeEndPeriod(1);
        }
        source.Dispose();
        Log("pet exited");
        return 0;
    }
}

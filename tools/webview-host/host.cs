// WebView2 宿主 —— Veyra 的窗口壳。Python 侧由 app\host_webview.py 拉起。
//
// 不要手动编译，跑这个（自动找 SDK DLL、输出到 runtime\webview\）：
//   powershell -NoProfile -ExecutionPolicy Bypass -File tools\webview-host\build.ps1
//
// 参数：host.exe <url> [窗口标题] [图标路径] [--tray] [--launcher=<MineAgent.exe>] [--pet]
// 日志：exe 同目录 webview-host.log（winexe 没有控制台，只能落文件）
//
// 托盘模式（--tray）：关窗只是隐藏，托盘右键能再打开、设开机启动、退出。
// 服务端要是先没了（被 Ctrl+C 或崩了），宿主自己也会退，不留一个孤儿图标。
//
// 桌宠模式（--pet）：无边框、置顶、不进任务栏和 Alt-Tab，是一个 260×460 的小卡片窗口。
// 不做 color key / 鼠标穿透 —— 那套会让「鱼看得见但点不着」（2026-10-25 实测），
// 桌宠要能摸、能拖，就必须让窗口真的吃鼠标。代价是窗口是个矩形卡片，不是抠图。
// 拖动：页面发 drag|dx,dy（屏幕坐标增量），宿主用 SetWindowPosition 挪窗口。
// 桌宠窗必须用独立的 WebView2 用户数据目录（userdata-pet）：同一个目录不允许两个进程同时用；
// 日志也必须是独立的 webview-host-pet.log：主窗占着 webview-host.log 时，后来者会撞共享冲突。
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Drawing.Imaging;
using System.Globalization;
using System.IO;
using System.Net;
using System.Runtime.InteropServices;
using System.Text;
using System.Windows.Forms;
using Microsoft.Win32;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

static class Program
{
    // 与 styles/base.css 的 --bg 保持一致（#f6f7f9）。
    // 原来是深色的 #0a0d13：页面转浅色之后，加载完成前会先闪一块黑。
    static readonly Color Bg = Color.FromArgb(246, 247, 249);

    const int DWMWA_USE_IMMERSIVE_DARK_MODE = 20;
    const int DWMWA_WINDOW_CORNER_PREFERENCE = 33;
    const int DWMWCP_ROUND = 2;
    // Win11 22000+：直接指定标题栏底色/字色（值是 COLORREF，不是 ARGB）
    const int DWMWA_CAPTION_COLOR = 35;
    const int DWMWA_TEXT_COLOR = 36;

    // 标题栏要接住页面最上面那条 header / .rail 的白，才不会是「黑盖子扣在白页面上」
    static readonly Color CaptionColor = Color.FromArgb(255, 255, 255);
    static readonly Color CaptionTextColor = Color.FromArgb(20, 24, 33);   // --text
    const string RUN_KEY = @"Software\Microsoft\Windows\CurrentVersion\Run";
    const string RUN_NAME = "Veyra";

    [DllImport("dwmapi.dll")]
    static extern int DwmSetWindowAttribute(IntPtr hwnd, int attr, ref int value, int size);

    [DllImport("user32.dll")]
    static extern bool SetProcessDpiAwarenessContext(IntPtr context);

    [DllImport("user32.dll")]
    static extern bool SetForegroundWindow(IntPtr hWnd);

    // —— 桌宠模式：窗口样式 + 形状裁剪 ——
    const int GWL_EXSTYLE = -20;
    const long WS_EX_TOOLWINDOW = 0x00000080;
    const int RGN_OR = 2;

    [DllImport("user32.dll", EntryPoint = "GetWindowLongPtr")]
    static extern IntPtr GetWindowLongPtr64(IntPtr hWnd, int nIndex);

    [DllImport("user32.dll", EntryPoint = "GetWindowLong")]
    static extern IntPtr GetWindowLong32(IntPtr hWnd, int nIndex);

    [DllImport("user32.dll", EntryPoint = "SetWindowLongPtr")]
    static extern IntPtr SetWindowLongPtr64(IntPtr hWnd, int nIndex, IntPtr dwNewLong);

    [DllImport("user32.dll", EntryPoint = "SetWindowLong")]
    static extern IntPtr SetWindowLong32(IntPtr hWnd, int nIndex, IntPtr dwNewLong);

    [DllImport("user32.dll")]
    static extern int SetWindowRgn(IntPtr hWnd, IntPtr hRgn, bool redraw);

    [DllImport("gdi32.dll")]
    static extern IntPtr CreateRectRgn(int left, int top, int right, int bottom);

    [DllImport("gdi32.dll")]
    static extern int CombineRgn(IntPtr dest, IntPtr src1, IntPtr src2, int mode);

    [DllImport("gdi32.dll")]
    static extern bool DeleteObject(IntPtr handle);

    static IntPtr GetExStyle(IntPtr hwnd)
    {
        return IntPtr.Size == 8
            ? GetWindowLongPtr64(hwnd, GWL_EXSTYLE)
            : GetWindowLong32(hwnd, GWL_EXSTYLE);
    }

    static void SetExStyle(IntPtr hwnd, long style)
    {
        if (IntPtr.Size == 8)
        {
            SetWindowLongPtr64(hwnd, GWL_EXSTYLE, new IntPtr(style));
        }
        else
        {
            SetWindowLong32(hwnd, GWL_EXSTYLE, new IntPtr(style));
        }
    }

    // —— 托盘诊断：直接调 Shell_NotifyIcon，好拿到 WinForms 会吞掉的返回值 ——
    const uint NIM_ADD = 0x00;
    const uint NIM_DELETE = 0x02;
    const uint NIF_MESSAGE = 0x01;
    const uint NIF_ICON = 0x02;
    const uint NIF_TIP = 0x04;

    [StructLayout(LayoutKind.Sequential, CharSet = CharSet.Unicode)]
    struct NOTIFYICONDATA
    {
        public int cbSize;
        public IntPtr hWnd;
        public uint uID;
        public uint uFlags;
        public uint uCallbackMessage;
        public IntPtr hIcon;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 128)] public string szTip;
        public uint dwState;
        public uint dwStateMask;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 256)] public string szInfo;
        public uint uVersion;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst = 64)] public string szInfoTitle;
        public uint dwInfoFlags;
        public Guid guidItem;
        public IntPtr hBalloonIcon;
    }

    [DllImport("shell32.dll", CharSet = CharSet.Unicode, SetLastError = true)]
    static extern bool Shell_NotifyIcon(uint message, ref NOTIFYICONDATA data);

    [DllImport("user32.dll")]
    static extern IntPtr GetForegroundWindow();

    static StreamWriter Log;
    // ToolStripDropDownMenu restores DefaultPadding when it recalculates layout.
    // Keep the last item clear of the scroll boundary; count this space in the spacers.
    sealed class TrayMenuStrip : ContextMenuStrip
    {
        protected override Padding DefaultPadding { get { return new Padding(0, 2, 0, 2); } }
    }

    static NotifyIcon Tray;
    static ContextMenuStrip TrayMenu;
    static PetWindow.PetMenuRenderer TrayMenuRenderer;
    static bool TrayMode;
    static bool PetMode;
    static bool Quitting;
    static string Origin = "";
    static string Token = "";
    static string Launcher = "";
    static string StatePath = "";

    static void L(string message)
    {
        string line = DateTime.Now.ToString("HH:mm:ss.fff") + "  " + message;
        if (Log != null)
        {
            Log.WriteLine(line);
            Log.Flush();
        }
    }

    /// <summary>浅色标题栏 + Win11 圆角；老系统上这些调用会失败，忽略即可。</summary>
    static void EnableModernFrame(Form form)
    {
        try
        {
            ApplyCaptionTheme(form, false, CaptionColor);
            int round = DWMWCP_ROUND;
            DwmSetWindowAttribute(form.Handle, DWMWA_WINDOW_CORNER_PREFERENCE, ref round, sizeof(int));
        }
        catch (Exception ex)
        {
            L("modern frame skipped: " + ex.Message);
        }
    }

    /// <summary>页面切浅色/深色时同步原生标题栏；bg 是页面当前的 --bg。</summary>
    static void ApplyCaptionTheme(Form form, bool dark, Color bg)
    {
        IntPtr hwnd = form.Handle;
        int mode = dark ? 1 : 0;
        int hrDark = DwmSetWindowAttribute(hwnd, DWMWA_USE_IMMERSIVE_DARK_MODE, ref mode, sizeof(int));
        int caption = ToColorRef(bg);
        int hrCaption = DwmSetWindowAttribute(hwnd, DWMWA_CAPTION_COLOR, ref caption, sizeof(int));
        Color text = dark ? Color.FromArgb(242, 244, 248) : CaptionTextColor;
        int captionText = ToColorRef(text);
        int hrText = DwmSetWindowAttribute(hwnd, DWMWA_TEXT_COLOR, ref captionText, sizeof(int));
        L("caption theme dark=" + dark + " bg=" + bg.R + "," + bg.G + "," + bg.B
          + " hr=" + hrDark + "/" + hrCaption + "/" + hrText);
    }

    /// <summary>System.Drawing.Color → COLORREF（0x00BBGGRR）。DWM 要的是这个通道顺序。</summary>
    static int ToColorRef(Color color)
    {
        return (color.B << 16) | (color.G << 8) | color.R;
    }

    /// <summary>默认窗口大小：按屏幕比例的 68% 宽 / 78% 高，居中。</summary>
    static Rectangle DefaultBounds()
    {
        Rectangle area = Screen.PrimaryScreen.WorkingArea;
        int width = Math.Min(Math.Max(1280, (int)(area.Width * 0.68)), area.Width);
        int height = Math.Min(Math.Max(860, (int)(area.Height * 0.78)), area.Height);
        return new Rectangle(
            area.Left + (area.Width - width) / 2,
            area.Top + (area.Height - height) / 2,
            width,
            height);
    }

    static int ReadInt(System.Collections.Generic.Dictionary<string, string> map, string key, int fallback)
    {
        string raw;
        if (!map.TryGetValue(key, out raw))
        {
            return fallback;
        }
        int value;
        return int.TryParse(raw, out value) ? value : fallback;
    }

    /// <summary>恢复上次的窗口大小/位置；没有或者不可信就用默认。</summary>
    static void ApplyGeometry(Form form)
    {
        if (StatePath.Length > 0 && File.Exists(StatePath))
        {
            try
            {
                var map = new System.Collections.Generic.Dictionary<string, string>();
                foreach (string line in File.ReadAllLines(StatePath))
                {
                    int idx = line.IndexOf('=');
                    if (idx > 0)
                    {
                        map[line.Substring(0, idx).Trim().ToLowerInvariant()] = line.Substring(idx + 1).Trim();
                    }
                }
                int w = ReadInt(map, "w", 0);
                int h = ReadInt(map, "h", 0);
                if (w >= 800 && h >= 560)
                {
                    Rectangle rect = new Rectangle(ReadInt(map, "x", 0), ReadInt(map, "y", 0), w, h);
                    bool onScreen = false;
                    foreach (Screen screen in Screen.AllScreens)
                    {
                        if (screen.WorkingArea.IntersectsWith(rect))
                        {
                            onScreen = true;
                            break;
                        }
                    }
                    if (!onScreen)
                    {
                        // 换了显示器 / 拔了副屏：别把窗口丢在看不见的地方
                        rect = DefaultBounds();
                        L("saved geometry off-screen, using default");
                    }
                    else
                    {
                        // 只「相交」不算数（2026-11-10 P0）：在 2560 宽的屏上存下的
                        // 1740 宽窗口，换到小屏后仍然「相交」，于是窗口右边有一大截
                        // 停在屏幕外面。页面照旧按窗口的真实宽度排版，用户看到的却是
                        // 「页面比窗口宽、右边被切、主人自己的气泡看不见」——那并不是
                        // WebView2 没跟着窗口走，是窗口本身就比屏幕宽。
                        // 所以按窗口所在的那块屏，把窗口整体夹回可见范围。
                        Rectangle work = Screen.FromRectangle(rect).WorkingArea;
                        int fitW = Math.Min(rect.Width, work.Width);
                        int fitH = Math.Min(rect.Height, work.Height);
                        int fitX = Math.Max(work.Left, Math.Min(rect.X, work.Right - fitW));
                        int fitY = Math.Max(work.Top, Math.Min(rect.Y, work.Bottom - fitH));
                        Rectangle clamped = new Rectangle(fitX, fitY, fitW, fitH);
                        if (clamped != rect)
                        {
                            L("geometry clamped " + rect + " -> " + clamped);
                            rect = clamped;
                        }
                    }
                    form.StartPosition = FormStartPosition.Manual;
                    form.Bounds = rect;
                    if (ReadInt(map, "max", 0) == 1)
                    {
                        form.WindowState = FormWindowState.Maximized;
                    }
                    L("geometry restored " + rect);
                    return;
                }
            }
            catch (Exception ex)
            {
                L("geometry read failed: " + ex.Message);
            }
        }
        form.StartPosition = FormStartPosition.Manual;
        form.Bounds = DefaultBounds();
        L("geometry default " + form.Bounds);
    }

    static void SaveGeometry(Form form)
    {
        if (StatePath.Length == 0)
        {
            return;
        }
        try
        {
            // 收起/最小化时 Bounds 会变成 -32000 之类的位置，那不是用户想要的尺寸，
            // 用 RestoreBounds；两边都不像话就直接不记，保住上一次的值。
            Rectangle rect = form.WindowState == FormWindowState.Normal && form.Visible
                ? form.Bounds
                : form.RestoreBounds;
            if (rect.Width < 700 || rect.Height < 500 || rect.X < -10000 || rect.Y < -10000)
            {
                L("geometry skipped (suspicious " + rect + ")");
                return;
            }
            string dir = Path.GetDirectoryName(StatePath);
            if (!string.IsNullOrEmpty(dir))
            {
                Directory.CreateDirectory(dir);
            }
            File.WriteAllLines(
                StatePath,
                new string[]
                {
                    "x=" + rect.X,
                    "y=" + rect.Y,
                    "w=" + rect.Width,
                    "h=" + rect.Height,
                    "max=" + (form.WindowState == FormWindowState.Maximized ? "1" : "0"),
                },
                Encoding.UTF8);
            L("geometry saved " + rect);
        }
        catch (Exception ex)
        {
            L("geometry save failed: " + ex.Message);
        }
    }

    // —— 开机启动（HKCU 的 Run 键，不需要管理员）——
    static bool StartupEnabled()
    {
        try
        {
            using (RegistryKey key = Registry.CurrentUser.OpenSubKey(RUN_KEY))
            {
                return key != null && key.GetValue(RUN_NAME) != null;
            }
        }
        catch (Exception ex)
        {
            L("startup read failed: " + ex.Message);
            return false;
        }
    }

    static void SetStartup(bool on)
    {
        try
        {
            using (RegistryKey key = Registry.CurrentUser.CreateSubKey(RUN_KEY))
            {
                if (on && Launcher.Length > 0)
                {
                    key.SetValue(RUN_NAME, "\"" + Launcher + "\"");
                }
                else
                {
                    key.DeleteValue(RUN_NAME, false);
                }
            }
            L("startup -> " + on);
            return;
        }
        catch (Exception ex)
        {
            // 有些受限令牌不让进程直接写 Run 键，但签名过的 reg.exe 通常放行
            L("startup via registry failed (" + ex.Message + "), trying reg.exe");
        }

        try
        {
            var psi = new System.Diagnostics.ProcessStartInfo("reg.exe");
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            psi.RedirectStandardOutput = true;
            psi.RedirectStandardError = true;
            if (on && Launcher.Length > 0)
            {
                psi.Arguments = "add HKCU\\" + RUN_KEY + " /v " + RUN_NAME + " /d \"" + Launcher + "\" /f";
            }
            else
            {
                psi.Arguments = "delete HKCU\\" + RUN_KEY + " /v " + RUN_NAME + " /f";
            }
            using (var proc = System.Diagnostics.Process.Start(psi))
            {
                string err = proc.StandardError.ReadToEnd();
                proc.WaitForExit(5000);
                L("startup via reg.exe -> " + on + " exit=" + proc.ExitCode + " " + err.Trim());
            }
        }
        catch (Exception ex)
        {
            L("startup failed: " + ex.Message);
        }
    }

    // —— WebView2 掉画自愈 ——
    // 症状（2026-10-27 用户报）：双击 Ctrl 把窗口置前后，偶尔整块内容不见，
    // 只剩窗体背景色和标题栏；单看日志没有 PROCESS FAILED，说明渲染进程还活着，
    // 丢的是合成面。原因是置前走的是 window_host._raise() 里的
    // ShowWindow(SW_RESTORE)：直接对 HWND 下手，绕过了 WinForms；
    // 窗口尺寸没变，WebView2 就收不到 WM_SIZE，合成面丢了不会重建。
    // 对策：每次激活先强制失效重绘，再抖 1 像素造出两次 WM_SIZE。
    static System.Windows.Forms.Timer _nudgeTimer;
    static DateTime _lastNudge = DateTime.MinValue;
    static DateTime _lastNudgeLog = DateTime.MinValue;
    static DateTime _lastBoundsLog = DateTime.MinValue;

    static void NudgeWebView(WebView2 web)
    {
        if (web == null || web.IsDisposed || web.Width <= 1 || web.Height <= 1)
        {
            return;
        }
        DateTime now = DateTime.Now;
        if ((now - _lastNudge).TotalMilliseconds < 1500)
        {
            return;   // 双击 Ctrl 是连按，别每次激活都抖
        }
        _lastNudge = now;

        if (_nudgeTimer == null)
        {
            _nudgeTimer = new System.Windows.Forms.Timer();
            _nudgeTimer.Interval = 60;
            _nudgeTimer.Tick += delegate(object s, EventArgs e)
            {
                _nudgeTimer.Stop();
                if (web == null || web.IsDisposed) { return; }
                try
                {
                    web.Dock = DockStyle.Fill;   // 恢复布局 → 第二次 WM_SIZE
                }
                catch (Exception ex)
                {
                    L("webview nudge restore failed: " + ex.Message);
                }
            };
        }
        try
        {
            web.Invalidate();
            web.Update();
            Size size = web.Size;
            // 停靠控件直接改 Width 会被布局改回去，先解除停靠再抖
            web.Dock = DockStyle.None;
            web.Size = new Size(Math.Max(1, size.Width - 1), size.Height);
            _nudgeTimer.Start();
            if ((now - _lastNudgeLog).TotalSeconds > 10)
            {
                _lastNudgeLog = now;   // 限流：一次会话里留几行就够定位了
                L("webview nudged " + size.Width + "x" + size.Height);
            }
        }
        catch (Exception ex)
        {
            L("webview nudge failed: " + ex.Message);
            try { web.Dock = DockStyle.Fill; } catch { }
        }
    }

    static void OpenWindow(Form form)
    {
        try
        {
            form.Show();
            if (form.WindowState == FormWindowState.Minimized)
            {
                form.WindowState = FormWindowState.Normal;
            }
            form.Activate();
            SetForegroundWindow(form.Handle);
            L("window shown");
        }
        catch (Exception ex)
        {
            L("show failed: " + ex.Message);
        }
    }

    static void AskServerToQuit()
    {
        if (Origin.Length == 0)
        {
            return;
        }
        string url = Origin + "/api/quit" + (Token.Length > 0 ? "?t=" + Token : "");
        try
        {
            using (var client = new WebClient())
            {
                client.Headers[HttpRequestHeader.ContentType] = "application/json";
                client.UploadString(url, "POST", "{}");
            }
            L("asked server to quit");
        }
        catch (Exception ex)
        {
            L("server quit request failed: " + ex.Message);
        }
    }

    static void DisposeTrayMenu()
    {
        ContextMenuStrip menu = TrayMenu;
        PetWindow.PetMenuRenderer renderer = TrayMenuRenderer;
        TrayMenu = null;
        TrayMenuRenderer = null;
        if (menu != null)
        {
            try { menu.Dispose(); } catch { }
        }
        if (renderer != null)
        {
            try { renderer.Dispose(); } catch { }
        }
    }

    static void ShutdownTray()
    {
        if (Tray != null)
        {
            try { Tray.Visible = false; } catch { }
            try { Tray.ContextMenuStrip = null; } catch { }
            try { Tray.Dispose(); } catch { }
            Tray = null;
        }
        DisposeTrayMenu();
    }

    static string QuoteArg(string value)
    {
        return "\"" + (value ?? "").Replace("\"", "\\\"") + "\"";
    }

    static bool RestartAvailable()
    {
        return !string.IsNullOrEmpty(Launcher) && File.Exists(Launcher);
    }

    static string RestartUnavailableHint()
    {
        return string.IsNullOrEmpty(Launcher) ? "未配置启动器" : "找不到启动器";
    }

    static bool HealthReachable(string origin)
    {
        if (string.IsNullOrEmpty(origin))
        {
            return false;
        }
        try
        {
            string url = origin.TrimEnd('/') + "/api/health";
            HttpWebRequest request = (HttpWebRequest)WebRequest.Create(url);
            request.Method = "GET";
            request.Timeout = 1000;
            request.ReadWriteTimeout = 1000;
            request.Proxy = null;
            request.KeepAlive = false;
            using (HttpWebResponse response = (HttpWebResponse)request.GetResponse())
            {
                int code = (int)response.StatusCode;
                return code >= 200 && code < 400;
            }
        }
        catch
        {
            return false;
        }
    }

    static int RunRestartWorker(string[] args)
    {
        string origin = "";
        string launcher = "";
        foreach (string arg in args)
        {
            if (arg.StartsWith("--restart-origin=", StringComparison.Ordinal))
            {
                origin = arg.Substring("--restart-origin=".Length).Trim('"');
            }
            else if (arg.StartsWith("--restart-launcher=", StringComparison.Ordinal))
            {
                launcher = arg.Substring("--restart-launcher=".Length).Trim('"');
            }
        }
        if (string.IsNullOrEmpty(launcher) || !File.Exists(launcher))
        {
            return 1;
        }
        System.Diagnostics.Stopwatch watch = System.Diagnostics.Stopwatch.StartNew();
        while (true)
        {
            long elapsed = watch.ElapsedMilliseconds;
            bool reachable = HealthReachable(origin);
            if (!reachable && elapsed >= 1500)
            {
                break;
            }
            if (elapsed >= 6000)
            {
                break;
            }
            System.Threading.Thread.Sleep(250);
        }
        try
        {
            System.Diagnostics.ProcessStartInfo launch = new System.Diagnostics.ProcessStartInfo();
            launch.FileName = launcher;
            launch.UseShellExecute = true;
            launch.WorkingDirectory = Path.GetDirectoryName(launcher);
            System.Diagnostics.Process.Start(launch);
            return 0;
        }
        catch
        {
            return 1;
        }
    }

    static void Restart(Form form)
    {
        if (!RestartAvailable())
        {
            return;
        }
        // 先让旧后端走正常退出流程，再由无窗口 worker 等端口真正释放后拉起启动器，
        // 避免新实例撞上还没退干净的旧进程（单实例/端口竞态）。
        AskServerToQuit();
        try
        {
            string exe = Application.ExecutablePath;
            System.Diagnostics.ProcessStartInfo worker = new System.Diagnostics.ProcessStartInfo();
            worker.FileName = exe;
            worker.Arguments =
                "--restart-worker "
                + QuoteArg("--restart-origin=" + Origin)
                + " "
                + QuoteArg("--restart-launcher=" + Launcher);
            worker.UseShellExecute = false;
            worker.CreateNoWindow = true;
            worker.WorkingDirectory = Path.GetDirectoryName(exe);
            System.Diagnostics.Process.Start(worker);
            L("restart worker started");
        }
        catch (Exception ex)
        {
            L("restart worker failed: " + ex.Message);
        }
        Quit(form, false);
    }

    static void Quit(Form form, bool askServer)
    {
        Quitting = true;
        if (_healthTimer != null)
        {
            try { _healthTimer.Stop(); } catch { }
        }
        if (askServer)
        {
            AskServerToQuit();
        }
        ShutdownTray();
        try { form.Close(); } catch { }
        Application.Exit();
    }

    static ToolStripMenuItem TrayItem(
        string text, string action, string hint, int width, int height, bool isDanger, bool isToggle)
    {
        var item = new ToolStripMenuItem(text);
        item.AutoSize = false;
        item.Size = new Size(width, height);
        item.Margin = Padding.Empty;
        item.Tag = new PetWindow.PetMenuTag
        {
            Action = action,
            Hint = hint,
            IsDanger = isDanger,
            IsToggle = isToggle,
        };
        return item;
    }

    static void SetupTray(Form form, WebView2 web)
    {
        ShutdownTray();
        // SetupTray 时窗体的 DeviceDpi 可能还是 96（进程刚启/DPI 感知尚未刷新），
        // 同时从屏幕 DC 取真实 DPI，两者取大，避免菜单按 96 缩小后被裁切。
        float scale = 1f;
        try
        {
            if (form.DeviceDpi > 0) scale = Math.Max(scale, form.DeviceDpi / 96f);
        }
        catch { }
        try
        {
            using (Graphics screenGraphics = Graphics.FromHwnd(IntPtr.Zero))
            {
                if (screenGraphics.DpiX > 0) scale = Math.Max(scale, screenGraphics.DpiX / 96f);
            }
        }
        catch { }
        scale = Math.Max(1f, scale);
        int pad = Math.Max(6, (int)Math.Round(6f * scale));
        int itemW = Math.Max(204, (int)Math.Round(220f * scale));
        int itemH = Math.Max(34, (int)Math.Round(36f * scale));
        int sepH = Math.Max(10, (int)Math.Round(11f * scale));

        PetWindow.PetMenuRenderer renderer = new PetWindow.PetMenuRenderer(scale);
        ContextMenuStrip menu = new TrayMenuStrip();
        menu.Renderer = renderer;
        menu.ShowImageMargin = false;
        menu.ShowCheckMargin = false;
        menu.AutoSize = false;
        menu.LayoutStyle = ToolStripLayoutStyle.VerticalStackWithOverflow;
        menu.Padding = new Padding(0, 2, 0, 2);
        menu.BackColor = PetWindow.PetMenuRenderer.MenuBack;
        menu.DropShadowEnabled = true;

        ToolStripMenuItem startup = null;
        ToolStripMenuItem restart = null;
        ToolStripMenuItem firstItem = TrayItem("显示窗口", "show", "", itemW, itemH, false, false);
        bool aligningWidths = false;
        Action alignWidths = delegate
        {
            if (aligningWidths || menu.IsDisposed || menu.Disposing) return;
            int left = Math.Max(0, firstItem.Bounds.Left);
            int innerW = Math.Max(1, menu.ClientSize.Width - left * 2);
            // Changing an item's width can trigger another LayoutCompleted.
            aligningWidths = true;
            try
            {
                foreach (ToolStripItem item in menu.Items)
                {
                    if (item.Width != innerW) item.Width = innerW;
                }
            }
            finally { aligningWidths = false; }
        };
        int totalItemsHeight = menu.Padding.Vertical;
        menu.HandleCreated += delegate { PetWindow.ApplyMenuDwm(menu, renderer); };
        menu.Opening += delegate
        {
            renderer.HoveredItem = null;
            menu.Cursor = Cursors.Default;
            Size fixedSize = new Size(itemW, totalItemsHeight);
            if (menu.Size != fixedSize) menu.Size = fixedSize;
            alignWidths();
            if (startup != null) startup.Checked = StartupEnabled();
            if (restart != null)
            {
                bool restartReady = RestartAvailable();
                restart.Enabled = restartReady;
                PetWindow.PetMenuTag restartTag = restart.Tag as PetWindow.PetMenuTag;
                if (restartTag != null)
                {
                    restartTag.Hint = restartReady ? "" : RestartUnavailableHint();
                }
                restart.Invalidate();
            }
            if (startup != null) startup.Invalidate();
            PetWindow.ApplyMenuDwm(menu, renderer);
        };
        menu.MouseMove += delegate(object s, MouseEventArgs me)
        {
            ToolStripItem hit = menu.GetItemAt(me.Location);
            if (!(hit is ToolStripMenuItem)) hit = null;
            if (!ReferenceEquals(hit, renderer.HoveredItem))
            {
                renderer.HoveredItem = hit;
                menu.Cursor = hit != null ? Cursors.Hand : Cursors.Default;
                menu.Invalidate();
            }
        };
        menu.MouseLeave += delegate
        {
            if (renderer.HoveredItem != null)
            {
                renderer.HoveredItem = null;
                menu.Cursor = Cursors.Default;
                menu.Invalidate();
            }
        };
        menu.Closed += delegate
        {
            renderer.HoveredItem = null;
            menu.Cursor = Cursors.Default;
            menu.Invalidate();
        };

        Func<ToolStripLabel> spacer = delegate
        {
            return new ToolStripLabel("")
            {
                AutoSize = false, Size = new Size(itemW, pad - menu.Padding.Top),
                Margin = Padding.Empty, Padding = Padding.Empty, Enabled = false
            };
        };
        menu.Items.Add(spacer());
        firstItem.Click += delegate { OpenWindow(form); };
        menu.Items.Add(firstItem);

        ToolStripMenuItem reload = TrayItem("重新载入页面", "reload", null, itemW, itemH, false, false);
        reload.Click += delegate
        {
            OpenWindow(form);
            try { web.Reload(); } catch { }
        };
        menu.Items.Add(reload);

        ToolStripMenuItem resetSize = TrayItem("重置窗口大小", "reset_size", null, itemW, itemH, false, false);
        resetSize.Click += delegate
        {
            form.WindowState = FormWindowState.Normal;
            form.Bounds = DefaultBounds();
            SaveGeometry(form);
            OpenWindow(form);
        };
        menu.Items.Add(resetSize);

        startup = TrayItem("开机启动", "startup", null, itemW, itemH, false, true);
        startup.Checked = StartupEnabled();
        startup.Click += delegate
        {
            bool next = !startup.Checked;
            SetStartup(next);
            startup.Checked = StartupEnabled();
            menu.Invalidate();
        };
        menu.Items.Add(startup);

        ToolStripSeparator separator = new ToolStripSeparator();
        separator.AutoSize = false;
        separator.Size = new Size(itemW, sepH);
        separator.Margin = Padding.Empty;
        menu.Items.Add(separator);

        bool canRestart = RestartAvailable();
        restart = TrayItem(
            "重启", "restart", canRestart ? "" : RestartUnavailableHint(),
            itemW, itemH, false, false);
        restart.Enabled = canRestart;
        restart.Click += delegate
        {
            if (RestartAvailable()) Restart(form);
        };
        menu.Items.Add(restart);

        ToolStripMenuItem quit = TrayItem("退出", "quit", null, itemW, itemH, true, false);
        quit.Click += delegate { Quit(form, true); };
        menu.Items.Add(quit);
        menu.Items.Add(spacer());

        foreach (ToolStripItem item in menu.Items)
        {
            totalItemsHeight += item.Height;
        }
        menu.LayoutCompleted += delegate { alignWidths(); };
        menu.Size = new Size(itemW, totalItemsHeight);

        TrayMenu = menu;
        TrayMenuRenderer = renderer;
        Tray = new NotifyIcon();
        Tray.Icon = form.Icon != null ? form.Icon : SystemIcons.Application;
        Tray.Text = titleForTray(form.Text);
        Tray.ContextMenuStrip = menu;
        Tray.DoubleClick += delegate { OpenWindow(form); };
        Tray.Visible = true;
        L("tray ready");
        ProbeTrayIcon(form);
    }

    /// <summary>
    /// 托盘诊断：WinForms 的 NotifyIcon 会把 Shell_NotifyIcon 的失败静默吞掉，
    /// 日志里照样写 tray ready。这里用另一个 uID 自己加一次、马上删掉，
    /// 把真实的返回值写进日志——托盘不显示时，这是唯一能分清「系统拒绝」和
    /// 「我们自己没加成功」的证据。
    /// </summary>
    static void ProbeTrayIcon(Form form)
    {
        try
        {
            var nid = new NOTIFYICONDATA();
            nid.cbSize = Marshal.SizeOf(typeof(NOTIFYICONDATA));
            nid.hWnd = form.Handle;
            nid.uID = 0xABCD;
            nid.uFlags = NIF_MESSAGE | NIF_ICON | NIF_TIP;
            nid.uCallbackMessage = 0x0400 + 0x10;
            nid.hIcon = (form.Icon != null ? form.Icon : SystemIcons.Application).Handle;
            nid.szTip = "tray-probe";
            bool added = Shell_NotifyIcon(NIM_ADD, ref nid);
            int err = Marshal.GetLastWin32Error();
            L("probe NIM_ADD ok=" + added + " err=" + err + " cbSize=" + nid.cbSize);
            if (added)
            {
                Shell_NotifyIcon(NIM_DELETE, ref nid);
            }
        }
        catch (Exception ex)
        {
            L("probe failed: " + ex.Message);
        }
    }

    static string titleForTray(string text)
    {
        // NotifyIcon.Text 上限 63 个字符，中文也算字符
        if (string.IsNullOrEmpty(text))
        {
            return "Veyra";
        }
        return text.Length > 60 ? text.Substring(0, 60) : text;
    }

    /// <summary>服务端没了就自己退，别留一个点不动的托盘图标。</summary>
    ///
    /// 2026-11-21 查明它以前**从来没生效过**：定时器是局部变量
    /// （`var timer = new Timer()`），闭包只自引、没有 GC 根，被回收后定时器
    /// 静默失效 —— 服务停了，窗口能赖在桌面上一个多小时。
    /// 所以这里提到静态字段（同 `_nudgeTimer` 的做法），并做幂等保护。
    static System.Windows.Forms.Timer _healthTimer;

    // 主动开口的托盘气泡：服务端通过 /api/host/notice 给一句，这里只在自己不在前台时弹。
    static int _noticeSeq = -1;

    /// <summary>
    /// 取一条「她想说给你听」的话（网页版主动开口）。窗口在前台就不弹——页面里已经看得到。
    /// 每 3 秒跟着探活一起问，服务端返回 {id, text}；id 比手里的大才算新的。
    /// </summary>
    static void CheckTrayNotice(Form form)
    {
        if (Origin.Length == 0 || Tray == null)
        {
            return;
        }
        try
        {
            string url = Origin + "/api/host/notice?since=" + _noticeSeq
                + (Token.Length > 0 ? "&t=" + Token : "");
            string body;
            using (var client = new WebClient())
            {
                // 服务端发的是 UTF-8（Content-Type 里也写了 charset），但 WebClient 会忽略它、
                // 退回系统 ANSI（这台机器是 GBK）→ 中文变乱码。必须显式指定。
                client.Encoding = Encoding.UTF8;
                body = client.DownloadString(url);
            }
            int id = JsonInt(body, "id");
            if (_noticeSeq < 0)
            {
                // 第一次只记基线（服务端没通知时会回 0），不把旧通知补弹一遍
                _noticeSeq = Math.Max(0, id);
                return;
            }
            if (id <= _noticeSeq)
            {
                return;
            }
            _noticeSeq = id;
            string text = JsonString(body, "text");
            if (text.Length == 0)
            {
                return;
            }
            bool front = form.Visible && GetForegroundWindow() == form.Handle;
            if (front)
            {
                L("notice (in foreground, skipped balloon): " + text);
                return;
            }
            L("tray balloon: " + text);
            try
            {
                Tray.ShowBalloonTip(5000, "Veyra", text, ToolTipIcon.None);
            }
            catch (Exception exc)
            {
                L("balloon failed: " + exc.Message);
            }
        }
        catch
        {
            // 服务没起来/正在重启：下一次再问
        }
    }

    /// <summary>从服务端那点固定格式的 JSON 里抠字段（不想为了两行引一个 JSON 库）。</summary>
    static string JsonRaw(string body, string key)
    {
        string needle = "\"" + key + "\":";
        int at = body.IndexOf(needle, StringComparison.Ordinal);
        if (at < 0)
        {
            return "";
        }
        int i = at + needle.Length;
        while (i < body.Length && (body[i] == ' ' || body[i] == '\t'))
        {
            i++;
        }
        if (i >= body.Length)
        {
            return "";
        }
        if (body[i] == '"')
        {
            i++;
            var sb = new System.Text.StringBuilder();
            while (i < body.Length)
            {
                char c = body[i];
                if (c == '\\' && i + 1 < body.Length)
                {
                    sb.Append(body[i + 1]);
                    i += 2;
                    continue;
                }
                if (c == '"')
                {
                    break;
                }
                sb.Append(c);
                i++;
            }
            return sb.ToString();
        }
        int start = i;
        while (i < body.Length && (char.IsDigit(body[i]) || body[i] == '-' || body[i] == '.'))
        {
            i++;
        }
        return body.Substring(start, i - start);
    }

    static int JsonInt(string body, string key)
    {
        int value;
        return int.TryParse(JsonRaw(body, key), out value) ? value : 0;
    }

    static string JsonString(string body, string key)
    {
        return JsonRaw(body, key);
    }

    static void StartHealthWatch(Form form)
    {
        if (Origin.Length == 0 || _healthTimer != null)
        {
            return;
        }
        int misses = 0;
        var timer = new System.Windows.Forms.Timer();
        timer.Interval = 3000;
        timer.Tick += delegate
        {
            try
            {
                using (var client = new WebClient())
                {
                    client.Encoding = Encoding.UTF8;   // 同上：不走系统 ANSI
                    string body = client.DownloadString(Origin + "/api/health");
                    misses = body.IndexOf("\"ok\"", StringComparison.Ordinal) >= 0 ? 0 : misses + 1;
                }
            }
            catch
            {
                misses += 1;
            }
            if (misses >= 2)
            {
                L("server gone, closing host");
                timer.Stop();
                Quit(form, false);
                return;
            }
            CheckTrayNotice(form);
        };
        _healthTimer = timer;
        timer.Start();
    }

    // —— 桌宠：形状裁剪 + 拖窗口 ——

    /// <summary>
    /// 把窗口裁成页面算好的轮廓：region|视口宽,视口高|x,y,w,h;...|<气泡x,y,w,h>
    /// 一组矩形用 CombineRgn(RGN_OR) 拼成一个区域交给 SetWindowRgn。
    /// 裁完之后窗口只存在于这些矩形里 —— 外面不挡鼠标，里面实心可点，
    /// 这就是不用 color key 也能「看起来透明」的办法。
    /// </summary>
    static void ApplyPetRegion(Form form, string message)
    {
        string[] sections = message.Split('|');
        if (sections.Length < 3)
        {
            return;
        }
        string[] viewport = sections[1].Split(',');
        if (viewport.Length != 2)
        {
            return;
        }
        float viewW = float.Parse(viewport[0], CultureInfo.InvariantCulture);
        float viewH = float.Parse(viewport[1], CultureInfo.InvariantCulture);
        if (viewW <= 0 || viewH <= 0)
        {
            return;
        }
        float scaleX = form.ClientSize.Width / viewW;
        float scaleY = form.ClientSize.Height / viewH;

        IntPtr region = CreateRectRgn(0, 0, 0, 0);
        int count = 0;
        try
        {
            // 第 3 段是轮廓矩形，可选的第 4 段是气泡（要一起保留，否则会被裁掉）
            for (int section = 2; section < sections.Length; section += 1)
            {
                foreach (string piece in sections[section].Split(';'))
                {
                    if (piece.Length == 0)
                    {
                        continue;
                    }
                    string[] parts = piece.Split(',');
                    if (parts.Length != 4)
                    {
                        continue;
                    }
                    int left = (int)Math.Floor(float.Parse(parts[0], CultureInfo.InvariantCulture) * scaleX);
                    int top = (int)Math.Floor(float.Parse(parts[1], CultureInfo.InvariantCulture) * scaleY);
                    int width = (int)Math.Ceiling(float.Parse(parts[2], CultureInfo.InvariantCulture) * scaleX);
                    int height = (int)Math.Ceiling(float.Parse(parts[3], CultureInfo.InvariantCulture) * scaleY);
                    if (width <= 0 || height <= 0)
                    {
                        continue;
                    }
                    IntPtr pieceRgn = CreateRectRgn(left, top, left + width, top + height);
                    CombineRgn(region, region, pieceRgn, RGN_OR);
                    DeleteObject(pieceRgn);
                    count += 1;
                }
            }
            if (count == 0)
            {
                return;   // 空区域会把窗口整个弄没，宁可不裁
            }
            // SetWindowRgn 成功后 region 归系统管，不能再删
            SetWindowRgn(form.Handle, region, true);
            region = IntPtr.Zero;
            L("pet region applied rects=" + count);
        }
        finally
        {
            if (region != IntPtr.Zero)
            {
                DeleteObject(region);
            }
        }
    }

    /// <summary>
    /// 拖动协议：drag|dx,dy —— 页面用 screenX/screenY 的增量算，宿主只负责挪窗口。
    /// 用屏幕坐标而不是 client 坐标：窗口自己在动，client 坐标会互相抵消。
    /// </summary>
    static void MovePetWindow(Form form, int dx, int dy)
    {
        if (dx == 0 && dy == 0)
        {
            return;
        }
        Rectangle bounds = form.Bounds;
        form.Location = new Point(bounds.Left + dx, bounds.Top + dy);
    }

    [STAThread]
    static int Main(string[] args)
    {
        // 显式声明 DPI 感知，放在最前面：
        // 桌宠走分件渲染时不再经过 WIC（PresentationCore），没人替我们设 DPI 感知，
        // 进程就会变成 DPI-unaware 被系统整体放大 1.5 倍 —— 表现就是"设 240px 还是显得很大"。
        try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } catch { }
        try
        {
            // 重启延时 worker：无窗口、不进消息循环，等旧后端退出后再拉起 Launcher。
            if (Array.IndexOf(args, "--restart-worker") >= 0)
            {
                return RunRestartWorker(args);
            }
            return Run(args);
        }
        catch (Exception ex)
        {
            // winexe 没有控制台，崩在 Main 里就是静默消失。至少留一份可查的痕迹。
            try
            {
                string dir = Path.GetDirectoryName(Application.ExecutablePath);
                File.AppendAllText(
                    Path.Combine(dir, "webview-host-crash.log"),
                    DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + Environment.NewLine + ex + Environment.NewLine + Environment.NewLine,
                    Encoding.UTF8);
            }
            catch { }
            return 1;
        }
    }

    /// <summary>渲一帧存 PNG（「形象」面板的预览图）。返回 0 = 成功。</summary>
    static int RenderPreview(string[] args, string modelDir)
    {
        string outPath = null;
        int width = 420;
        foreach (string arg in args)
        {
            if (arg.StartsWith("--preview-out=", StringComparison.Ordinal))
            {
                outPath = arg.Substring("--preview-out=".Length).Trim('"');
            }
            else if (arg.StartsWith("--preview-width=", StringComparison.Ordinal))
            {
                int.TryParse(arg.Substring("--preview-width=".Length), out width);
            }
        }
        if (outPath == null || width < 80) { return 2; }
        var pet = new Live2DPet();
        if (!pet.Load(modelDir, width, 0, delegate { })) { return 3; }
        pet.Set("ParamBreath", 0.55f);
        pet.Set("ParamEyeLOpen", 1f);
        pet.Set("ParamEyeROpen", 1f);
        pet.Tick();

        try
        {
            using (var bmp = new Bitmap(pet.Width, pet.Height, PixelFormat.Format32bppArgb))
            {
                var data = bmp.LockBits(new Rectangle(0, 0, pet.Width, pet.Height),
                    ImageLockMode.WriteOnly, PixelFormat.Format32bppArgb);
                try
                {
                    var row = new byte[pet.Width * 4];
                    for (int y = 0; y < pet.Height; y++)
                    {
                        Array.Copy(pet.Frame, y * pet.Width * 4, row, 0, pet.Width * 4);
                        // 预览图给人看：预乘还原成直通 alpha
                        for (int x = 0; x < pet.Width; x++)
                        {
                            int o = x * 4;
                            int a = row[o + 3];
                            if (a > 0)
                            {
                                row[o + 0] = (byte)Math.Min(255, row[o + 0] * 255 / a);
                                row[o + 1] = (byte)Math.Min(255, row[o + 1] * 255 / a);
                                row[o + 2] = (byte)Math.Min(255, row[o + 2] * 255 / a);
                            }
                        }
                        Marshal.Copy(row, 0, IntPtr.Add(data.Scan0, y * data.Stride), pet.Width * 4);
                    }
                }
                finally { bmp.UnlockBits(data); }
                Directory.CreateDirectory(Path.GetDirectoryName(outPath));
                bmp.Save(outPath, ImageFormat.Png);
            }
            return 0;
        }
        catch { return 4; }
    }

    /// <summary>
    /// 把 pet.data.json 合成一张 PNG（不建窗口，自检用）。exprId 非空时先套上该表情的差分。
    /// 返回 0 成功 / 2 缺参 / 3 异常 / 4 没有这个表情。
    /// </summary>
    static int RigDump(string jsonPath, string outPath, string exprId)
    {
        if (string.IsNullOrEmpty(jsonPath) || string.IsNullOrEmpty(outPath)) { return 2; }
        try
        {
            RigData rig = PetRig.Load(jsonPath, delegate { });
            RigExpr expr = null;
            if (!string.IsNullOrEmpty(exprId))
            {
                expr = PetRig.FindExpr(rig, exprId);
                if (expr == null) { return 4; }
            }
            // 取景用"所有姿态的并集"：和桌宠窗口一致，坐姿也不会被裁
            Rectangle box = PetRig.UnionBox(rig);
            using (Bitmap bmp = PetRig.Compose(rig, expr, box, delegate { }))
            {
                string full = Path.GetFullPath(outPath);
                Directory.CreateDirectory(Path.GetDirectoryName(full));
                // 存成直通 alpha 的副本：预乘位图直接 Save 在个别编码器上会报 GDI+ generic error
                using (var flat = new Bitmap(bmp.Width, bmp.Height, PixelFormat.Format32bppArgb))
                {
                    using (var g = Graphics.FromImage(flat))
                    {
                        g.CompositingMode = System.Drawing.Drawing2D.CompositingMode.SourceCopy;
                        g.DrawImageUnscaled(bmp, 0, 0);
                    }
                    flat.Save(full, ImageFormat.Png);
                }
                try
                {
                    string dir = Path.GetDirectoryName(Application.ExecutablePath);
                    File.AppendAllText(Path.Combine(dir, "rig-dump.log"),
                        DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") +
                        string.Format("  ok {0}{1}: {2}x{3} -> {4}{5}",
                            string.IsNullOrEmpty(exprId) ? "base" : exprId, "",
                            bmp.Width, bmp.Height, full, Environment.NewLine),
                        Encoding.UTF8);
                }
                catch { }
            }
            return 0;
        }
        catch (Exception ex)
        {
            // winexe 没有控制台，失败不能静默：把原因写到 exe 旁边，方便排查
            try
            {
                string dir = Path.GetDirectoryName(Application.ExecutablePath);
                File.AppendAllText(
                    Path.Combine(dir, "rig-dump.log"),
                    DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + "  " + ex + Environment.NewLine + Environment.NewLine,
                    Encoding.UTF8);
            }
            catch { }
            return 3;
        }
    }

    /// <summary>渲染单帧（可指定表情/姿态/眨眼/口型/转头）存 PNG，用来验证动画状态。0 成功。</summary>
    static int RigFrame(string jsonPath, string outPath, string exprId, string poseId,
                        double blink, double mouth, double tilt, double walk, double face)
    {
        if (string.IsNullOrEmpty(jsonPath) || string.IsNullOrEmpty(outPath)) { return 2; }
        try
        {
            RigData rig = PetRig.Load(jsonPath, delegate { });
            var anim = new RigAnimator(rig, delegate { });
            anim.SetPose(string.Equals(poseId, "sit", StringComparison.OrdinalIgnoreCase), true);
            anim.SetExpression(exprId, true);
            var viz = new RigViz
            {
                Breath = 0.5, Sway = 1.6, HeadTilt = tilt, HeadY = 0,
                HairLag = -tilt * 0.5, Blink = blink, MouthK = mouth, Talking = mouth > 0,
                Walking = walk > 0, WalkPhase = walk, WalkDir = 1,
                Facing = face == 0 ? 1 : face,
            };
            Bitmap frame = anim.ComposeFrame(viz);   // 已经是 box 大小的画布
            string full = Path.GetFullPath(outPath);
            Directory.CreateDirectory(Path.GetDirectoryName(full));
            using (var flat = new Bitmap(frame.Width, frame.Height, PixelFormat.Format32bppArgb))
            {
                using (var g = Graphics.FromImage(flat))
                {
                    g.CompositingMode = System.Drawing.Drawing2D.CompositingMode.SourceCopy;
                    g.DrawImageUnscaled(frame, 0, 0);
                }
                flat.Save(full, ImageFormat.Png);
            }
            try
            {
                File.AppendAllText(Path.Combine(Path.GetDirectoryName(Application.ExecutablePath), "rig-dump.log"),
                    DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") +
                    string.Format("  frame {0}/{1} blink={2:0.00} mouth={3:0.00} tilt={4:0.0} -> {5}{6}",
                        string.IsNullOrEmpty(exprId) ? "中性" : exprId,
                        string.IsNullOrEmpty(poseId) ? "stand" : poseId,
                        blink, mouth, tilt, full, Environment.NewLine),
                    Encoding.UTF8);
            }
            catch { }
            return 0;
        }
        catch (Exception ex)
        {
            try
            {
                File.AppendAllText(Path.Combine(Path.GetDirectoryName(Application.ExecutablePath), "rig-dump.log"),
                    DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss.fff") + "  " + ex + Environment.NewLine + Environment.NewLine,
                    Encoding.UTF8);
            }
            catch { }
            return 3;
        }
    }

    static int Run(string[] args)
    {
        // —— 分件数据自检：把 pet.data.json 合成一张 PNG 就退出（不开窗）——
        //   Veyra.exe --rig-dump=<pet.data.json> --dump-out=<png> [--expr=开心]
        //   Veyra.exe --rig-frame=<pet.data.json> --dump-out=<png> [--expr=] [--pose=sit] [--blink=1] [--mouth=1] [--tilt=6]
        {
            string rigDump = null, rigFrame = null, dumpOut = null, dumpExpr = null, dumpPose = null;
            double dBlink = 0, dMouth = 0, dTilt = 0, dWalk = 0, dFace = 0;
            foreach (string arg in args)
            {
                if (arg.StartsWith("--rig-dump=", StringComparison.Ordinal))
                {
                    rigDump = arg.Substring("--rig-dump=".Length).Trim('"');
                }
                else if (arg.StartsWith("--rig-frame=", StringComparison.Ordinal))
                {
                    rigFrame = arg.Substring("--rig-frame=".Length).Trim('"');
                }
                else if (arg.StartsWith("--dump-out=", StringComparison.Ordinal))
                {
                    dumpOut = arg.Substring("--dump-out=".Length).Trim('"');
                }
                else if (arg.StartsWith("--expr=", StringComparison.Ordinal))
                {
                    dumpExpr = arg.Substring("--expr=".Length).Trim('"').Trim();
                }
                else if (arg.StartsWith("--pose=", StringComparison.Ordinal))
                {
                    dumpPose = arg.Substring("--pose=".Length).Trim('"').Trim();
                }
                else if (arg.StartsWith("--blink=", StringComparison.Ordinal))
                {
                    double.TryParse(arg.Substring("--blink=".Length), System.Globalization.NumberStyles.Float,
                        System.Globalization.CultureInfo.InvariantCulture, out dBlink);
                }
                else if (arg.StartsWith("--mouth=", StringComparison.Ordinal))
                {
                    double.TryParse(arg.Substring("--mouth=".Length), System.Globalization.NumberStyles.Float,
                        System.Globalization.CultureInfo.InvariantCulture, out dMouth);
                }
                else if (arg.StartsWith("--tilt=", StringComparison.Ordinal))
                {
                    double.TryParse(arg.Substring("--tilt=".Length), System.Globalization.NumberStyles.Float,
                        System.Globalization.CultureInfo.InvariantCulture, out dTilt);
                }
                else if (arg.StartsWith("--walk=", StringComparison.Ordinal))
                {
                    double.TryParse(arg.Substring("--walk=".Length), System.Globalization.NumberStyles.Float,
                        System.Globalization.CultureInfo.InvariantCulture, out dWalk);
                }
                else if (arg.StartsWith("--face=", StringComparison.Ordinal))
                {
                    double.TryParse(arg.Substring("--face=".Length), System.Globalization.NumberStyles.Float,
                        System.Globalization.CultureInfo.InvariantCulture, out dFace);
                }
            }
            if (rigDump != null) { return RigDump(rigDump, dumpOut, dumpExpr); }
            if (rigFrame != null) { return RigFrame(rigFrame, dumpOut, dumpExpr, dumpPose, dBlink, dMouth, dTilt, dWalk, dFace); }
        }

        // —— 预览图模式：不建窗口，用同一个渲染器渲一帧存 PNG，给「形象」面板用 ——
        //   Veyra.exe --render-preview=<模型目录> --preview-out=<png> [--preview-width=420]
        foreach (string arg in args)
        {
            if (arg.StartsWith("--render-preview=", StringComparison.Ordinal))
            {
                return RenderPreview(args, arg.Substring("--render-preview=".Length).Trim('"'));
            }
        }

        string url = args.Length > 0 ? args[0] : "about:blank";
        string title = args.Length > 1 ? args[1] : "Veyra";
        string iconPath = null;
        string startupFlag = null;
        string figurePath = null;   // --figure=；不给就按 exe 位置推 workspace\assets\figure.png
        // 呼吸手感可在命令行覆盖，调参数不用重新编译：
        //   --breath-ms=2800 --breath-widen=0.012 --breath-shorten=0.015 --breath-drop=1
        PetWindow.Breath breath = PetWindow.Breath.Default();
        // 气泡两个倍率，对应 Coopanion 的 --bubble-font / --bubble-size。
        // 1 = 基准（字号 14.5 CSS px / 卡片最宽 300 CSS px）；调字号不用重新编译 exe：
        //   --bubble-font=1.15 --bubble-width=1.0
        float bubbleFont = 1f;
        float bubbleWidth = 1f;
        // 桌宠画多宽（逻辑像素 DIP）；「习惯」里的滑块用 --pet-width= 传进来，没传就用 200
        int petWidth = 200;
        // 允许待机时自主走动（--pet-roam=0 关闭，默认开启）
        bool petRoam = true;
        // 用哪套形象：assets\live2d\ 下的目录名；"__static__" = 老的静态图
        string petModel = "";
        // 数据驱动的分件形象：--rig=<pet.data.json>。给了就用 PetRig 合成静态图（表情/姿态后续接）
        string rigJson = null;
        for (int i = 2; i < args.Length; i++)
        {
            if (args[i] == "--tray")
            {
                TrayMode = true;
            }
            else if (args[i] == "--pet")
            {
                PetMode = true;
            }
            else if (args[i].StartsWith("--figure=", StringComparison.Ordinal))
            {
                figurePath = args[i].Substring("--figure=".Length).Trim('"');
            }
            else if (args[i].StartsWith("--breath-ms=", StringComparison.Ordinal))
            {
                double.TryParse(
                    args[i].Substring("--breath-ms=".Length),
                    NumberStyles.Float, CultureInfo.InvariantCulture, out breath.PeriodMs);
            }
            else if (args[i].StartsWith("--breath-widen=", StringComparison.Ordinal))
            {
                float.TryParse(
                    args[i].Substring("--breath-widen=".Length),
                    NumberStyles.Float, CultureInfo.InvariantCulture, out breath.Widen);
            }
            else if (args[i].StartsWith("--breath-shorten=", StringComparison.Ordinal))
            {
                float.TryParse(
                    args[i].Substring("--breath-shorten=".Length),
                    NumberStyles.Float, CultureInfo.InvariantCulture, out breath.Shorten);
            }
            else if (args[i].StartsWith("--breath-drop=", StringComparison.Ordinal))
            {
                int drop;
                if (int.TryParse(args[i].Substring("--breath-drop=".Length), out drop))
                {
                    breath.Drop = drop;
                }
            }
            else if (args[i].StartsWith("--bubble-font=", StringComparison.Ordinal))
            {
                float.TryParse(
                    args[i].Substring("--bubble-font=".Length),
                    NumberStyles.Float, CultureInfo.InvariantCulture, out bubbleFont);
            }
            else if (args[i].StartsWith("--bubble-width=", StringComparison.Ordinal))
            {
                float.TryParse(
                    args[i].Substring("--bubble-width=".Length),
                    NumberStyles.Float, CultureInfo.InvariantCulture, out bubbleWidth);
            }
            else if (args[i].StartsWith("--pet-width=", StringComparison.Ordinal))
            {
                // 桌宠多大（逻辑像素 DIP 宽），「习惯」里的滑块传进来；范围由 Python 侧夹住
                int parsedWidth;
                if (int.TryParse(args[i].Substring("--pet-width=".Length), out parsedWidth)
                    && parsedWidth >= 100 && parsedWidth <= 1200)
                {
                    petWidth = parsedWidth;
                }
            }
            else if (args[i].StartsWith("--pet-roam=", StringComparison.Ordinal))
            {
                string rv = args[i].Substring("--pet-roam=".Length).Trim().ToLowerInvariant();
                petRoam = !(rv == "0" || rv == "false" || rv == "off" || rv == "no");
            }
            else if (args[i].StartsWith("--pet-model=", StringComparison.Ordinal))
            {
                // 形象目录名（Python 侧已经校验过是安全字符）
                petModel = args[i].Substring("--pet-model=".Length).Trim();
            }
            else if (args[i].StartsWith("--rig=", StringComparison.Ordinal))
            {
                // 数据驱动的分件形象（pet.data.json 路径）；给了就不用兜底立绘
                rigJson = args[i].Substring("--rig=".Length).Trim('"').Trim();
            }
            else if (args[i].StartsWith("--launcher=", StringComparison.Ordinal))
            {
                Launcher = args[i].Substring("--launcher=".Length).Trim('"');
            }
            else if (args[i].StartsWith("--startup=", StringComparison.Ordinal))
            {
                startupFlag = args[i].Substring("--startup=".Length).Trim().ToLowerInvariant();
            }
            else if (args[i].StartsWith("--state=", StringComparison.Ordinal))
            {
                StatePath = args[i].Substring("--state=".Length).Trim('"');
            }
            else if (!args[i].StartsWith("--", StringComparison.Ordinal) && iconPath == null)
            {
                iconPath = args[i];
            }
        }

        try
        {
            var parsed = new Uri(url);
            Origin = parsed.GetLeftPart(UriPartial.Authority);
            foreach (string part in parsed.Query.TrimStart('?').Split('&'))
            {
                if (part.StartsWith("t=", StringComparison.Ordinal))
                {
                    Token = Uri.UnescapeDataString(part.Substring(2));
                }
            }
        }
        catch (Exception ex)
        {
            L("url parse failed: " + ex.Message);
        }

        string exeDir = Path.GetDirectoryName(Application.ExecutablePath);
        // 桌宠窗和主窗是两个进程：必须各写各的日志。同一个文件用 FileMode.Create 打开时，
        // 先起的那个进程会一直占着（FileShare.Read），后起的直接抛共享冲突 —— 2026-10-25
        // 实测桌宠进程就是这样「静默消失」的：日志里没有 start、userdata-pet 也没建。
        string logName = PetMode ? "webview-host-pet.log" : "webview-host.log";
        Log = new StreamWriter(
            new FileStream(
                Path.Combine(exeDir, logName),
                FileMode.Create,
                FileAccess.Write,
                FileShare.ReadWrite),
            Encoding.UTF8);
        L("start url=" + url + (TrayMode ? " tray" : "") + (PetMode ? " pet" : ""));

        // 桌宠走原生分层窗（逐像素 alpha），不再用 WebView2。
        // 原因见 petwindow.cs 顶部：WinForms 版 WebView2 的子窗口不参与分层窗合成，
        // 「鱼看得见但点不着」；这台机器又没有 .NET Framework 的 WPF 版 WebView2。
        if (PetMode)
        {
            // petWidth 在参数解析时就定好了（--pet-width=，默认 420）
            // 窗口宽度传 0 = 由 PetWindow 按「气泡最宽 × 真实 DPI」自己算。
            // 原来写死 420，是 96dpi 的想当然值：150% 下气泡要 450 设备像素才够宽。
            int petWindowWidth = 0;
            string healthUrl = Origin.Length > 0 ? Origin + "/api/health" : "";
            // 气泡状态要带令牌（/api/pet/state 不是公开路径）
            string stateUrl = Origin.Length > 0 && Token.Length > 0
                ? Origin + "/api/pet/state?t=" + Uri.EscapeDataString(Token)
                : "";
            // 右键菜单的动作同样要带令牌（/api/pet/action 不是公开路径）
            string actionUrl = Origin.Length > 0 && Token.Length > 0
                ? Origin + "/api/pet/action?t=" + Uri.EscapeDataString(Token)
                : "";
            // 触摸互动（戳/摸头/甩出）也从这里发，服务端负责合并措辞
            string eventUrl = Origin.Length > 0 && Token.Length > 0
                ? Origin + "/api/pet/event?t=" + Uri.EscapeDataString(Token)
                : "";
            // pet_ask 的选项答案：主人点了哪个选项从这里回传（Phase 3 命令通道的另一半）
            string answerUrl = Origin.Length > 0 && Token.Length > 0
                ? Origin + "/api/pet/answer?t=" + Uri.EscapeDataString(Token)
                : "";
            // 头顶输入条（Phase 4.6）：Enter 直接往 /api/send 投一句话，和网页那条路一样
            string sendUrl = Origin.Length > 0 && Token.Length > 0
                ? Origin + "/api/send?t=" + Uri.EscapeDataString(Token)
                : "";
            string resolvedFigure = figurePath;
            if (resolvedFigure == null || resolvedFigure.Length == 0)
            {
                // runtime\webview\ → ..\..\assets\figure.png
                resolvedFigure = Path.GetFullPath(
                    Path.Combine(exeDir, "..", "..", "assets", "figure.png"));
            }
            int code = PetWindow.Run(
                resolvedFigure, healthUrl, stateUrl, actionUrl, eventUrl, answerUrl, sendUrl,
                petWidth, petWindowWidth,
                title, breath, bubbleFont, bubbleWidth, petModel, rigJson, petRoam, L);
            L("pet exit code=" + code);
            Log.Close();
            return code;
        }

        // --startup=on|off：只改开机启动就退出，方便脚本/安装器调用，也方便自检
        if (startupFlag != null)
        {
            SetStartup(startupFlag == "on");
            L("startup flag handled: " + startupFlag);
            Log.Close();
            return 0;
        }

        // 高 DPI：不设的话窗体按 96dpi 拉伸，WebView 里的文字会糊
        try { SetProcessDpiAwarenessContext(new IntPtr(-4)); } catch (Exception ex) { L("dpi: " + ex.Message); }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);

        Form form = new Form();
        form.Text = title;
        if (PetMode)
        {
            // 桌宠窗 = 一个小卡片，不是透明舞台。
            // 试过 TransparencyKey(color key) + WS_EX_TRANSPARENT：视觉上能抠出鱼，
            // 但 color-key 窗口的命中测试看的是窗体自己的像素，WebView2 的内容是
            // 另外合成的，结果就是「鱼看得见、点不着」，拖拽根本发不进页面。
            // 所以这里不要 color key、不要穿透：窗口就是鱼的边框，点哪儿都是它。
            form.FormBorderStyle = FormBorderStyle.None;
            form.TopMost = true;
            form.ShowInTaskbar = false;
            form.BackColor = Bg;
            Rectangle work = Screen.PrimaryScreen.WorkingArea;
            const int fallbackPetWidth = 260;
            const int petHeight = 460;
            form.Bounds = new Rectangle(
                work.Left + (work.Width - fallbackPetWidth) / 2,
                work.Bottom - petHeight - 12,
                fallbackPetWidth,
                petHeight);
        }
        else
        {
            form.MinimumSize = new Size(760, 540);
            form.BackColor = Bg;
            ApplyGeometry(form);
        }
        if (iconPath != null && File.Exists(iconPath))
        {
            try { form.Icon = new Icon(iconPath); L("icon loaded"); }
            catch (Exception ex) { L("icon failed: " + ex.Message); }
        }

        WebView2 web = new WebView2();
        web.Dock = DockStyle.Fill;
        web.DefaultBackgroundColor = PetMode ? Color.Transparent : Bg;   // 别在加载前闪白
        form.Controls.Add(web);
        // 每次被叫到前台都检查一下画面在不在（详见 NudgeWebView 上的注释）
        form.Activated += delegate { NudgeWebView(web); };

        // —— 视口兜底（2026-11-10 P0）——
        // 症状：页面按比窗口更大的宽度排版，右侧（面板右边缘、主人自己的气泡）被切掉。
        // 普通拖拽缩放靠 Dock=Fill 就够（实测窗口 1740→1500→1160 物理像素时
        // WebView2 视口都跟得上），但有两类情况 Dock 兜不住：
        //   ① DPI 变了（窗口被拖到缩放比例不同的显示器）：WinForms 重排的是 HWND，
        //      WebView2 的合成面/视口可能停在旧的缩放上；
        //   ② NudgeWebView 把 Dock 临时改成 None 之后，万一 60ms 的恢复没跑到，
        //      控件就再也不跟着窗口变尺寸了 —— 这正是「页面宽度卡在旧值」的样子。
        // 所以补一道无副作用兜底：尺寸/DPI 一变就把 Bounds 显式对齐到客户区，
        // 顺手把 Dock 恢复成 Fill；已经对齐时直接返回，不制造多余重绘。
        Action syncWebBounds = delegate
        {
            try
            {
                if (web.IsDisposed)
                {
                    return;
                }
                if (web.Dock != DockStyle.Fill)
                {
                    // Dock 被留在 None 了：先恢复停靠，否则永远不会再跟窗口走
                    web.Dock = DockStyle.Fill;
                }
                Rectangle client = form.ClientRectangle;
                if (client.Width < 1 || client.Height < 1)
                {
                    return;
                }
                if (web.Bounds != client)
                {
                    web.Bounds = client;
                    if ((DateTime.Now - _lastBoundsLog).TotalSeconds > 1)
                    {
                        _lastBoundsLog = DateTime.Now;   // 限流：别在拖拽时刷屏
                        L("webview bounds -> " + client.Width + "x" + client.Height);
                    }
                }
            }
            catch (Exception ex)
            {
                L("webview bounds sync failed: " + ex.Message);
            }
        };
        form.SizeChanged += delegate { syncWebBounds(); };
        form.DpiChanged += delegate
        {
            try { L("dpi changed -> " + form.DeviceDpi); } catch { }
            syncWebBounds();
        };

        if (TrayMode)
        {
            // 关窗只隐藏：托盘还在，右键能再打开
            form.FormClosing += delegate(object s, FormClosingEventArgs e)
            {
                SaveGeometry(form);
                if (Quitting)
                {
                    return;
                }
                e.Cancel = true;
                form.Hide();
                L("hidden to tray");
            };
            SetupTray(form, web);
            StartHealthWatch(form);
        }
        else if (!PetMode)
        {
            form.FormClosing += delegate { SaveGeometry(form); };
        }

        // 拖完/拉完就记下来，免得非正常退出丢掉尺寸（桌宠窗铺满屏幕，不能记进主窗的状态）
        if (!PetMode)
        {
            form.ResizeEnd += delegate { SaveGeometry(form); };
        }

        form.Load += async delegate
        {
            if (!PetMode)
            {
                EnableModernFrame(form);
            }
            else
            {
                // 桌宠窗：只加 TOOLWINDOW（不进 Alt-Tab）。
                // 不加 WS_EX_LAYERED：带子 HWND（WebView2）的窗口一旦改成分层窗，
                // 子窗口的内容不会再被合成，表现为整块透明/全黑。透明度由
                // DefaultBackgroundColor=Transparent 负责，穿透由 WS_EX_TRANSPARENT 负责。
                long style = GetExStyle(form.Handle).ToInt64();
                SetExStyle(form.Handle, style | WS_EX_TOOLWINDOW);
                L("pet window styled");
            }
            try
            {
                string dataDir = Path.Combine(exeDir, PetMode ? "userdata-pet" : "userdata");
                Directory.CreateDirectory(dataDir);
                // 语音播报不能被「必须先点一下页面」的自动播放策略挡住：
                // 她自己主动开口（提醒、打招呼）的时候，没人才刚点过窗口
                var envOptions = new CoreWebView2EnvironmentOptions(
                    "--autoplay-policy=no-user-gesture-required");
                CoreWebView2Environment env =
                    await CoreWebView2Environment.CreateAsync(null, dataDir, envOptions);
                L("environment ok, runtime=" + env.BrowserVersionString);

                await web.EnsureCoreWebView2Async(env);
                L("core ok");

                web.CoreWebView2.PermissionRequested += delegate (object s, CoreWebView2PermissionRequestedEventArgs e)
                {
                    L("permission requested: " + e.PermissionKind + " -> allow");
                    e.State = CoreWebView2PermissionState.Allow;
                };
                web.CoreWebView2.NavigationCompleted += delegate (object s, CoreWebView2NavigationCompletedEventArgs e)
                {
                    L("navigation completed ok=" + e.IsSuccess + " status=" + e.WebErrorStatus);
                };
                web.CoreWebView2.ProcessFailed += delegate (object s, CoreWebView2ProcessFailedEventArgs e)
                {
                    L("PROCESS FAILED: " + e.ProcessFailedKind + " reason=" + e.Reason);
                    // 渲染进程没了就是白板：自己重载一次，比让用户关窗重开强
                    try
                    {
                        web.Reload();
                    }
                    catch (Exception reloadEx)
                    {
                        L("reload after process failed: " + reloadEx.Message);
                    }
                };
                // 标题跟着页面走：不绑的话标题栏永远停在启动时传进来的那个字符串
                web.CoreWebView2.DocumentTitleChanged += delegate
                {
                    string t = web.CoreWebView2.DocumentTitle;
                    if (!string.IsNullOrWhiteSpace(t))
                    {
                        form.Text = t;
                        if (Tray != null)
                        {
                            Tray.Text = titleForTray(t);
                        }
                        L("title -> " + t);
                    }
                };
                web.CoreWebView2.Settings.AreDevToolsEnabled = true;
                web.CoreWebView2.Settings.IsStatusBarEnabled = false;

                if (PetMode)
                {
                    // 页面把拖动增量推上来，宿主挪窗口
                    web.CoreWebView2.WebMessageReceived += delegate (object s, CoreWebView2WebMessageReceivedEventArgs e)
                    {
                        try
                        {
                            string message = e.TryGetWebMessageAsString();
                            if (message == null)
                            {
                                return;
                            }
                            if (message.StartsWith("region|", StringComparison.Ordinal))
                            {
                                ApplyPetRegion(form, message);
                            }
                            else if (message.StartsWith("drag|", StringComparison.Ordinal))
                            {
                                string[] parts = message.Substring("drag|".Length).Split(',');
                                if (parts.Length == 2)
                                {
                                    MovePetWindow(
                                        form,
                                        int.Parse(parts[0], CultureInfo.InvariantCulture),
                                        int.Parse(parts[1], CultureInfo.InvariantCulture));
                                }
                            }
                        }
                        catch (Exception ex)
                        {
                            L("pet message failed: " + ex.Message);
                        }
                    };
                    web.CoreWebView2.NavigationCompleted += delegate
                    {
                        L("pet page loaded");
                    };
                }
                else
                {
                    // 页面切浅色/深色时把标题栏一起切；消息格式：theme|dark|#rrggbb
                    web.CoreWebView2.WebMessageReceived += delegate (object s, CoreWebView2WebMessageReceivedEventArgs e)
                    {
                        try
                        {
                            string message = e.TryGetWebMessageAsString();
                            if (message == null || !message.StartsWith("theme|", StringComparison.Ordinal))
                            {
                                return;
                            }
                            string[] parts = message.Split('|');
                            bool dark = parts.Length > 1 && parts[1] == "dark";
                            Color bg = CaptionColor;
                            if (parts.Length > 2)
                            {
                                try { bg = ColorTranslator.FromHtml(parts[2]); }
                                catch (Exception) { }
                            }
                            ApplyCaptionTheme(form, dark, bg);
                        }
                        catch (Exception ex)
                        {
                            L("theme message failed: " + ex.Message);
                        }
                    };
                }

                web.Source = new Uri(url);
                L("navigating");
            }
            catch (Exception ex)
            {
                // 初始化失败时绝不能留一个「空窗口」：那样用户看到一块黑，而服务端
                // 收不到任何 ping，会一直空转下去（T2 踩过：关窗太早 -> E_ABORT）。
                L("INIT FAILED: " + ex);
                MessageBox.Show(ex.Message, "Veyra · 窗口打不开");
                form.Close();
            }
        };

        form.FormClosed += delegate { L("form closed"); };

        if (PetMode)
        {
            // 桌宠窗不挂托盘：服务端没了就跟着退，别留一个孤儿窗口
            StartHealthWatch(form);
        }

        Application.Run(form);
        ShutdownTray();
        L("exit");
        Log.Close();
        return 0;
    }
}

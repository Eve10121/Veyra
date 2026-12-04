// 桌面启动器：双击后起一个 pythonw 跑 desktop.pyw，然后立刻退出。
// 编译（在 D:\Veyra 下）：
//   C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe /target:winexe
//       /win32icon:assets\app.ico /out:Veyra.exe launcher.cs
//
// 2026-11-03 从 MineAgent.exe 改名 Veyra.exe（快捷方式也要跟着改）。
//
// /target:winexe 是「不出现控制台」的关键。单实例判断交给 chat_web.py
// （端口上已经有自己 → 只把窗口叫出来然后退出），这里只管启动。
using System;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;

static class Launcher
{
    [DllImport("user32.dll", CharSet = CharSet.Unicode)]
    private static extern int MessageBoxW(IntPtr hWnd, string text, string caption, uint type);

    private static void Fail(string message)
    {
        MessageBoxW(IntPtr.Zero, message, "Veyra · 启动失败", 0x10);   // MB_ICONERROR
    }

    [STAThread]
    private static int Main()
    {
        string root;
        try
        {
            root = Path.GetDirectoryName(Process.GetCurrentProcess().MainModule.FileName);
        }
        catch (Exception)
        {
            Fail("定位不到程序所在目录。");
            return 1;
        }
        if (string.IsNullOrEmpty(root)) root = AppDomain.CurrentDomain.BaseDirectory;

        string pythonw = Path.Combine(root, ".python", "pythonw.exe");
        string entry = Path.Combine(root, "desktop.pyw");

        // 文件夹整体拷走也能跑：所有路径都相对 exe，而不是写死 D:\Veyra
        if (!File.Exists(pythonw))
        {
            Fail("找不到便携 Python：\n" + pythonw + "\n\n请保持 .python\\ 和 Veyra.exe 在同一层。");
            return 1;
        }
        if (!File.Exists(entry))
        {
            Fail("找不到桌面入口：\n" + entry);
            return 1;
        }

        try
        {
            var psi = new ProcessStartInfo();
            psi.FileName = pythonw;
            psi.Arguments = "\"" + entry + "\"";
            psi.WorkingDirectory = root;
            psi.UseShellExecute = false;
            psi.CreateNoWindow = true;
            Process.Start(psi);
        }
        catch (Exception exc)
        {
            Fail("启动 pythonw 失败：\n" + exc.Message);
            return 1;
        }
        return 0;   // 不等待：双击后不留进程
    }
}

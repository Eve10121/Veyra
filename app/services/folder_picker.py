r"""原生文件夹选择框。

浏览器拿得到目录句柄却拿不到绝对路径（`showDirectoryPicker` 只给
`FileSystemDirectoryHandle`，`<input type="file">` 只给文件名），而在线安装需要
一个能写进配置的真实路径，所以只能由宿主进程弹原生对话框。

两个坑都踩过：
1. 宿主是 pythonw，spawn powershell 默认会新建控制台窗口 → 点一下先闪个 cmd。
   用 `CREATE_NO_WINDOW` 解决（同 tests/test_no_console_window.py 里 adb 那次）。
2. 对话框没有 owner 时会弹到主窗口后面，用户以为「没反应」。这里造一个屏幕外的
   隐藏 owner 窗体并设成 TopMost，让对话框必然浮到最前面。
3. 「用户取消」和「压根没弹出来」在调用方看来都是空字符串，没法提示。所以脚本
   会打一个哨兵（`OK=` / `CANCEL`），两者可以区分。
"""

from __future__ import annotations

import os
import subprocess
import threading

# CREATE_NO_WINDOW：宿主没有控制台，不指定的话子进程会凭空多出一个黑框窗口。
_NO_WINDOW = 0x08000000
_picker_lock = threading.Lock()
_active_proc: subprocess.Popen | None = None

_SCRIPT = (
    "[Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false); "
    "try {{ "
    "Add-Type -Namespace VeyraDpi -Name Native -MemberDefinition "
    "'[DllImport(\"user32.dll\")] public static extern bool SetProcessDpiAwarenessContext(IntPtr v); "
    "[DllImport(\"user32.dll\")] public static extern bool SetProcessDPIAware();'; "
    "if (-not [VeyraDpi.Native]::SetProcessDpiAwarenessContext([IntPtr](-4))) {{ "
    "[void][VeyraDpi.Native]::SetProcessDPIAware() }} "
    "}} catch {{ }}; "
    "Add-Type -AssemblyName System.Windows.Forms; "
    "Add-Type -AssemblyName System.Drawing; "
    "[System.Windows.Forms.Application]::EnableVisualStyles(); "
    "$o = New-Object System.Windows.Forms.Form; "
    "$o.FormBorderStyle = 'None'; "
    "$o.ShowInTaskbar = $false; "
    "$o.StartPosition = 'CenterScreen'; "
    "$o.Opacity = 0; "
    "$o.Size = New-Object System.Drawing.Size(1, 1); "
    "$o.TopMost = $true; "
    "$o.Show(); "
    "$o.Activate(); "
    "$d = New-Object System.Windows.Forms.OpenFileDialog; "
    "$d.Title = '{title}'; "
    "$d.ValidateNames = $false; "
    "$d.CheckFileExists = $false; "
    "$d.CheckPathExists = $true; "
    "$d.FileName = '选择此文件夹'; "
    "{init_dir}"
    "$r = $d.ShowDialog($o); "
    "$o.Close(); "
    "if ($r -eq [System.Windows.Forms.DialogResult]::OK) {{ "
    "$p = $d.FileName; "
    "if (-not (Test-Path -LiteralPath $p -PathType Container)) {{ $p = [System.IO.Path]::GetDirectoryName($p) }}; "
    "Write-Output ('OK=' + $p) }} "
    "else {{ Write-Output 'CANCEL' }}"
)


def _run(title: str, initial_dir: str = "") -> tuple[str, str]:
    """弹框并返回 (status, path)。status 取 ok / cancelled / failed / unsupported。"""
    global _active_proc
    if os.name != "nt":
        return "unsupported", ""
    # PowerShell 单引号字符串里只需把单引号翻倍，别让标题打断脚本。
    safe_title = str(title or "").replace("'", "''")
    init_snippet = ""
    raw_init = str(initial_dir or "").strip()
    if raw_init and os.path.isdir(raw_init):
        safe_init = raw_init.replace("'", "''")
        init_snippet = f"$d.InitialDirectory = '{safe_init}'; "

    with _picker_lock:
        if _active_proc is not None and _active_proc.poll() is None:
            try:
                _active_proc.kill()
            except OSError:
                pass
            _active_proc = None

    try:
        proc = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-STA",
                "-Command",
                _SCRIPT.format(title=safe_title, init_dir=init_snippet),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            check=False,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", _NO_WINDOW),
        )
    except Exception:  # noqa: BLE001
        return "failed", ""
    out = str(proc.stdout or "").strip()
    if out.startswith("OK="):
        path = out[len("OK=") :].strip()
        return ("ok", path) if path else ("cancelled", "")
    if out == "CANCEL":
        return "cancelled", ""
    return "failed", ""


def pick_folder(title: str = "选择文件夹", initial_dir: str = "") -> str:
    """弹出原生文件夹选择框，返回所选目录的绝对路径；取消或失败返回空串。"""
    return _run(title, initial_dir=initial_dir)[1]


def pick_folder_status(title: str = "选择文件夹", initial_dir: str = "") -> tuple[str, str]:
    """同 `pick_folder`，但把「取消」和「弹不出来」区分开，便于前端提示。"""
    return _run(title, initial_dir=initial_dir)


def supports_native_picker() -> bool:
    """当前宿主能不能弹原生选目录框。"""
    return os.name == "nt"

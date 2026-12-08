"""选目录框的两个回归点。

2026-12-08 用户反馈：
1. 点「添加游戏 → 选择…」会先闪一个 cmd —— 宿主是 pythonw，spawn powershell
   默认新建控制台窗口（和 `test_no_console_window.py` 里 adb 那次同一个坑）；
2. 对话框没有 owner 会弹到主窗口后面，看起来像「没反应」——所以脚本要先建一个
   屏幕外的 TopMost 隐藏窗体当 owner。

另外「用户取消」和「压根没弹出来」必须能区分，否则前端只能干瞪眼。
"""

from __future__ import annotations

import subprocess
import sys
import unittest

from services import folder_picker

WANT = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class _FakeCompleted:
    returncode = 0

    def __init__(self, stdout: str = "") -> None:
        self.stdout = stdout
        self.stderr = ""


class FolderPickerTest(unittest.TestCase):
    def _capture(self, stdout: str) -> dict:
        captured: dict = {}
        real = subprocess.run

        def fake_run(args, **kwargs):
            captured["args"] = list(args)
            captured.update(kwargs)
            return _FakeCompleted(stdout)

        subprocess.run = fake_run
        try:
            captured["result"] = folder_picker.pick_folder_status("选择游戏安装目录")
        finally:
            subprocess.run = real
        return captured

    def test_spawns_powershell_without_console_window(self) -> None:
        cap = self._capture("OK=D:\\Games\\Veyra\n")
        self.assertEqual(cap.get("creationflags"), WANT)
        self.assertIn("-STA", cap["args"])

    def test_script_gives_dialog_a_topmost_owner(self) -> None:
        cap = self._capture("OK=D:\\Games\\Veyra\n")
        script = cap["args"][-1]
        self.assertIn("$o.TopMost = $true", script)
        self.assertIn("$o.StartPosition = 'CenterScreen'", script)
        self.assertIn("$o.Opacity = 0", script)
        self.assertNotIn("-32000", script)
        self.assertIn("OpenFileDialog", script)
        self.assertIn("ShowDialog($o)", script)
        self.assertEqual(cap.get("encoding"), "utf-8")

    def test_picked_path_is_returned(self) -> None:
        cap = self._capture("OK=D:\\Games\\Veyra\n")
        self.assertEqual(cap["result"], ("ok", "D:\\Games\\Veyra"))

    def test_cancel_is_distinguishable_from_failure(self) -> None:
        self.assertEqual(self._capture("CANCEL\n")["result"], ("cancelled", ""))
        self.assertEqual(self._capture("\n")["result"], ("failed", ""))

    def test_pick_folder_returns_empty_on_cancel(self) -> None:
        real = subprocess.run
        subprocess.run = lambda *a, **k: _FakeCompleted("CANCEL\n")
        try:
            self.assertEqual(folder_picker.pick_folder("x"), "")
        finally:
            subprocess.run = real

    @unittest.skipIf(sys.platform == "win32", "Windows 才走原生框")
    def test_non_windows_reports_unsupported(self) -> None:
        self.assertEqual(folder_picker.pick_folder_status("x"), ("unsupported", ""))

    def test_supports_native_picker_matches_platform(self) -> None:
        self.assertEqual(folder_picker.supports_native_picker(), sys.platform.startswith("win"))


if __name__ == "__main__":
    unittest.main()

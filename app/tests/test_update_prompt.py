r"""桌面端更新提醒：跳过版本能存进 ui_prefs，前端据此不再弹同一版。"""

from __future__ import annotations

from pathlib import Path
import tempfile
from unittest import mock

from services import app_update, ui_prefs


def test_update_skip_version_is_accepted():
    values, errors = ui_prefs.clean({"update_skip_version": " 0.1.16 "})
    assert not errors
    assert values["update_skip_version"] == "0.1.16"

    values, errors = ui_prefs.clean({"update_skip_version": ""})
    assert not errors
    assert values["update_skip_version"] == ""


def test_installer_and_portable_update_scripts_avoid_cwd_lock_and_nesting():
    ws = Path(r"C:\Users\Test User\AppData\Local\Veyra")
    pkg = Path(r"C:\Temp\Veyra-0.2.4-win64-setup.exe")
    log = ws / "data" / "logs" / "update.log"

    inst_script = app_update._build_apply_script("installer", pkg, ws, log, 1234)
    assert "Set-Location -LiteralPath ([System.IO.Path]::GetTempPath())" in inst_script
    assert """$dirArg = '/DIR="' + 'C:\\Users\\Test User\\AppData\\Local\\Veyra' + '"'""" in inst_script
    assert "FlushLog" in inst_script

    port_script = app_update._build_apply_script(
        "portable", Path(r"C:\Temp\Veyra-0.2.4-win64-portable.zip"), ws, log, 1234
    )
    assert "Set-Location -LiteralPath ([System.IO.Path]::GetTempPath())" in port_script
    assert "function MergeDir(" in port_script
    assert "robocopy" in port_script


def test_apply_update_spawns_powershell_from_temp_dir():
    import os

    with tempfile.TemporaryDirectory() as td:
        pkg = Path(td) / "Veyra-0.2.4-win64-setup.exe"
        pkg.write_bytes(b"MZ" + b"\x00" * (120 * 1024))
        fake_state = {
            "state": "ready",
            "mode": "installer",
            "file_path": str(pkg),
            "version": "0.2.4",
        }
        with (
            mock.patch.object(app_update, "update_state", return_value=fake_state),
            mock.patch.object(app_update, "_set_state"),
            mock.patch("services.backup.create"),
            mock.patch.object(app_update.subprocess, "Popen") as mock_popen,
        ):
            ok, err = app_update.apply_update()
            if os.name != "nt":
                assert ok is False and "不支持" in err
                assert mock_popen.call_count == 0
                return
            assert ok is True and err == ""
            assert mock_popen.call_count == 1
            assert mock_popen.call_args.kwargs["cwd"] == tempfile.gettempdir()

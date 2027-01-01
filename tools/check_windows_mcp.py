"""用 Windows-MCP 自己的隔离解释器验证授权窗口依赖，不接管桌面。"""

import os
import sys
from pathlib import Path


def main():
    for name in ("TCL_LIBRARY", "TK_LIBRARY"):
        os.environ.pop(name, None)
    import tkinter as tk

    import windows_mcp  # noqa: F401

    root = tk.Tk()
    try:
        root.withdraw()
        tk.Button(root, text="Allow")
        for key in ("tcl_library", "tk_library"):
            library = Path(str(root.getvar(key))).resolve()
            if not library.is_relative_to(Path(sys.prefix).resolve()):
                raise RuntimeError(f"External {key}: {library}")
        print(f"Windows-MCP consent UI ready (Tk {tk.TkVersion})")
    finally:
        root.destroy()


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        print(f"Windows-MCP runtime check failed: {exc}")
        sys.exit(1)

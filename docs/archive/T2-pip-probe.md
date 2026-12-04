# T2 前置探测：pip 能不能装（2026-10-22）

**结论：这台机器能装 pip，也能从 PyPI 下载并安装包。** 但 T2 尚未开始（§10：本轮只做 T1），
这里只记录证据和做法，供真正进入 T2 时直接用。

## 实测结果

| 项 | 结果 |
|---|---|
| `.python\python.exe -m pip --version` | `No module named pip`（运行时本来就没带） |
| `.python\python.exe -m ensurepip` | 模块不存在 |
| Python | 3.12.10 / AMD64（`python312._pth` 固定了 `sys.path`） |
| `https://pypi.org/simple/pip/` | HTTP 200（用 Python 自己的 TLS；PowerShell 5.1 默认 TLS 会报「接收时发生错误」，与网络无关） |
| `get-pip.py` 引导 | 成功，装上 pip 26.2.2 |
| `pip install colorama==0.4.6` | 成功，import 通过 |

引导和安装全部落在 `.testtmp\`（`--target`），**没有改动 `.python\` 运行时**。

## 复现步骤

```powershell
# 1) 下载 get-pip.py（约 2.2MB）
#    https://bootstrap.pypa.io/get-pip.py
# 2) 装到可写目录，不碰运行时
& 'D:\Veyra\.python\python.exe' .testtmp\get-pip.py --target .testtmp\piptest
# 3) 注意：有 ._pth 时 PYTHONPATH 不生效，必须显式插路径
& 'D:\Veyra\.python\python.exe' -c "import sys;sys.path.insert(0,'.testtmp/piptest');from pip._internal.cli.main import main;sys.exit(main(['--version']))"
```

## 对 T2 的三点含义

1. `.python\Lib\site-packages` 本来就在 `python312._pth` 的 `sys.path` 里，所以 pip **不**加
   `--target` 装到那里就能被直接 import——这是最省事的路线。
2. 离线机器上仍然要**先把 get-pip.py 和 wheel 缓存带过来**：在有网机器上 `pip download` 出
   `*.whl`，拷过来 `pip install --no-index --find-links=<目录>`。
3. **沙箱限制**：DSH 的受限会话里，`tempfile.mkdtemp()` 建出来的目录写不进任何文件
   （`PermissionError`），而 pip 建临时目录就会失败。普通终端或双击运行不受影响；
   在这个 agent 会话里跑 pip 要用不受限命令。

## 仍然没验证的（留给 T2）

- pywebview + pythonnet 在 Python 3.12 上的实际兼容性；
- PyInstaller 打包体积、WebView2 运行时检测；
- 托盘 / 开机自启 / 安装包（这些依赖宿主，T1 阶段不碰）。

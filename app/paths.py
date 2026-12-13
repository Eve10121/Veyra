r"""工作区里的固定路径，只在这里定义一次。

三个入口（`chat_web.py` / `chat_local.py` / `main.py`）和 `desktop.pyw` 都从这里取，
避免每个文件各写一份 `APP_DIR.parent / "data"`——之前就是因为各写各的，
`data\config` 覆盖层一度只有网页入口读得到。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

# 代码目录：app\
APP_DIR = Path(__file__).resolve().parent
# 工作区根：和 .python\ / assets\ / data\ 平级
WORKSPACE = APP_DIR.parent


def local_app_data_dir() -> Path:
    """用户级应用数据目录（每用户独立，不跟随程序目录）。"""
    if sys.platform.startswith("win"):
        base = os.environ.get("LOCALAPPDATA") or os.environ.get("APPDATA") or ""
        if base:
            return Path(base) / "Veyra"
        return Path.home() / "AppData" / "Local" / "Veyra"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / "Veyra"
    base = os.environ.get("XDG_DATA_HOME") or ""
    return (Path(base) if base else Path.home() / ".local" / "share") / "veyra"


# 托管安装的第三方脚本装这里，不要放工作区：
# 工作区是「程序 + 源码 + 数据」混放的位置，可能被同步备份、被设成只读，
# 也可能被 agent 沙箱打上完整性标签/切断 ACL 继承——那样装进去的脚本会写不了
# 自己的 log、跑不了 git 更新。运行时要执行的程序放进用户数据目录更稳。
GAMES_DIR = local_app_data_dir() / "games"

# 运行时数据只写这里（程序目录可以只读）
DATA_DIR = WORKSPACE / "data"
CONFIG_DIR = DATA_DIR / "config"
LOG_DIR = DATA_DIR / "logs"

# —— agent 的资产（渠道无关，可随时增删）——
# 记忆：sessions/ 是每个会话的 JSON，archive/ 是裁剪出去的旧轮次（可检索）
MEMORY_DIR = DATA_DIR / "memory"
SESSION_DIR = MEMORY_DIR / "sessions"
ARCHIVE_DIR = MEMORY_DIR / "archive"
# 人格：改了这里就换了她的说话方式，与 .env / 程序目录无关
PERSONA_DIR = DATA_DIR / "persona"
# 剧场模式：与伙伴主记忆彻底隔离的角色卡与独立剧本会话
THEATER_DIR = DATA_DIR / "theater"

# 静态资源
WEB_DIR = APP_DIR / "web"
ASSETS_DIR = WORKSPACE / "assets"

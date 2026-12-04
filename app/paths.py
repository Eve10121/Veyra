r"""工作区里的固定路径，只在这里定义一次。

三个入口（`chat_web.py` / `chat_local.py` / `main.py`）和 `desktop.pyw` 都从这里取，
避免每个文件各写一份 `APP_DIR.parent / "data"`——之前就是因为各写各的，
`data\config` 覆盖层一度只有网页入口读得到。
"""

from __future__ import annotations

from pathlib import Path

# 代码目录：app\
APP_DIR = Path(__file__).resolve().parent
# 工作区根：和 .python\ / assets\ / data\ 平级
WORKSPACE = APP_DIR.parent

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

# 静态资源
WEB_DIR = APP_DIR / "web"
ASSETS_DIR = WORKSPACE / "assets"

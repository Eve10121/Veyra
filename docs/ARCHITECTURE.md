# 现行系统架构与契约（2026-12-02 同步）

> 目的：说明 Veyra 当前的分层边界、目录布局、HTTP / SSE 契约与数据目录结构，方便新增功能时找准落点、避免把逻辑重新揉进入口或内核。
>
> 现行测试验收线只维护在 [NEW-SESSION-PROMPT.md](NEW-SESSION-PROMPT.md) 铁律 2，本文不再写硬编码数字。

## 1. 分层架构（L0–L5）

```
┌────────────────────────────────────────────────────────────────┐
│ L0 入口        chat_web.py / chat_local.py / main.py / desktop │
│                负责：参数解析、bootstrap、Bridge 轮次编排       │
├────────────────────────────────────────────────────────────────┤
│ L1 服务层      app/services/        （无 HTTP、可单独测试）     │
│                AgentService         settings / Agent 热重载     │
│                memory* / turn_memory 档案、摘要、FTS 召回、笔记 │
│                config_service / persona / proactive / tts ...  │
├────────────────────────────────────────────────────────────────┤
│ L2 传输层      app/server/          （薄：只做路由与 JSON/SSE） │
│                http.py              Router + 鉴权/CORS/JSON 工具│
│                16 个 routes_*.py    按领域拆分的 REST 与 SSE 端点│
├────────────────────────────────────────────────────────────────┤
│ L3 渠道        app/channels/        web.py（SSE 广播）等       │
├────────────────────────────────────────────────────────────────┤
│ L4 对话内核    app/agent_core/（含对话引擎 engine/）           │
│                上下文、Tool 注册、一轮推理、FTS5 召回引擎       │
├────────────────────────────────────────────────────────────────┤
│ L5 基础设施    config_overlay.py / window_host.py / host_*.py / paths.py │
└────────────────────────────────────────────────────────────────┘
```

**边界原则**：数据从 L2 往下走只通过 L1 的服务接口；L1 不依赖 L2；`app/agent_core/` 不依赖 L2 与 Web 前端。

## 2. 现行目录结构

```
app/
  server/
    http.py                # Router + token/origin 守卫 + json_reply / sse 工具
    routes_app.py          # 健康检查、应用版本、主机通知、重启/退出
    routes_backup.py       # 配置/数据一键备份与恢复
    routes_chat.py         # /api/meta /history /events /send /regenerate /cancel /reset
    routes_config.py       # /api/config /onboarding /models
    routes_extensions.py   # /api/extensions*
    routes_games.py        # /api/games*（MAA / 星铁开关与状态）
    routes_media.py        # /api/upload /avatar /sticker /media
    routes_memory.py       # /api/memory /session /search /profile /profile/undo /notes /preview
    routes_onboarding.py   # 首次引导流程接口
    routes_persona.py      # /api/persona*
    routes_pet.py          # /pet 页面与 /api/pet* 状态接口
    routes_proactive.py    # /api/proactive*
    routes_sessions.py     # /api/sessions*
    routes_tts.py          # /api/tts*
    routes_ui.py           # /api/ui*（外观/语言/面板偏好）
    routes_versions.py     # /api/versions* 快照列表与回滚
  agent_core/
    recall.py              # 归档检索入口、时间衰减、问答配对、长文本降权
    recall_index.py        # 内置 sqlite3 FTS5 + BM25 索引（零外部依赖）
    llm.py / memory.py / session.py / dispatcher.py
  services/                # 业务服务（memory / memory_profile / memory_recall / memory_notes / turn_memory 等）
  channels/                # WebChannel + SSE 广播
  web/
    chat.html              # 主界面骨架与资源版本号
    static/
      styles/*.css         # 9 层样式（base/chat/panels-core/themes/panels-views/chat-overlays/polish-and-motion/bond/models-and-combo）
      app.js               # 对话主舞台、SSE 循环、外观应用、模块装配
      ui-utils.js          # 纯函数（颜色/渐变、Markdown 渲染、闲置与夜间判定）
      voice.js             # 本地语音识别（ASR）控制
      panels/*.js          # 12 个独立面板模块
      features/*.js        # avatar-crop / bond-drawer / image-viewer
  paths.py                 # WORKSPACE / APP_DIR / DATA_DIR / MEMORY_DIR / SESSION_DIR
  bootstrap.py             # Settings 加载、覆盖层叠加、Agent 与会话装配
  chat_web.py              # 服务主入口与 Bridge
  config_overlay.py        # 可编辑配置声明、校验与服务商预设
  window_host.py           # 窗口宿主抽象（WebView2 / Chrome）
```

## 3. 契约

### 3.1 HTTP

- 路径按 `/api/<资源>/<动作>` 组织。
- 响应为 JSON 对象：成功返回 `{"ok": true, ...}` 或资源对象，失败返回 `{"error": "中文原因"}` 配对应状态码（`200 / 400 / 401 / 404 / 409 / 500`）。
- 需要鉴权的端点校验 `X-Auth-Token` 或 `?t=` 查询参数，以及本地 Host / Origin 白名单。
- 前端只使用 `fetch` 与 `EventSource`，不依赖 `alert` / `confirm` / `prompt` / `window.open`。

### 3.2 SSE 事件（`/api/events`）

统一 JSON 信封，`type` 涵盖：

| type | 主要字段 | 用途 |
|---|---|---|
| `status` | `state: thinking\|idle` | 忙碌与输入锁定状态 |
| `step` | `text` | 边做边说的步骤进度（前端可折叠） |
| `tool` | `name` | 当前调用的工具提示 |
| `delta` | `text` | 流式回复增量文本 |
| `stream_reset` | — | 工具调用前后重置流式缓冲行 |
| `image` | `url` / `data` | 回复附图 |
| `reply` | `text, actions, elapsed, steps, emotion, recalled?` | 一轮完成回复与本次召回来源摘要 |
| `cancelled` | `text` | 用户中止生成时保留已生成前缀 |
| `error` | `text` | 可展示给用户的错误信息 |
| `event` | `source, text` | 扩展或定时触发的事件消息 |
| `session` | `key` | 会话变更或归档完成后刷新界面 |
| `memory_saved` | `key, items` | 即时抽取写入新长期事实时推给前端弹窗提示与撤销 |
| `hotkey` | `action` | 全局快捷键事件（语音按下/松开、唤出输入） |
| `reset` | — | 会话被清空 |

前端遇到不认识的 `type` 直接忽略，新增事件保持向后兼容。

### 3.3 配置优先级

固定优先级：**环境变量 > `data\config\settings.json` > `app\.env` > 代码默认**。

- 可编辑字段集中声明在 `config_overlay.py`，敏感密钥落在 `data\config\secret.json`。
- 前端「开始」「习惯」「记忆」等面板修改配置后按作用域热重载，不覆盖 `data\` 下运行资产。

### 3.4 数据目录（`data/`）

```
data/
  config/{settings.json, secret.json, ui.json, proactive.json, prices.json, tts.json}
  persona/                              # 人格资产（按会话隔离）
  memory/
    sessions/<sha1(key)[:16]>.json      # 会话工作副本（受 TTL 管理）
    imported/<key>.json                 # 导入的旧记忆副本（启动时恢复）
    archive/<key>.json                  # 归档旧轮次与 digest 批次摘要
    profiles/<key>.json                 # 长期事实档案（关系 / 偏好 / 约定 / 进行中）
    notes/*.md                          # Markdown 记忆笔记（自动参与检索注入）
    recall_fts.sqlite3                  # 归档/导入记忆的本地 SQLite FTS5 + BM25 索引
  extensions/                           # 扩展源码（data/extensions/*/data/ 排除在 git 外）
  logs/{chat_web.log, desktop.log}
  versions/                             # SHA-256 快照与回滚历史
```

规则：程序代码与运行数据分离，升级不覆盖 `data\`；导入记忆由 `services/memory_assets.restore_imported()` 在启动时恢复。

## 4. 并发与热重载

- `Conversation` 自带异步锁（`per-conversation`），保证单会话内顺序一致、不同会话互不阻塞。
- `AgentService.reconfigure(scope)` 按作用域热替换 LLM、人格提示词或表情库，避免整进程重启丢上下文。
- 后台即时事实抽取与归档压缩通过 `TurnSummaryMemory` 的异步任务调度（`extracting` / `summarizing` 集合防重入），失败时静默降级，不阻塞主对话。

## 5. 扩展点对照表

| 需求 | 改动位置 |
|---|---|
| 新增可配置项 | `app/config_overlay.py` + 对应前端面板模块 `app/web/static/panels/*.js` |
| 新增 HTTP 接口 | `app/server/routes_*.py` + `app/services/*` |
| 新增独立设置面板或子功能 | `app/web/chat.html` + `app/web/static/panels/*.js` / `features/*.js` + `styles/*.css` |
| 新增扩展能力或工具 | `data/extensions/<name>/manifest.json` + 工具脚本（不需改主内核） |
| 调整记忆召回或排序 | `app/services/memory_recall.py` / `memory_profile.py` / `memory_notes.py` / `app/agent_core/recall*.py` |
| 调整桌面窗口宿主或桌宠 | `tools/webview-host/*.cs` + `app/host_webview.py` / `assets/pet/rig/` |

## 6. 换宿主兼容清单

页面对宿主能力保持可选封装（`window.host`）：

- 只用 `fetch` / `EventSource` / CSS，不依赖 `window.open`、`alert` / `confirm` / `prompt`。
- 在低权限沙箱外由宿主提供的窗口聚焦、托盘与桌面控制，允许空降级回纯网页模式。

## 7. 约束与验收

- 坚持零外部构建链：Python 标准库 + Windows 自带 `csc.exe` + 零构建原生 JS/CSS。
- 每次提交前运行统一校验脚本：

```powershell
& 'D:\Veyra\.python\python.exe' 'D:\Veyra\tools\check.py'
```

该脚本覆盖 Python AST 编译、全部 JS 语法检查、C# 宿主编译与完整测试套件（含 HTTP 路由、面板 DOM 测验、CSS 契约与文档验收线数字检查）。

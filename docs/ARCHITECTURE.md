# 架构与接口

## 1. 请求如何流转

桌面应用由 `desktop.pyw` 启动，浏览器和联网手机共用 `app/chat_web.py` 提供的服务。命令行入口为 `app/chat_local.py`。

1. `server/http.py` 处理请求鉴权、路由和响应。各个 `routes_*.py` 模块把参数交给对应的服务。
2. `services/chat_bridge.py` 中的 `Bridge` 协调当前会话和对话轮次。`agent_core/engine/` 负责上下文、模型调用和工具执行，独立于 HTTP 和页面。
3. `WebChannel` 与 `services/event_bus.py` 负责事件投递。浏览器中的 `features/sse-client.js` 分发事件，`features/message-render.js` 渲染消息。
4. 运行数据写入 `data/`。桌面窗口由 `window_host.py` 和 `host_webview.py` 管理。

## 2. 目录与职责

以下路径相对于 `app/`。更细的选择器和交互入口见[前端代码定位](UI-CODE-MAP.md)。

| 目录或文件 | 职责 |
|---|---|
| `bootstrap.py`、`agent_setup.py`、`config_overlay.py` | 加载配置、装配模型和工具、验证可编辑字段 |
| `server/routes_chat.py`、`routes_sessions.py` | 发送、重试、中断、事件续传、会话与历史记录 |
| `server/routes_tasks.py`、`services/task_*.py` | 委托草稿、步骤授权、执行、版本检查、提醒和备份 |
| `services/bg_tasks.py`、`game_queue.py`、`game_tasks.py` | 后台进度、游戏队列、停止和战报核对 |
| `services/scheduler.py`、`proactive_runner.py` | 定时规则、跨天跟进、主动消息 |
| `services/memory*.py`、`turn_memory.py`、`agent_core/recall*.py` | 档案、摘要、笔记、归档检索与排序 |
| `services/extensions.py`、`mcp_hub.py`、`kb_index.py` | 扩展、MCP 服务和知识库索引 |
| `web/chat.html`、`web/static/app.js` | 装配对话、模式、面板和事件处理器 |
| `web/static/features/`、`panels/`、`styles/` | 交互模块、业务面板和分层样式 |
| `paths.py` | 工作区及运行数据目录 |

## 3. 契约

### 3.1 HTTP

- 路径按 `/api/<资源>/<动作>` 组织。
- 响应为 JSON 对象：成功返回 `{"ok": true, ...}` 或资源对象，失败返回 `{"error": "中文原因"}` 配对应状态码（`200 / 400 / 401 / 404 / 409 / 500`）。
- 需要鉴权的端点校验 `X-Auth-Token` 或 `?t=` 查询参数，以及本地 Host / Origin 白名单。
- 前端只使用 `fetch` 与 `EventSource`，不依赖 `alert` / `confirm` / `prompt` / `window.open`。

### 3.2 SSE 事件（`/api/events`）

事件按 `_seq` 递增，客户端用 `?since=` 或 `Last-Event-ID` 请求续传。带 `owner` 的事件只投递给当前对应的伙伴。游标超过服务端当前序号或已落在缓冲区外时，服务端发送 `resync_required`。客户端通过 `/api/turn-state` 恢复生成中的文本和步骤，空闲时重新读取历史。

| type | 主要字段 | 用途 |
|---|---|---|
| `user` | `text, images, at` | 同步其他窗口发出的消息 |
| `task_card` | `id, action, version?` | 更新委托卡或全局委托开关 |
| `bg_task` | `action, task` | 更新聊天区后台任务进度 |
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
  tasks/tasks.sqlite3                   # 伙伴委托、步骤、成果、跟进及执行凭据
  extensions/                           # 扩展源码（data/extensions/*/data/ 排除在 git 外）
  logs/{chat_web.log, desktop.log}
  versions/                             # SHA-256 快照与回滚历史
```

规则：程序代码与运行数据分离，升级不覆盖 `data\`；导入记忆由 `services/memory_assets.restore_imported()` 在启动时恢复。

## 4. 并发与热重载

- `Conversation` 自带异步锁（`per-conversation`），保证单会话内顺序一致、不同会话互不阻塞。
- `AgentService.update_config()` 负责应用设置变更，`reload_persona()` 负责重载人格。
- 后台即时事实抽取与归档压缩通过 `TurnSummaryMemory` 的异步任务调度（`extracting` / `summarizing` 集合防重入），失败时静默降级，不阻塞主对话。

### 伙伴委托

任务按伙伴隔离。卡片提交用户看到的版本，服务端在同一事务中核对版本和权限、领取执行并记录事件。重启后，缺少结果依据的执行进入待核对状态。用户确认前不会自动重试。关闭伙伴委托或恢复任务库快照会撤销未使用的授权并停用跟进。保留下来的约定时间仅供核对。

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

## 7. 验证

从仓库根目录执行 `python tools/check.py`。CI 先[构建可选组件](../tools/ui-components/README.md)并同步移动端共享资源，再在 Windows、Linux 和 macOS 上运行检查。测试基线见[文档索引](README.md)。

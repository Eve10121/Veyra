# 任务单：羁绊抽屉（事实档案面板）

> **2026-11-29 复盘**：用户觉得「侧栏抽屉」太重，最终形态是**聊天区右下角的小悬浮球，
> 点开在球上方展开浮窗**（`#bondBall` / `.bond-pop`，点外面或 Esc 关闭，面板打开时球隐藏）。
> 下面这份规格保留作历史，新的实现见 `docs/archive/UI-HANDOFF.md` 的 0‴ 节。

> 交给新的 coding agent。**只改前端**，后端接口已经现成。
> 先按顺序读：[NEW-SESSION-PROMPT.md](../NEW-SESSION-PROMPT.md)（铁律）、[UI-CODE-MAP.md](../UI-CODE-MAP.md)（🔒 段）、
> [UI-HANDOFF.md](UI-HANDOFF.md) 的 0‴ 节（最新的两个动效约定）。

---

## 0. 一句话

在侧边栏加一个能平滑滑出的抽屉，把**当前人格**的长期档案（关系 / 偏好 / 约定 / 进行中）
渲染成一组带微弱悬浮阴影的小卡片 —— 让「她有在记住你」这件事看得见。**只读**。

## 1. 数据契约（已存在，不要动后端）

`GET /api/memory/profile?key=<会话 key>`（`app/server/routes_memory.py:87`）：

```json
{
  "key": "web:main",
  "items": [
    {"slot": "关系", "text": "叫你「老板」", "at": 1732900000.0, "seen_at": 1732900000.0, "pinned": true, "retired": false}
  ],
  "text": "【关于对方，你记得的（长期档案）】\n· 关系：……"
}
```

- `slot` 只有四个值、顺序固定：**关系 → 偏好 → 约定 → 进行中**（`services/memory_profile.py` 的 `SLOTS`）
- `retired: true` = 自动过期（约定 45 天 / 进行中 30 天没再被提到）→ 卡片显示「（已过期）」、灰一点，
  **不要过滤掉**（用户要能看见、也能去「记忆 → 长期档案」里取消）
- 后端已经限制了条目数：每槽 ≤ 6、总数 ≤ 24
- ⚠ **不要用 `memory_profile.render_for()`**：那是「按当前这句话挑几条注入提示词」的函数，
  面板用它会只显示一小部分。面板要的是 `items()`（已由上面的接口给出）
- 当前会话 key 用 `app.js` 里的 `avatarKey`（`let avatarKey` 约 L479，切会话时在 `refreshMeta` 里赋值）

## 2. 交互

| 项 | 要求 |
|---|---|
| 入口 | 侧栏（`.rail`）里加一个「羁绊」`rail-item`，放在「人格与记忆」那组附近 |
| 抽屉 | 从**右侧**滑出（`transform: translateX(100%)` → `0`，220–260ms，`--ease-spring`） |
| 关闭 | 点遮罩 / Esc / 再点入口；关闭后 `hidden` 或 `display:none`，**不能挡住聊天输入** |
| 数据 | 打开时拉一次；`avatarKey` 变了（切会话）要重新拉 |
| 手机 | 宽度 ≤ 600px 时整宽或 92vw，跟第 22 节的手机抽屉同一套手感 |
| 空态 | 一句话「还没有记住什么」，不是错误提示 |

## 3. 视觉

- 卡片：`background: var(--card-bg)`、`border: 1px solid var(--line)`、`border-radius: var(--r-md)`、
  `box-shadow: var(--shadow-sm)`；悬停 `translateY(-1px)` + `var(--shadow-card)`
- 分组标题：小号 `var(--muted)` + 数量；组与组之间 16–20px 呼吸留白
- 长文本：一行放不下就截断 + `title` 属性给全文（条目本身 ≤ 60 字）
- **不许**改 `--user` / `--accent*` / 主题 id；新样式追加到 `app.css` 文件末尾的**新一节（25）**，
  不要动第 22 节里已有的手机侧栏规则（`test_css_order.py` 会咬）

## 4. 代码落点

| 文件 | 改什么 |
|---|---|
| `app/web/chat.html` | 抽屉容器 + 入口按钮（`.rail` 内） |
| `app/web/static/app.css` | 新的「25. 羁绊抽屉」节（文件末尾） |
| `app/web/static/app.js` | `initBondDrawer()`：fetch、渲染、开关、切会话刷新；渲染一律走现成的 `escapeHtml` |
| 后端 | **不动**（`services/memory_profile.py`、`routes_memory.py` 已够用） |

## 5. 测试与验收

- 有纯逻辑（分组 / 排序 / 过期标记）就放 `ui-utils.js` 并加 `tests/ui_utils.test.js` 断言；没有就别硬加
- `tests/test_css_contracts.py` 加第 8 条：钉住「抽屉关闭时不可点穿、且没有改颜色变量」
- 验收线会从 **925 变成 926** —— 记得同步 `docs/NEW-SESSION-PROMPT.md` 铁律 2 的那个数字
  （**唯一出处**，`test_doc_counts.py` 盯着；README 里不许再抄一份）
- 跑测试：

  ```powershell
  $env:QQBOT_TEST_TMP = Join-Path $env:TEMP 'veyra-testtmp'
  cd D:\Veyra\app
  & 'D:\Veyra\.python\python.exe' 'tests\run_tests.py'   # 要 926/926、exit 0
  ```

- 改前端必须 bump `?v=`（`chat.html` 里 `app.css` / `app.js` / 需要时 `ui-utils.js`），然后刷新页面
- 浏览器实测：切会话后条目跟着换、过期条目有标记、Esc 能关、手机上不挡输入框

## 6. 这个项目特有的坑

- **沙箱里写不进 `app\web\`**（`Permission denied`）：用编辑工具改文件，别用 PowerShell 重定向
- 中文内容检索用 `grep`/`read` 工具；用 PowerShell 读 UTF-8 中文会乱码、会误判「文档里没写」
- 档案正文**不要**塞进聊天或系统提示 —— 那是 `render_for` 的职责，面板只负责显示
- `retired` 是自动过期，不是删除；`pinned` 的条目永远不会被自动改写
- 改完跑测试前先 `node --check app.js`，`app.js` 是一个大 IIFE，语法错整个页面白屏

## 7. 完成定义

- [ ] 四组卡片渲染正确（含空组、空档案、已过期标记）
- [ ] 切会话重新拉数据；打开/关闭动效顺滑、无布局跳动
- [ ] 遮罩关闭时点穿正常（能直接点输入框）
- [ ] `926/926`、`exit 0`；版本号已 bump
- [ ] 文档同步：UI-HANDOFF 0‴ 追加、UI-CODE-MAP 加一行、使用说明加一句
- [ ] 提交信息写清「做了什么 / 怎么验的（贴数字）」

# Veyra 剧场第三阶段（P3）：群聊（Group Chat）规划方案

**状态：规划草案（顺延至 [单角色卡深度打磨规划](THEATER-SINGLE-CARD-PARITY.md) 完成后再实施）。**

**上游基线：** [SillyTavern 1.19.1 (`82b64a45`)](https://github.com/SillyTavern/SillyTavern/tree/82b64a45c34facbc98ff4b9f33c067d3ccab6a17) 的 `public/scripts/group-chats.js`；延续 Veyra P0、P1、P2 已验收基线（单角色卡完整管线、CharX/V3 安全资源导入、cl100k_base 精确 Token 计数、PC 与 Android 离线共用纯 JS 引擎、伙伴模式严格隔离）。

---

## 1. 目标与核心约束

群聊不是把多张角色卡简单拼进一条系统提示，而是包含成员调度、多说话者身份归属、多角色提示词合成、世界书作用域、批次中断与分支恢复的完整子系统。

### 必须守住的约束
1. **单角色与伙伴零回归**：现有单角色卡会话、存档、正则、MVU 与伙伴模式主记忆保持 100% 兼容与严格隔离。
2. **双端同源**：核心调度、提示词合成与状态迁移全部用零外部依赖纯 JS 实现于 `app/web/static/theater/`，PC Web 与 Android 离线壳共用同一份代码。
3. **沙盒边界不扩大**：多张角色卡同场时，各卡正则、脚本与前端状态栏仍受既有 iframe 沙盒限制，不得跨卡读写宿主机或互相污染变量。
4. **失败可恢复**：批次生成中途取消、超时或单成员接口失败时，已完成的发言不丢失，失败槽位干净回滚，冷却与变量不提前脏写。

### 本阶段明确不做（Non-Goals）
- 不实现实时多端联机/多人联机群聊（仅支持单用户与多名 AI 角色互动）。
- 不把群聊数据强行降级为单角色 PNG/CharX 导出格式。
- 不在首版为每名成员配置独立的第三方 API 渠道（首版共用剧场主模型配置，后续按需扩展）。

---

## 2. 数据模型与存档迁移设计

### 2.1 群组实体（Group）
新增独立群组存储：
- PC 端：`data/theater/groups/<group_id>.json`（原子写入，遵循与 `cards/` 一致的 ID 清洗与软删除约定）。
- Android 离线端：IndexedDB 新增 `groups` objectStore，并纳入 `/api/theater/sync/diff` 与 `/api/theater/sync/push` LWW 增量同步（旧客户端缺省 `groups: []` 向后兼容）。

群组字段对齐 SillyTavern 1.19.1 `Group` 结构：

| 字段 | 类型 | 说明 |
|---|---|---|
| `id` | `string` | 群组唯一 ID，前缀 `grp_` |
| `name` | `string` | 群聊名称 |
| `avatar_data_url` | `string` | 可选安全位图 Data URL，留空时前端拼贴前 4 名成员头像 |
| `members` | `string[]` | 成员 `card_id` 有序数组 |
| `disabled_members` | `string[]` | 静音/禁言成员 `card_id` 列表 |
| `member_talkativeness` | `Record<string, number>` | 成员发言积极度覆盖值（`0.0`–`1.0`，缺省读取卡内 `extensions.talkativeness` 或 `0.5`） |
| `activation_strategy` | `0 \| 1 \| 2 \| 3` | 发言顺序策略：`NATURAL=0`、`LIST=1`、`MANUAL=2`、`POOLED=3` |
| `generation_mode` | `0 \| 1 \| 2` | 成员定义拼装模式：`SWAP=0`、`APPEND=1`、`APPEND_DISABLED=2` |
| `allow_self_responses` | `boolean` | 是否允许同一角色连续发言（默认 `false`） |
| `auto_mode_delay` | `number` | 自动对话模式间隔秒数（默认 `5`，受限执行） |
| `group_scenario` | `string` | 可选群聊共同场景覆盖 |
| `lorebook_ids` | `string[]` | 绑定到本群聊的额外世界书 ID |
| `created_at` / `updated_at` / `deleted` | `number` / `boolean` | LWW 同步与软删除元数据 |

### 2.2 会话模型与零破坏迁移
- **现有单角色存档**：无需迁移脚本。缺失 `session_type` 字段一律视作 `"single"`，继续走原 `card_id` 路径。
- **群聊会话**：
  - `session_type: "group"`
  - `group_id: "grp_..."`
  - `card_id: ""`（明确置空，防止被单卡列表误收）
  - `chat_metadata.group_pool_state`: `POOLED` 策略的已发言成员集合（随分支/回溯一起快照）
- **消息级说话者身份**：每条 `assistant` 消息新增/规范化：
  - `speaker_card_id`: 发出该消息的角色卡 ID
  - `name`: 发言角色当时的显示名（即使后续改名或移除成员，历史仍可正确展示）
  - `extra.gen_id`: 本轮批次生成 ID（时间戳或递增号），用于“整轮重生成”时精准回滚同一批次的多条回复
  - `extra.swipe_speakers`: 若单条消息被切换/重生成，记录所属成员与各候选变量槽 `extra.swipeVariables`

---

## 3. 成员发言调度器（`group-scheduler.js`）

新建纯 JS 模块 `app/web/static/theater/group-scheduler.js`，独立于 DOM，便于单测与跨端共用。

### 3.1 四种激活策略（对齐 `group-chats.js` L122-L127）
1. **NATURAL (0，自然顺序)**：
   - 扫描触发文本（用户最新输入，或无输入时的最后一条非系统消息）中提及的启用成员名称，按出现位置先后排序。
   - 若无明确提及，按成员 `talkativeness`（结合可注入的伪随机函数 `random()` 以便测试复现）筛选激活成员；若全员未中签则保底选出 1 名启用成员。
   - 当 `allow_self_responses === false` 时，过滤掉上一条非用户发言的同一成员（除非全群仅剩该 1 名启用成员）。
2. **LIST (1，列表顺序)**：
   - 严格按 `group.members` 中未静音成员的顺序依次激活。
3. **MANUAL (2，手动点名)**：
   - 用户发送普通消息后不自动触发成员回复（仅落盘用户消息），等待用户点击成员头像点名发言；若用户直接点“继续/触发发言”，随机或按序激活 1 名启用成员。
4. **POOLED (3，轮询池)**：
   - 维护当前轮次尚未发言的启用成员池；池内随机或按序选出成员发言，全部发完后重置池子，避免部分角色长期沉默。

### 3.2 批次执行、取消、重生成与手动点名
- **顺序串行流式生成**：单批次产出 `activatedMembers` 队列后，逐一组装请求并流式输出；前一位成员完成并落盘后，下一位成员立即看到上一位的新发言。
- **中途取消（Abort）**：点击“停止”或切会话时，立即中止当前流式请求并清空剩余待发言队列；已完成的成员消息保留，未完成的半截消息遵循现有 `aborted` 处理规则，绝不产生幽灵请求。
- **两级重生成**：
  - **单条重生成 / 候选切换（Swipe）**：仅针对该消息对应的 `speaker_card_id` 重新生成并新增候选槽（若该成员已移出群聊，给出明确中文提示，对齐 ST 行为）。
  - **整轮重生成（Regenerate Group）**：按尾部连续相同的 `extra.gen_id` 清理上一批次生成的成员回复，重新运行调度器生成新一轮。
- **手动点名（Force Speak）**：用户随时可点击某成员（包括已静音成员的强制单次发言选项）立即追加一条该成员的回复。
- **自动对话（Auto Mode，可选）**：默认关闭；开启时强制设置安全护栏（最小间隔 >= 3 秒、单次会话最大连续自动轮数上限、切页/失焦/错误时自动暂停）。

---

## 4. 群组提示词拼装与世界书作用域

扩展 `app/web/static/theater/prompt-pipeline.js`（新增 `buildGroupTheaterRequest` 或在 `buildTheaterRequest` 中通过 `group` 选项分支，复用全部预设排序、宏引擎、正则管线与 Token 预算逻辑）。

### 4.1 角色定义拼装模式（`generation_mode`，对齐 `group-chats.js` L129-L133）
- **SWAP (0)**：仅向模型注入当前发言成员的 `description` / `personality` / `scenario` / `mes_example` / `system_prompt` / `post_history_instructions`。
- **APPEND (1)**：以当前发言成员为主角，按群成员顺序拼接所有**启用成员**的角色卡设定（附清晰分隔与角色名标识），并将群组 `group_scenario`（若配置）合并或覆盖场景。
- **APPEND_DISABLED (2)**：同 `APPEND`，但同时包含已静音成员的设定（适合“在场但不发言”的旁观/昏迷/NPC 角色）。

### 4.2 群聊宏与历史名称归属
- 宏运行时新增群聊变量：
  - `{{char}}`：始终指向**当前正在生成回复的成员名**。
  - `{{group}}`：全部群成员名称列表（逗号分隔）。
  - `{{groupNotMuted}}`：当前启用（未静音）成员名称列表。
- 历史消息归属：
  - 群聊模式下，其他成员的过往发言在发给当前成员的模型上下文中必须带明确说话者身份（复用 `preset-engine.js` 的 `names_behavior`：默认至少在消息正文或 completion `name` 中标明发言者，防止模型混淆角色人称）。
  - 保留用户与各成员消息的原始顺序与换行。

### 4.3 世界书作用域与防串卡规则
- 扫描来源顺序：
  1. 全局启用世界书
  2. 群组绑定世界书（`group.lorebook_ids`）
  3. 当前发言成员的内嵌世界书（`character_book`）
  4. 可选开关：是否同时扫描其他启用成员的内嵌世界书（默认仅扫描当前成员 + 群组 + 全局，避免大卡世界书爆炸）。
- `[InitVar]` 隔离：沿用 P0/P1 修复的跨卡隔离规则，仅允许群组/当前成员世界书初始化对应作用域，不读取无关单卡的世界书。
- 计时器（delay / sticky / cooldown）：按 `session` 内 `(bookId, uid)` 记录，批次内每新增一条成员消息按消息数推进时钟；单条重生成或整轮回滚时，按快照恢复计时器状态。

### 4.4 Token 计数与超限告警
- 复用 P2 `token-counter.js`：在 `APPEND` / `APPEND_DISABLED` 模式下，多角色设定总长度显著增加；若必要内容（系统提示 + 多成员设定 + 必选世界书 + 最新输入）超出上下文预算，立即触发可见告警并建议切换为 `SWAP` 模式或调大上下文上限。

---

## 5. 扩展、正则与前端卡兼容边界

| 能力 | 群聊策略 | 说明 |
|---|---|---|
| 正则脚本（显示/发送） | 全局 + 预设 + **当前发言成员卡**正则 | 渲染某条消息时按该条消息的 `speaker_card_id` 匹配所属卡正则，避免 A 卡正则误伤 B 卡正文 |
| 前端 HTML 状态栏 / 脚本按钮 | 按 `speaker_card_id` 隔离沙盒 iframe | 按钮点击回执路由回对应成员上下文；同群多张重度前端卡并存时，仅当前消息所属卡渲染其状态栏 |
| MVU 变量 | **待确认策略**（见第 8 节） | 需决定采用“全群共享 `chat_metadata.variables`”还是“按 `speaker_card_id` 分槽 + 群共享命名空间” |
| 第三方扩展（如柏宝书） | 同步 `ctx.groupId` 与每条 `chat[i].name` | 在 `st-compat-shim.js` 补齐 `groupId`、`groups` 只读视图，并标记依赖单卡假设的扩展可能受限 |

---

## 6. UI/UX 与双端交互方案

### 6.1 入口与群组管理
- 角色卡库顶部新增切换标签：`单人角色` / `群聊`（或“新建群聊”按钮）。
- 群聊创建/编辑弹窗：
  - 从已有角色卡勾选成员（至少 1 名），支持拖拽或上下键调整顺序。
  - 成员行内支持切换静音开关、调整 `talkativeness` 滑块、移除成员。
  - 配置项：群名、群头像、激活策略（自然 / 列表 / 手动 / 轮询池）、设定拼装模式（仅当前 / 拼接启用 / 拼接全部）、允许连续发言开关、群场景说明、绑定世界书。

### 6.2 群聊对话舞台（PC 与手机离线共用）
- **成员快捷条**：输入框上方或顶部提供横向可滚动成员头像条。
  - 单击成员头像：立即点名该成员发言（支持静音成员提示）。
  - 成员状态角标：显示静音图标、当前排队序号（如 `1`、`2`）和正在生成的脉冲状态。
- **消息气泡**：每条助手消息显示该发言成员的独立头像与角色名；支持单条编辑、候选切换、删除、从该楼分支，以及底部“整轮重生成”入口。
- **提示词查看器**：展示本次请求对应的“当前发言成员”、所选 `generation_mode`、Token 计数模式（精确/估算）与实际发送 `messages`。

---

## 7. 分阶段实施路线与验收门禁

### 阶段 M1：数据层、调度器与提示词管线（纯逻辑，零 UI 破坏）
- [ ] 后端 `app/services/theater.py` 与 `app/server/routes_theater.py` 新增群组 CRUD、群聊会话校验与同步接口；离线端 `theater-offline.js` 新增 IndexedDB `groups` store。
- [ ] 新增 `app/web/static/theater/group-scheduler.js` 实现 4 种策略、批次 ID、停止与防自言自语。
- [ ] 扩展 `prompt-pipeline.js` 与 `macro-engine.js` 支持 3 种 `generation_mode`、`{{group}}`/`{{groupNotMuted}}`、多说话者 `name` 归属与群聊世界书作用域。
- [ ] 新增专项回归测试 `app/tests/theater_group.test.js` 与后端 `test_theater.py` 群组用例，确保单角色卡与现有 1073+ 门禁 0 回归。

### 阶段 M2：群聊 UI、脚本隔离与异常恢复
- [ ] `theater-ui.js` 与 `theater.css` 实现群聊列表、创建/编辑面板、成员快捷点名条、队列序号显示、单条/整轮重生成、分支与回溯。
- [ ] 接入 `regex-renderer.js` 与 `st-compat-shim.js` 的 `speaker_card_id` 路由与 `groupId` 上下文。
- [ ] 覆盖边界测试：中途取消清空剩余队列、单成员 500 失败回滚、成员删除后历史仍可读、双分支各自保留独立池状态与世界书计时、切回伙伴模式 0 残留。

### 阶段 M3：SillyTavern 1.19.1 活体对照与真机复测
- [ ] 使用本地 SillyTavern 1.19.1 与 Veyra 导入同一组测试卡（2–3 名成员 + 群世界书），针对 `SWAP` 与 `APPEND`、`NATURAL` 与 `LIST` 跑本地模拟模型抓包对照，核对 `messages` 顺序、说话者名称与参数。
- [ ] 同步 `mobile/www/theater/`，在 Android 真机复测离线与在线群聊冷启动、点名、取消、重启恢复。
- [ ] 跑通全量 JS 专项 + `tools/check.py` + `git diff --check`，经确认后构建 APK 并更新文档。

---

## 8. 实施前待确认的 4 个决策点

在正式写代码前，需要你拍板以下设计选择（均有推荐默认值）：

1. **默认设定拼装模式（`generation_mode`）**：
   - 推荐默认 `APPEND`（拼接所有启用成员设定，角色互动更连贯），超预算时自动提示切换 `SWAP`。
2. **群聊下的 MVU 变量作用域**：
   - 选项 A（推荐）：支持按 `speaker_card_id` 分槽保存各卡独立变量，同时保留群级共享变量对象，避免两张带同类 `stat_data` 的卡互相覆盖。
   - 选项 B：全群共用单一 `chat_metadata.variables`（更简单，但两张 MVU 卡同名字段会冲突）。
3. **自动对话模式（Auto Mode）是否纳入首版（M2）**：
   - 推荐首版先提供“手动发送 + 快捷点名 + 列表/自然多角色连续回复”，Auto Mode 定时循环放到 M2 末尾作为可开关实验项（带轮数上限防跑飞烧 Token）。
4. **酒馆群组 JSON 导入/导出**：
   - 推荐在 M2 支持导入/导出标准 SillyTavern 群组配置 JSON（按成员名或卡名匹配本地已导入角色卡，未匹配成员明确提示）。

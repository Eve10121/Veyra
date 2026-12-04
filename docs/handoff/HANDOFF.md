# 交接：把 QQ 机器人改造成 Agent 内核（阶段 A）

> 这份文档写给**新工作区里的会话**。读完再动手，不要跳。
> 原项目在 `D:\qqpet`，**只读，不许改**。

---

## 0. 一句话目标

把 `D:\qqpet\qqbot\dispatcher.py`（1743 行）里混在一起的
「人设 / 记忆 / 模型 / 工具循环」，抽成一个独立的 **Agent** 内核；
dispatcher 变成**只负责 QQ 收发**的薄适配层。

**行为零变化，524 个测试全绿，才算完成。**

---

## 1. 硬约束（违反就算失败）

1. **`D:\qqpet` 一个字节都不许写。** 只读参照。
2. 新代码全部在 `D:\Veyra`。
3. 不允许「顺手优化」测试里没覆盖的行为。
4. 每一步改完必须跑全量测试；不绿不许进下一步。
5. 每一小步提交一次（`git init` 也行，至少 `.bak` 快照）。

---

## 2. 现状事实（已核实）

| 文件 | 行数 |
|---|---|
| `qqbot/dispatcher.py` | **1743** |
| `qqbot/session.py` | 397 |
| `qqbot/server.py` | 322 |
| `qqbot/tools.py` | 267 |
| `qqbot/llm.py` | 261 |
| `qqbot/skill.py` | 127 |
| `qqbot/policy.py` | 147 |
| `qqbot/onebot.py` | 146 |

dispatcher 里有 **63 个方法**，其中：

- 6 个 `_xxx_block()`：拼系统提示
- 8 个 `if name ==`：硬编码工具分支
- 14 处 `is_owner` / `is_group`：散落的权限判断

测试：`tests/run_tests.py`，**524 个**，零依赖自跑。

---

## 3. 新工作区结构

```
D:\Veyra\
  HANDOFF.md          ← 本文件
  README.md
  app\                ← 从 D:\qqpet 复制的可运行副本（改造对象）
    qqbot\
    skills\
    tests\
    main.py
    persona.txt
    run_tests.py
  agent\              ← 新增：内核（阶段 A 只做这一层）
    __init__.py
    context.py        Stimulus / Reply / TurnContext
    agent.py          Agent：一轮对话
    persona.py        人设 + 能力块
    memory.py         会话/摘要/facts 包装
    tools.py          工具注册表
    pre_actions.py    自动执行（开关机/开应用/截图/搜索）
```

### 复制规则（别整目录拷）

```powershell
# 要拷
qqbot\  skills\  tests\  main.py  persona.txt  run_tests.py

# 不要拷（大、含隐私、含运行时）
.python\  state\  stickers\  plugins\  .env  重建指南\
```

**Python 运行时**直接用 `D:\qqpet\.python\python.exe`（绝对路径），不要复制。

---

## 4. 分层设计（阶段 A）

### 4.1 数据契约 `agent/context.py`

```python
@dataclass
class Stimulus:
    """一条进来的输入，与渠道无关。"""
    session_key: str          # 会话标识（渠道负责生成）
    text: str                 # 已去掉 CQ 码的纯文本
    images: list[dict]        # OpenAI image block 列表，可为空
    is_group: bool = False
    is_owner: bool = False
    user_name: str = ""       # 大喵 / 群友·昵称
    reply_id: str | None = None
    channel: str = "qq"       # 阶段 A 只有 qq
    raw: object | None = None # 渠道原始事件，给工具用

@dataclass
class Reply:
    texts: list[str]          # 已分段
    images: list[bytes]       # 要发的图
    sticker: str = ""         # 表情标签
    actions: list[tuple[str, str]] = field(default_factory=list)
```

### 4.2 Agent `agent/agent.py`

```python
class Agent:
    def __init__(self, settings, llm, memory, tools, persona):
        ...

    async def turn(self, stim: Stimulus) -> Reply:
        # 1. 取历史 → messages
        # 2. persona.system_prompt(tools.capabilities(stim))
        # 3. pre_actions 自动执行，拿到 note
        # 4. 拼 content（时间 / 设备状态 / 历史动作 / 资料本 / 图片描述）
        # 5. 工具循环（原 _ask）
        # 6. 记录 actions 到 memory
        # 7. 返回 Reply（文本分段在渠道层做）
```

**Agent 不认识 QQ**：不 import `onebot`，不碰 `MessageEvent`，不发消息。

### 4.3 方法搬迁映射（照这张表搬）

| 原方法 | 去向 | 说明 |
|---|---|---|
| `_run_chat` | `Agent.turn` | 骨架，但去掉发送/撤回/表情 |
| `_ask` | `Agent._tool_loop` | 保留 vision 客户端切换逻辑 |
| `_run_tool` | `Agent._run_tool` | 原样搬 |
| `_tools` `_screen_tools` `_memory_tools` `_skill_schemas` | `agent/tools.py` | 入参从 `event` 换成 `Stimulus` |
| `_system_prompt` + 6 个 `_xxx_block` | `agent/persona.py` | 见 §5 |
| `_auto_power` `_auto_app` `_auto_screen` `_auto_search` | `agent/pre_actions.py` | 顺序不能变 |
| `_power_action` `_search_query` `_remember_fact` | `agent/pre_actions.py` | 纯函数，跟着走 |
| `_sticker_on_demand` `_sticker_by_mood` | `agent/persona.py` | 选标签是「表达」，不是渠道 |
| `_schedule_summary` `_summarize` `_over_token_budget` `_archive_turns` | `agent/memory.py` | |
| `_annotate` `_with_time` `_time_text` `_device_note` `_reply_context` | `agent/context.py` | 拼进 user content |
| `_session_key` `_reply_id` | **留在 dispatcher** | 渠道概念 |
| `_send` `_send_image` `_delete` `_send_ack` | **留在 dispatcher** | 渠道能力 |
| `_maybe_send_sticker` `_send_sticker` | **留在 dispatcher** | 阶段 A 不动，减少风险 |
| `_run_command` 及 `/help` `/reset` `/ctx` `/cost` `/think` `/facts` `/bili` | **留在 dispatcher** | 命令是渠道层 |
| `handle_event` `handle_message` | **留在 dispatcher** | 入口 |

### 4.4 改造后的 dispatcher（目标 ≤ 600 行）

```python
async def _run_chat(self, event, text):
    stim = self._to_stimulus(event, text)
    reply = await self.agent.turn(stim)
    await self._send_with_ack(event, reply)     # 撤回 + 分段发送
    await self._maybe_send_sticker(event, key, reply.sticker)
```

---

## 5. 人设层怎么变

现在：`_system_prompt()` 里硬拼 7 段：

```
人设(persona.txt) → 【你的能力】→【关于图片】→【怎么发消息】
→【关于时间】→【关于上网】→【关于大喵】→【表情包】(必须最后)
```

阶段 A **保持不变**，只是整段逻辑搬进 `persona.py`，签名改成：

```python
def system_prompt(self, caps: Capabilities) -> str
```

其中 `caps` 由工具注册表算出（有没有手机、有没有搜索、能不能发表情）。
**注意：`【表情包】必须永远是最后一段`**，这条有测试守着（`test_prompt_block_is_last`）。

---

## 6. 迁移顺序（每一步都要全绿）

| 步骤 | 内容 | 验证 |
|---|---|---|
| 0 | 复制 `app\`，跑 `python tests\run_tests.py` | **524 全绿基线** |
| 1 | 写 `agent/context.py`，不改任何调用 | 测试照旧全绿 |
| 2 | 写 `agent/agent.py` 空壳（只包一层 `_run_chat`），dispatcher 调它 | 全绿 |
| 3 | 搬工具循环 `_ask` + `_run_tool` | 全绿 |
| 4 | 搬 `_system_prompt` + 6 block 到 `persona.py` | 全绿，含 `test_prompt_block_is_last` |
| 5 | 搬 `_auto_*` 到 `pre_actions.py` | 全绿（`test_power_auto` / `test_auto_screen` / `test_auto_search`） |
| 6 | 搬摘要到 `memory.py` | 全绿（`test_memory`） |
| 7 | 删掉 dispatcher 里已搬走的死代码 | 全绿 + 行数核对 |

跑测试的命令（没有 pip、没有 pytest，用自带跑器）：

```powershell
$env:QQBOT_TEST_TMP='D:\Veyra\.testtmp'
& 'D:\qqpet\.python\python.exe' 'D:\Veyra\app\tests\run_tests.py'
```

---

## 7. 坑清单（这些地方一定改坏）

1. **自动执行必须在模型调用之前**，且执行完只能 `llm.chat()`（单次），**不能再进工具循环**，否则会重复执行。
2. **`_last_actions` 和 `_current_conversation` 是实例级临时状态**，搬进 Agent 后必须改成**每轮局部变量**，否则并发两个会话会串味。
3. **表情标记在 `split_messages` 之前抽取**，顺序错了表情会变成一条文本消息发出去。
4. **ack 撤回在第一次发送前**执行；搬移后 `_send_with_ack` 的调用顺序不能变。
5. **`wants_search/power/action` 用的是原文**，不是拼好的 content。
6. **facts 注入和 actions 注入都拼在 user content 尾部**，顺序：时间 → 设备状态 → 动作 → 资料本。
7. **vision 客户端切换**：有图且配了 `vision_llm` 时用视觉客户端、且不给工具。搬的时候别丢。
8. **`think` 的 effort 每轮现算**（`/think on` 或「认真想想」），不缓存。
9. **`_send_image` 会压缩**，但表情包走 `_send_sticker` **不压缩**（gif 会变静图）。
10. `persona.txt` 走 `PERSONA_FILE` 读取，人设缺失时回退 `SYSTEM_PROMPT`。

---

## 8. 完成标准

- `app\qqbot\dispatcher.py` ≤ 700 行
- 新增 `agent\` 包 ≤ 900 行
- 524 个测试全绿
- `D:\qqpet` 的 `git status` / 文件时间戳未变
- 用 `D:\qqpet\.python\python.exe main.py --check` 能通过（配置层没被碰坏）

---

## 9. 给新会话的开场提示

> 我在把 QQ 机器人（`D:\qqpet`）的内核改造成 Agent 架构。
> 请先完整读 `D:\Veyra\HANDOFF.md`，再读 `app\qqbot\dispatcher.py`。
> 严格按 HANDOFF 的第 6 节顺序做，每一步跑完全量测试再进下一步。
> `D:\qqpet` 只读，一个字节都不许写。
> 有不确定的地方先问我，不要自己改行为。

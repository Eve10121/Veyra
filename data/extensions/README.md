# 游戏自动化扩展的约定（防打架）

> 现状：只有 `maa`（明日方舟）。以后加第二个游戏时，照这份约定做，两边就不会抢。

## 一、一个游戏 = 一个扩展目录

```
data\extensions\
  maa\            ← 明日方舟（MaaCore）
  m7a\            ← 崩坏：星穹铁道（三月七小助手，2026-11-21 接入，照 §六 写的第一个）
  genshin\        ← 原神（举例）
```

不要在一个目录里塞两个游戏：`envPrompt` 是一整段塞进 system prompt 的，
混在一起模型就分不清"这句话该找谁"。

## 二、工具名带游戏前缀

`maa_status` / `maa_daily` / `maa_stop` → `starrail_status` / `starrail_daily` …

模型是按**名字 + description**挑工具的。叫 `daily` 这种通用名，两个扩展都叫，
后加载的会被 `seen_tools` 挡掉（`extensions.py:412` 有重名跳过），
表现就是"明明装了却不出现"。

## 三、envPrompt 第一句必须写死边界

```text
- **这些工具只管《X》**。master 说别的游戏时，绝对不要用它们，那是别的扩展的事。
- 他说得很泛（就一句「挂日常」）而且装了不止一个脚本时，先问一句「哪个游戏」。
```

`maa` 那份就是这么写的（见 `maa/manifest.json` 的 `envPrompt`）。

## 四、共用一把"游戏锁"（硬互斥）

**文件**：`data\config\game-auto.lock`（所有游戏扩展都读写这一个）

**格式**：

```json
{"game": "arknights", "pid": 12345, "tool": "maa_daily", "started": "2026-11-06 17:20:00"}
```

**规则**：

1. 跑之前先读。`pid` 还活着（`OpenProcess` + `GetExitCodeProcess == STILL_ACTIVE`）就不能跑：
   - 同游戏 → 「上一轮还在跑」
   - 别的游戏 → 「「X」正在跑，等它结束」
2. 能跑就**立刻写自己的 `game` + 当前 pid 占位**，起子进程后把 `pid` 换成子进程 pid。
3. 结束（成功/失败/超时）都要 `unlink`；**只删 `game` 等于自己的锁**，别动别人的。
4. 停止工具（如 `maa_stop`）看到 `game` 不是自己 → **不许杀**，直接报告"不归我管"。

为什么必须硬互斥：两个脚本同时往同一台模拟器（或同一个 adb server）发指令，
轻则互相点错位置，重则把游戏点到崩溃——这跟你手动两只手同时点是一个道理。

不用自己写，直接 import —— 宿主进程里 `app\` 本来就在 `sys.path` 上：

```python
from services.game_lock import claim, set_pid, release, alive, current, describe

ok, why = claim("starrail", "starrail_daily")
if not ok:
    return why                      # 「X 正在跑」之类，直接丢给模型
try:
    proc = 启动子进程()
    set_pid("starrail", proc.pid)   # 把占位 pid 换成子进程 pid
    ...                             # 等它跑完
finally:
    release("starrail")             # 只放自己的锁
```

模块：`app\services\game_lock.py`（`maa` 扩展就是照这个用的，见
`data\extensions\maa\maa_tools.py` 顶部）。脱离宿主单独跑调试时，
它自己会补 `sys.path`，不用手动加。

## 五、自检

```powershell
cd D:\Veyra
& '.\.python\python.exe' -c "import json;print(json.load(open(r'data\config\game-auto.lock',encoding='utf-8')))"
```

留着一把活着的锁却没进程 = 上次崩了，删掉文件即可（或让扩展自己清理）。

---

## 六、接一个新游戏脚本：checklist（2026-11-21 补）

> 先说结论：**参数映射那部分不会重复踩坑，但「跑子进程 + 读事件 + 判完成」这一层会。**
> 下面 8 条是第二个脚本最容易重犯的，每条都已经有现成答案 —— 别自己再写一遍。
> （这些坑全是 `maa` 接进来时踩过的，见 `docs\handoff\HANDOFF-2026-11-21.md` §七/§八。）

### 6.1 八条

| # | 你会看到的症状 | 正确做法 |
|---|---|---|
| 1 | `NameError: name 'logger' is not defined`（日常直接跑不起来） | 扩展**拿不到**宿主的 `logger`/`settings`/`paths`。用 `ctx.log`、`ctx.config`、`ctx.path()` |
| 2 | 「跑完了」被读成「跑了一半」 | 用 `services.child_events.run_json_events()`，别自己写 `poll()` 循环 |
| 3 | 想判断完成，去匹配日志里的字符串 | 看子进程的**协议字段**（MAA 是 `code == 3` / `finished_tasks`），文本判据会静默失效 |
| 4 | 十几分钟里页面一直「正在输入」 | 开跑前 `ctx.bridge.emit({...})` 先说一句「开始跑了」 |
| 5 | 两个脚本抢同一台模拟器 | `services.game_lock`（见 §四），跑一半要能停 |
| 6 | 数据文件写错地方 / 找不到 | `ctx.path("x.json")` → `data\extensions\<名>\data\x.json`（**注意扩展自己那层 `data\`**） |
| 7 | 工具明明装了却不出现 | 名字带游戏前缀 + `envPrompt` 第一句划边界（见 §二/§三） |
| 8 | 写了「参数已同步」，实际没同步 | 拿**它自己的日志**逐字段比发出去的 payload（交接 §98–§101、§100） |

### 6.2 骨架（照抄改名字即可）

```python
"""<游戏> 日常：照 checklist 写的最小骨架。"""
from services.child_events import run_json_events
from services.game_lock import claim, release, set_pid

GAME = "starrail"            # 必须和 manifest 的 "game" 一致
TOOL = "starrail_daily"


def starrail_daily(ctx=None):
    conf = dict(ctx.config) if ctx is not None else {}
    ok, why = claim(GAME, TOOL)
    if not ok:
        return why                              # 「X 正在跑」之类，直接丢回给模型

    done = {"all": False}
    stats = {"battles": 0}

    def on_event(ev):
        data = ev.get("data") or {}
        # ③ 完成判据看协议字段，不看文本
        if ev.get("code") == 3 or "finished_tasks" in data:
            done["all"] = True
        # ② 想报「打了几场」就从事件里取，别让模型猜
        if data.get("what") == "FightTimes":
            detail = data.get("details") or {}
            stats["battles"] = int(detail.get("times_finished") or 0)

    timeout = float(conf.get("timeout_min") or 40) * 60
    try:
        if ctx is not None and ctx.bridge is not None:        # ④ 先说一句
            ctx.bridge.emit({"type": "event", "source": GAME,
                             "text": "开始跑<游戏>日常，大概十几分钟"})
        result = run_json_events(
            build_cmd(conf),                                  # 自己拼命令行
            timeout=timeout,
            on_event=on_event,
            on_start=lambda pid: set_pid(GAME, pid),          # ⑤ 锁里换成真 pid
        )
        if result.timed_out:
            return f"跑了 {timeout / 60:.0f} 分钟还没结束，已停手。最后一行：{result.tail[-1] if result.tail else '无'}"
        if done["all"]:
            won = f"，刷了 {stats['battles']} 场" if stats["battles"] else ""
            return f"日常跑完了{won}。"
        return f"跑了一半就停了，最后一行：{result.tail[-1] if result.tail else '无'}"
    finally:
        release(GAME)                                        # ⑥ 只放自己的锁
```

### 6.3 别做什么

- **别把「读到了」当成「跑得一样」**：另一个 App 的配置读出来之后，字段名和枚举值往往
  要重新映射（MAA 的基建 `Mode: "Rotation"` → 核心要 `20000`）。必须比日志。
- **别用 `poll() is not None` 就退出的读法**：进程退出时管道里还压着最后几行，
  而最后那行往往就是「跑完了」—— 这就是坑 2。
- **别把「打到次数上限」当成「全部完成」**：那只是某一条任务链结束，后面还可能有别的任务。
- **别在扩展里去找宿主的日志/配置模块**：宿主进程里 `app\` 已经在 `sys.path` 上，
  只有 `services.*`（如 `game_lock`、`child_events`）能 import，`logger`/`settings` 不行。

### 6.4 提交前自检

```powershell
cd D:\Veyra\app
$env:VEYRA_TEST_TMP = Join-Path $env:TEMP 'veyra-testtmp'
& 'D:\Veyra\.python\python.exe' 'tests\run_tests.py'     # 全绿、exit 0
```

再**真跑一轮**，看她回的是「日常跑完了」而不是「跑了一半就停了」；
跑完 `data\config\game-auto.lock` 要没了（见 §五）。

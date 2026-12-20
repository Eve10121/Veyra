"""星铁（崩坏：星穹铁道）日常：调三月七小助手的 `m7a.exe`。

为什么用 `m7a.exe` 而不是 `March7th Assistant.exe`：前者是官方给脚本/AI 的入口，
**查询类命令不需要管理员权限**，运行任务时才要（会弹一次 UAC 或走「免 UAC 运行」）。
见安装目录的 `assets/agent/skills/march7th-assistant/SKILL.md`。

判定「跑完了没有」靠**退出码**，不是日志文本（2026-11-21 实测它自己写死这套语义）：
    0 成功 / 1 任务失败 / 2 参数错误 / 3 首次使用未确认 / 4 已有任务在跑 /
    5 没拿到管理员权限 / 6 被停止

另外两个坑（都不靠猜）：
- 任务输出是**人话 + 最后一行 JSON**，一轮几十分钟，文本可能有几十 KB。
  所以用 `services.child_events.run_json_events()` 边读边排空，别用 `subprocess.run`
  一把抓（管道写满会卡死，见 `app/services/child_events.py` 开头的说明）。
- 它要求「在安装目录执行」，所以 `cwd` 必须设成 `m7a_dir`。
"""

from __future__ import annotations

import json
import logging
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
_APP = HERE.parents[2] / "app"
if str(_APP) not in sys.path:
    sys.path.insert(0, str(_APP))

from services import bg_tasks  # noqa: E402
from services import chat_media  # noqa: E402
from services import game_queue  # noqa: E402
from services.child_events import run_json_events  # noqa: E402
from services.game_lock import (  # noqa: E402
    cancel_run,
    claim,
    current,
    finish_run,
    reentry_block,
    release,
    set_pid,
)

logger = logging.getLogger("ext.m7a")

GAME = "starrail"
CREATE_NO_WINDOW = 0x08000000

DEFAULTS = {
    "m7a_dir": "",
    "timeout_min": 60,
    "shot_after_run": True,
}

# 允许从这里发起的任务（ID 与 m7a.exe --list 一致）
TASK_NAMES = {
    "main": "完整运行",
    "routine": "日常",
    "daily": "每日实训",
    "power": "清体力",
    "divergent": "差分宇宙",
    "universe": "模拟宇宙",
    "currencywars": "货币战争",
    "fight": "锄大地",
    "forgottenhall": "混沌回忆",
    "purefiction": "虚构叙事",
    "apocalyptic": "末日幻影",
    "character_export": "角色面板导出",
    "game": "启动游戏",
}

# 这些一次可能跑一两个小时，要单独开关
WEEKLY = {"divergent", "universe", "currencywars", "fight", "forgottenhall", "purefiction", "apocalyptic"}

# 更新类：会**下载并替换东西**（小助手本体 / 游戏补丁 / 各组件），
# 所以单独一个开关（feat_update，默认关），而且只在 master 明确要求时跑。
UPDATE_TASKS = {
    "app_update": "更新三月七小助手",
    "game_update": "更新游戏",
    "game_pre_download": "预下载游戏",
    "universe_update": "更新模拟宇宙组件",
    "fight_update": "更新锄大地组件",
    "mobileui_update": "更新触屏模式组件",
}
TASK_NAMES.update(UPDATE_TASKS)

EXIT_TEXT = {
    0: "成功",
    1: "任务失败（它自己判定的，要看它的日志）",
    2: "参数错误",
    3: "首次使用还没在图形界面确认（打开 March7th Launcher.exe 读一下免责声明）",
    4: "已有任务在跑，这次没执行",
    5: "没拿到管理员权限（弹窗被取消，或「免 UAC 运行」没生效）",
    6: "任务被停止指令中止",
}


def _cfg(ctx) -> dict:
    conf = dict(DEFAULTS)
    if ctx is not None:
        try:
            conf.update({k: v for k, v in dict(ctx.config).items() if v is not None})
        except Exception:  # noqa: BLE001
            pass
    return conf


def _m7a_dir(conf: dict) -> str:
    return str(conf.get("m7a_dir") or "").strip()


def _missing_exe_message(conf: dict) -> str:
    """目录没填 / 填错时的统一提示，别再显示一个相对的 m7a.exe。"""
    folder = _m7a_dir(conf)
    if not folder:
        return (
            "还没填三月七小助手的安装目录：到「扩展 → m7a」把「安装目录」填上"
            "（目录里要有 m7a.exe），或者先用 m7a.top 的安装器装好。"
        )
    return (
        f"找不到 m7a.exe：{Path(folder) / 'm7a.exe'}\n"
        "检查「扩展 → m7a」里的安装目录（目录里要有 m7a.exe）。"
    )


def _exe(conf: dict) -> Path:
    folder = _m7a_dir(conf)
    return Path(folder) / "m7a.exe" if folder else Path("m7a.exe")


def _call(conf: dict, args: list[str], timeout: float = 40) -> tuple[int, str]:
    """跑一次短命令（--status / --control 这类），返回 (退出码, 输出)。"""
    exe = _exe(conf)
    if not exe.is_file():
        return -1, _missing_exe_message(conf)
    try:
        proc = subprocess.run(
            [str(exe), *args],
            cwd=str(exe.parent),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=timeout,
            creationflags=CREATE_NO_WINDOW,
        )
    except FileNotFoundError:
        return -1, f"找不到 m7a.exe：{exe}"
    except subprocess.TimeoutExpired:
        return -2, f"m7a.exe {' '.join(args)} 超过 {timeout:.0f} 秒没返回"
    except Exception as exc:  # noqa: BLE001
        return -3, f"调用 m7a.exe 失败：{exc}"
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def _status_json(conf: dict) -> dict:
    code, out = _call(conf, ["--status"])
    if code != 0:
        return {}
    start = out.find("{")
    if start < 0:
        return {}
    try:
        data = json.loads(out[start:])
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _runs_dir(conf: dict) -> Path:
    root = _exe(conf).parent
    newer = root / "userdata" / "logs" / "runs"
    if newer.is_dir():
        return newer
    return root / "logs" / "runs"


def _newest_run(conf: dict, since: float) -> dict:
    """取这一轮产生的最新的运行记录（logs\\runs\\<编号>.json）。"""
    folder = _runs_dir(conf)
    if not folder.is_dir():
        return {}
    best: tuple[float, Path] | None = None
    for path in folder.glob("*.json"):
        try:
            mtime = path.stat().st_mtime
        except OSError:
            continue
        if mtime + 2 < since:  # 允许一点时钟误差；只认这一轮写的
            continue
        if best is None or mtime > best[0]:
            best = (mtime, path)
    if best is None:
        return {}
    try:
        data = json.loads(best[1].read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


_PANEL_STAT_PREF = ("攻击", "生命", "防御", "速度", "暴击率", "暴击伤害", "击破", "效果命中", "效果抵抗", "能量")


def _panel_path(conf: dict) -> Path:
    root = _exe(conf).parent
    newer = root / "userdata" / "exports" / "characters.json"
    if newer.is_file() or newer.with_name("characters.partial.json").is_file():
        return newer
    return root / "characters.json"


def _load_panel(conf: dict) -> tuple[dict, str]:
    """读小助手导出的角色面板。返回 (数据, 错误话)。"""
    path = _panel_path(conf)
    partial = path.with_name("characters.partial.json")
    if not path.is_file():
        tail = "（目录里有一份 characters.partial.json，可能是上次没导完的）" if partial.is_file() else ""
        return {}, (
            f"还没有角色面板：{path} 不存在{tail}。\n"
            "先跑一次导出（任务 character_export；后台模式 57 个角色约 13 分钟，"
            "要 UAC、游戏得开着，只支持简体中文客户端），导完再让我看。"
        )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return {}, f"角色面板读不了（{path}）：{exc}"
    if not isinstance(data, dict):
        return {}, "角色面板格式看不懂：顶层不是对象。"
    return data, ""


def _lc_text(value) -> str:
    """光锥：{name, superimposition, ...} → 「名字（叠 N）」。"""
    if isinstance(value, dict):
        name = str(value.get("name") or "")
        sup = value.get("superimposition")
        if name and sup not in (None, ""):
            return f"{name}（叠 {sup}）"
        return name or str(value.get("id") or "")
    return str(value or "")


def _relic_text(value) -> str:
    """遗器：{sets, pieces} 或裸 sets → 「A×4 + B×2」。"""
    sets = value.get("sets") if isinstance(value, dict) else value
    counts: dict[str, int] = {}
    if isinstance(sets, dict):
        for name, count in sets.items():
            try:
                counts[str(name)] = int(count)
            except (TypeError, ValueError):
                counts[str(name)] = 0
    elif isinstance(sets, (list, tuple)):
        for item in sets:
            if isinstance(item, dict):
                name = str(item.get("name") or item.get("set") or "")
                try:
                    count = int(item.get("count") or item.get("pieces") or 0)
                except (TypeError, ValueError):
                    count = 0
            else:
                name, count = str(item), 1
            if name:
                counts[name] = counts.get(name, 0) + max(count, 1)
    if not counts:
        return ""
    ordered = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))[:4]
    return " + ".join(f"{name}×{count}" if count else name for name, count in ordered)


_STAT_LABELS = {
    "hp": "生命",
    "atk": "攻击",
    "def": "防御",
    "spd": "速度",
    "crit_rate": "暴击",
    "crit_dmg": "暴伤",
    "break_effect": "击破",
    "energy_regen": "充能",
    "effect_hit_rate": "命中",
    "effect_res": "抵抗",
    "outgoing_healing": "治疗",
    "elation": "欢愉",
}
_DMG_LABELS = {
    "physical_dmg": "物理伤",
    "fire_dmg": "火伤",
    "ice_dmg": "冰伤",
    "lightning_dmg": "雷伤",
    "wind_dmg": "风伤",
    "quantum_dmg": "量子伤",
    "imaginary_dmg": "虚数伤",
}


def _stat_text(value) -> str:
    """面板属性。

    真实形状（2026-11-21 第一次导出后确认）是**嵌套**的：
        {"base": {"hp": {"total": 8189, …}, "atk": {…}, "def": {…}, "spd": {…}},
         "advanced": {"crit_rate": 53.8, "crit_dmg": 224.0, …},
         "damage": {"quantum_dmg": 63.2, …}, "other": {}}
    百分数按游戏显示值存（53.8 就是 53.8%）。老式扁平 dict / list 也顺手兼容。
    """
    if not isinstance(value, dict):
        return _stat_flat(value)

    parts: list[str] = []
    base = value.get("base")
    if isinstance(base, dict):
        bits = []
        for key in ("hp", "atk", "def", "spd"):
            node = base.get(key)
            total = node.get("total") if isinstance(node, dict) else node
            if total not in (None, ""):
                bits.append(f"{_STAT_LABELS.get(key, key)} {total}")
        if bits:
            parts.append(" / ".join(bits))
    advanced = value.get("advanced")
    if isinstance(advanced, dict):
        bits = []
        for key in ("crit_rate", "crit_dmg", "break_effect", "energy_regen", "effect_hit_rate"):
            number = advanced.get(key)
            if number not in (None, "", 0, 0.0):
                bits.append(f"{_STAT_LABELS.get(key, key)} {number}%")
        if bits:
            parts.append(" / ".join(bits))
    damage = value.get("damage")
    if isinstance(damage, dict):
        bits = [
            f"{_DMG_LABELS[key]} {number}%"
            for key, number in damage.items()
            if key in _DMG_LABELS and number not in (None, "", 0, 0.0)
        ]
        if bits:
            parts.append(" / ".join(bits[:3]))
    return " ｜ ".join(parts)


def _stat_flat(value) -> str:
    """兼容老式扁平形状：{"攻击": 3200} 或 [{"name": …, "value": …}]。"""
    if isinstance(value, dict):
        items = [(str(k), v) for k, v in value.items()]
    elif isinstance(value, (list, tuple)):
        items = [
            (str(item.get("name")), item.get("value"))
            for item in value
            if isinstance(item, dict) and item.get("name")
        ]
    else:
        return ""
    if not items:
        return ""
    return " / ".join(f"{k} {v}" for k, v in items[:6])


def _failed_names(value) -> list[str]:
    """`failed` 真实形状是 [{"name": "黄泉", "path": "虚无"}]，也可能只是字符串，都兜住。"""
    names: list[str] = []
    if not isinstance(value, (list, tuple)):
        return names
    for item in value:
        if isinstance(item, dict):
            name = item.get("name") or item.get("path")
            if name:
                names.append(str(name))
        elif item not in (None, ""):
            names.append(str(item))
    return names


def _char_line(item: dict) -> str:
    name = str(item.get("name") or "?")
    tags = [b for b in (str(item.get("path") or ""), str(item.get("element") or "")) if b]
    head = name + (f"（{'/'.join(tags)}）" if tags else "")
    extra = []
    if item.get("level") not in (None, ""):
        extra.append(f"{item.get('level')}级")
    if item.get("eidolon") not in (None, ""):
        extra.append(f"E{item.get('eidolon')}")
    if extra:
        head += " " + " ".join(extra)
    parts = [head]
    cone = _lc_text(item.get("light_cone"))
    if cone:
        parts.append("光锥 " + cone)
    relics = _relic_text(item.get("relics"))
    if relics:
        parts.append("遗器 " + relics)
    stats = _stat_text(item.get("stats"))
    if stats:
        parts.append(stats)
    warns = item.get("warnings")
    if isinstance(warns, (list, tuple)) and warns:
        parts.append("⚠️ " + "；".join(str(w) for w in list(warns)[:2]))
    return " | ".join(parts)


def m7a_panel(query: str = "", min_level: str = "", limit: str = "", ctx=None) -> str:
    """读账号角色面板（characters.json），按条件筛选后给精简摘要。

    为什么不在提示词里直接塞原文：57 个角色约 285 KB，整份进上下文会挤掉别的。
    """
    conf = _cfg(ctx)
    data, err = _load_panel(conf)
    if err:
        return err
    chars = data.get("characters")
    if not isinstance(chars, list):
        return "角色面板格式看不懂：没有 characters 数组。"

    lines: list[str] = []
    exported = data.get("exported_at") or "?"
    complete = data.get("complete")
    head = f"面板：{exported} 导出，{len(chars)} 个角色"
    if complete is not None:
        head += f"（complete={complete}）"
    lines.append(head)
    failed = _failed_names(data.get("failed"))
    if failed:
        shown = "、".join(failed[:10])
        lines.append(f"没导全（{len(failed)} 个）：{shown}" + ("…" if len(failed) > 10 else ""))

    words = [w.strip() for w in str(query or "").replace("，", ",").split(",") if w.strip()]
    want_level = 0
    raw_level = str(min_level or "").strip()
    if raw_level:
        try:
            want_level = int(float(raw_level))
        except ValueError:
            lines.append(f"（min_level 看不懂：{min_level!r}，按 0 处理）")

    def level_of(item: dict) -> int:
        try:
            return int(float(item.get("level") or 0))
        except (TypeError, ValueError):
            return 0

    def haystack(item: dict) -> str:
        return " ".join(
            [
                str(item.get("name") or ""),
                str(item.get("path") or ""),
                str(item.get("element") or ""),
                _lc_text(item.get("light_cone")),
            ]
        ).lower()

    picked: list[dict] = []
    for item in chars:
        if not isinstance(item, dict):
            continue
        if level_of(item) < want_level:
            continue
        if words and not all(word.lower() in haystack(item) for word in words):
            continue
        picked.append(item)

    if not words and not want_level:
        paths: dict[str, int] = {}
        elements: dict[str, int] = {}
        maxed = 0
        for item in picked:
            paths[str(item.get("path") or "?")] = paths.get(str(item.get("path") or "?"), 0) + 1
            elements[str(item.get("element") or "?")] = elements.get(str(item.get("element") or "?"), 0) + 1
            if level_of(item) >= 80:
                maxed += 1
        if paths:
            lines.append("命途：" + "、".join(f"{k}{v}" for k, v in sorted(paths.items(), key=lambda kv: (-kv[1], kv[0]))))
        if elements:
            lines.append("属性：" + "、".join(f"{k}{v}" for k, v in sorted(elements.items(), key=lambda kv: (-kv[1], kv[0]))))
        lines.append(f"80 级及以上：{maxed} 个")

    if not picked:
        lines.append("按这个条件没筛到角色。")
        return "\n".join(lines)

    try:
        cap = max(1, min(40, int(float(limit)))) if str(limit or "").strip() else 12
    except ValueError:
        cap = 12
    for item in picked[:cap]:
        line = _char_line(item)
        if line:
            lines.append("- " + line)
    if len(picked) > cap:
        lines.append(f"（还有 {len(picked) - cap} 个没列；收窄条件或把 limit 调大）")
    if not words and not want_level:
        lines.append("要看具体某个：带 query（角色名 / 命途 / 属性 / 光锥名，逗号取交集）或 min_level。")
    lines.append(
        "面板里没有的：背包未装备的遗器、单件遗器名字、行迹额外能力；主角和三月七只有当前命途 —— 需要就问 master，别猜。"
    )
    return "\n".join(lines)


# —— config.yaml 读写（2026-11-21）——
# 它图形界面那些二级页（体力/日常/货币战争/差分宇宙/锄大地/程序/游戏连接/…）背后
# 就是 config.yaml 的 391 个键，而且每个键在文件里都带中文注释 ——
# **那份注释就是"代码 ↔ 中文"的映射**，直接读在用文件即可，不用另外维护表。
# 这里坚持**按行**读写：工作区没有 PyYAML，也不该有（yaml 一 round-trip 注释全丢）。

_CONFIG_BLOCK_WRITE = (
    "path",
    "exe",
    "token",
    "cookie",
    "account",
    "password",
    "secret",
    "timestamp",
    "port",
    "_url",
    "driver",
    "api_key",
    "cdk",
    "mirror",
    # 「会让它自己动起来」的键：定时、开机自启、完成后关机/循环。
    # 这些不该由她改（2026-11-21 用户确认），一律拒绝，哪怕开关开着。
    "scheduled_",
    "autostart_",
    "after_finish",
)

_CONFIG_LINE_RE = re.compile(r"^(?P<indent>[ ]*)(?P<key>[^#:][^:]*?):(?P<rest>.*)$")


def _config_path(conf: dict) -> Path:
    root = _exe(conf).parent
    newer = root / "userdata" / "config.yaml"
    if newer.is_file():
        return newer
    return root / "config.yaml"


def _split_value_comment(rest: str) -> tuple[str, str]:
    """把 `值 # 注释` 拆开；注释保留 `#`（拼回去时原样用）。"""
    text = rest or ""
    at = text.find(" #")
    if at < 0:
        return text.strip(), ""
    return text[:at].strip(), " " + text[at + 1:].strip()


def _comment_note(comment: str) -> str:
    """给人看的时候去掉行首的 `#`。"""
    return (comment or "").strip().lstrip("#").strip()


def _read_config(conf: dict) -> tuple[list[dict], str]:
    """按行解析 config.yaml，保留注释/缩进。返回 (条目, 错误话)。"""
    path = _config_path(conf)
    if not path.is_file():
        return [], f"找不到配置文件：{path}（打开一次小助手的图形界面就会生成）"
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as exc:
        return [], f"配置文件读不了：{exc}"

    entries: list[dict] = []
    parent = ""
    pending: list[str] = []
    for index, raw in enumerate(lines):
        stripped = raw.strip()
        if not stripped:
            pending = []
            continue
        if stripped.startswith("#"):
            text = stripped.lstrip("#").strip()
            if text:
                pending.append(text)
                pending = pending[-2:]  # 只留最近两行，别把整段注释都当成一项的说明
            continue
        if stripped.startswith("- "):
            continue  # 块列表的项（如 - https://…），不是键
        match = _CONFIG_LINE_RE.match(raw)
        if not match:
            pending = []
            continue
        indent = len(match.group("indent"))
        key = match.group("key").strip()
        value, comment = _split_value_comment(match.group("rest"))
        if indent == 0:
            parent = key
            path_key = key
        else:
            path_key = f"{parent}.{key}"
        if value == "":
            kind = "parent"
        elif value.startswith("[") or value.startswith("{"):
            kind = "collection"
        else:
            kind = "scalar"
        entries.append(
            {
                "path": path_key,
                "key": key,
                "value": value,
                # 行内注释最准（就是这条键自己的说明）；没有才用紧贴上面的注释行
                "comment": comment or " ".join(pending),
                "indent": indent,
                "line": index,
                "kind": kind,
            }
        )
        pending = []
    return entries, ""


def m7a_config(query: str = "", limit: str = "", ctx=None) -> str:
    """查/搜小助手的 config.yaml（键 ↔ 中文说明）。不填 query 给各段统计。"""
    conf = _cfg(ctx)
    entries, err = _read_config(conf)
    if err:
        return err
    try:
        cap = max(1, min(80, int(float(limit)))) if str(limit or "").strip() else 25
    except ValueError:
        cap = 25

    words = [w.strip().lower() for w in str(query or "").replace("，", ",").split(",") if w.strip()]
    if not words:
        # 概览：按键名前缀分组（它的图形界面分组在代码里，配置文件里没有段落标记，
        # 所以这里只做"前缀 + 样本"，别假装知道 UI 的分页结构）
        groups: dict[str, list[dict]] = {}
        for entry in entries:
            if entry["kind"] == "parent":
                continue
            prefix = entry["key"].split("_")[0].lower() or "other"
            groups.setdefault(prefix, []).append(entry)
        lines = [
            f"config.yaml 共 {len(entries)} 个键（每个键的说明就是它自己的中文注释；"
            "改了要等下一轮任务才生效）"
        ]
        ordered = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        for prefix, items in ordered[:24]:
            sample = items[0]
            note = _comment_note(sample["comment"])[:28]
            lines.append(f"- {prefix}_*：{len(items)} 项（例 {sample['key']}={sample['value'] or '(块)'}  {note}）")
        if len(ordered) > 24:
            lines.append(f"（还有 {len(ordered) - 24} 组）")
        lines.append("查具体项：带 query（键名或中文关键词，逗号取交集），例如 query=体力 / query=instance_type。")
        return "\n".join(lines)

    hits = [
        entry
        for entry in entries
        if all(word in (entry["path"] + " " + entry["comment"]).lower() for word in words)
    ]
    if not hits:
        return f"没搜到「{query}」。换个词试试（键名或中文关键词）。"
    lines = [f"命中 {len(hits)} 项（共 {len(entries)}），改一项用 m7a_set："]
    for entry in hits[:cap]:
        note = _comment_note(entry["comment"])[:80]
        shown = entry["value"] or ("(块)" if entry["kind"] == "parent" else "(空)")
        lines.append(f"- {entry['path']} = {shown}" + (f"   # {note}" if note else ""))
    if len(hits) > cap:
        lines.append(f"（还有 {len(hits) - cap} 项，收窄 query 或调 limit）")
    return "\n".join(lines)


def m7a_set(key: str = "", value: str = "", ctx=None) -> str:
    """改 config.yaml 里的**一个**标量（或子键），保留注释/缩进，改前备份、改后回读校验。"""
    conf = _cfg(ctx)
    target = str(key or "").strip()
    new_value = str(value or "").strip()
    if not target:
        return "要改哪个键？键名可以用 m7a_config 搜。"
    if not new_value:
        return "要改成什么值？给我 value。"
    lowered = target.lower()
    if any(word in lowered for word in _CONFIG_BLOCK_WRITE):
        return (
            f"「{target}」涉及路径 / 账号 / 令牌 / 端口 / 时间戳，"
            "或者是定时 / 自启 / 完成后动作这类「会让它自己动起来」的键 —— 我不改。"
            "这类请在小助手的图形界面里改。"
        )
    if not conf.get("feat_config_write", False):
        return (
            "改配置这个能力默认关着（它会动小助手的设置）。\n"
            "要让我改，先在「游戏」面板里打开「允许她改配置文件」，再说要改哪一项。"
        )
    active = _status_json(conf).get("active_run")
    if isinstance(active, dict) and active:
        return "小助手正在跑任务，改了也不会立刻生效；等这轮结束再改。"

    entries, err = _read_config(conf)
    if err:
        return err
    hits = [entry for entry in entries if entry["path"] == target]
    if not hits:
        hits = [entry for entry in entries if entry["key"] == target and entry["indent"] == 0]
    if not hits:
        return f"没找到配置项「{target}」。用 m7a_config 搜一下键名。"
    if len(hits) > 1:
        return f"「{target}」有 {len(hits)} 处，说不准改哪个；请写完整路径（父键.子键）。"
    entry = hits[0]
    if entry["kind"] == "collection":
        return (
            f"「{entry['path']}」是列表 / 字典（{entry['value'] or '块'}），"
            "按行改会把它写坏 —— 这一项请在小助手的图形界面里改。"
        )
    if entry["kind"] == "parent":
        return f"「{entry['path']}」是个块，要改它的子项，例如 {entry['path']}.子键。"

    path = _config_path(conf)
    raw = path.read_text(encoding="utf-8", errors="replace")
    lines = raw.splitlines()
    old_line = lines[entry["line"]]
    indent = old_line[: len(old_line) - len(old_line.lstrip(" "))]
    _, comment = _split_value_comment(old_line.split(":", 1)[1])
    body = new_value
    if entry["value"].startswith('"') and entry["value"].endswith('"'):
        body = f'"{new_value}"'
    elif entry["value"].startswith("'") and entry["value"].endswith("'"):
        body = f"'{new_value}'"
    lines[entry["line"]] = f"{indent}{entry['key']}: {body}{comment}"

    backup = path.with_name(f"config.yaml.bak-veyra-{time.strftime('%Y%m%d-%H%M%S')}")
    try:
        backup.write_text(raw, encoding="utf-8")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError as exc:
        return f"写不进去：{exc}（备份：{backup.name}）"

    after, err2 = _read_config(conf)
    check = next((item for item in after if item["path"] == entry["path"]), None)
    if err2 or check is None or check["value"] != body:
        return (
            f"写完了但回读对不上：原来「{entry['value']}」，期望「{body}」，"
            f"现在读到「{(check or {}).get('value')}」。备份在 {backup.name}，要我回滚吗？"
        )
    return (
        f"改好了：{entry['path']}  {entry['value'] or '(空)'} → {body}"
        f"\n（注释保留；备份 {backup.name}；正在跑的任务不读新值，下一轮生效）"
    )


def _capture_live_shot() -> bytes:
    """m7a 自己没留截图时，优先截星铁主窗口（PrintWindow），找不到再兜底截当前桌面。"""
    if os.name != "nt":
        return b""
    try:
        from services import cua_win32, game_queue

        engine = cua_win32.CuaEngine()
        pids = [
            pid
            for pid, name, _ in game_queue._list_running_processes()
            if pid > 0 and name.lower() == "starrail.exe"
        ]
        if pids:
            win_shot = engine.screenshot_process_window(pids, max_width=1280, max_height=720)
            if win_shot and not win_shot.get("dark"):
                wpng = win_shot.get("png")
                if isinstance(wpng, (bytes, bytearray)) and wpng:
                    return bytes(wpng)

        shot = engine.screenshot(max_width=1280, max_height=720, show_cursor=False)
        if shot.get("dark"):
            return b""
        png = shot.get("png")
        return bytes(png) if isinstance(png, (bytes, bytearray)) and png else b""
    except Exception:  # noqa: BLE001 - 截图失败绝不影响主流程
        logger.debug("星铁兜底窗口/桌面截图失败", exc_info=True)
        return b""


def _share_shot(ctx, conf: dict, record: dict) -> str:
    """把失败/成功时的游戏截图发到聊天里：优先用它自己存的，没有就兜底截当前屏幕。"""
    if ctx is None or not conf.get("shot_after_run", True):
        return ""
    bridge = getattr(ctx, "bridge", None)
    if bridge is None:
        return ""
    data = b""
    shot = str(record.get("screenshot") or "").strip()
    if shot:
        path = Path(shot)
        if not path.is_absolute():
            path = _exe(conf).parent / path
        try:
            data = path.read_bytes()
        except OSError:
            logger.debug("截图读不到：%s", path, exc_info=True)
    if not data:
        data = _capture_live_shot()
    if not data:
        return ""
    mime = "image/jpeg" if data[:2] == b"\xff\xd8" else "image/png"
    try:
        ref = chat_media.save(data, mime)
        url = chat_media.url(ref)
    except Exception:  # noqa: BLE001
        logger.debug("截图存不进去", exc_info=True)
        return ""
    capture = getattr(ctx, "_bg_capture", None)
    if isinstance(capture, list):
        # 后台任务：截图随最终摘要一起由 bg_tasks 主动播报并挂进会话
        capture.append(bytes(data))
        return url
    try:
        bridge.emit({"type": "image", "url": url})
    except Exception:  # noqa: BLE001
        pass
    try:  # 记进这一轮，重进软件还能在历史里看到
        media = getattr(bridge, "_turn_media", None)
        if isinstance(media, list):
            media.append(ref)
    except Exception:  # noqa: BLE001
        pass
    return url


def _finished_at(record: dict) -> str:
    for key in ("finished_at", "ended_at", "end_time", "finished"):
        value = record.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def m7a_status(ctx=None) -> str:
    """查三月七小助手能不能用（不需要管理员权限）。"""
    conf = _cfg(ctx)
    exe = _exe(conf)
    if not exe.is_file():
        return _missing_exe_message(conf)
    data = _status_json(conf)
    if not data:
        code, out = _call(conf, ["--status"])
        return f"读不到状态（退出码 {code}）：\n{out[:600]}"

    lines = [
        f"三月七小助手 {data.get('version') or '?'}（{data.get('install_dir') or '?'}）",
    ]
    if not data.get("first_run_completed"):
        lines.append("⚠️ 首次使用还没确认：打开 March7th Launcher.exe 读一下免责声明，之后才能跑任务。")
    elevation = str(data.get("elevation") or "?")
    hint = {"uac": "跑任务会弹一次 UAC，需要有人在电脑前点「是」",
            "task": "已开「免 UAC 运行」，跑任务不弹窗",
            "admin": "当前已有管理员权限，不弹窗"}.get(elevation, "")
    lines.append(f"提权方式：{elevation}" + (f"（{hint}）" if hint else ""))

    if data.get("cloud_game_enable"):
        lines.append("用的是云·星穹铁道（cloud_game_enable=true）")
    else:
        game_ok = data.get("game_path_exists")
        lines.append(f"游戏路径：{data.get('game_path') or '?'} —— " + ("在" if game_ok else "不在，先在图形界面里设一下"))

    active = data.get("active_run")
    if isinstance(active, dict) and active:
        lines.append(
            "正在跑：{0}（运行编号 {1}）".format(active.get("task") or "?", active.get("run_id") or "?")
        )
    else:
        lines.append("现在没有在跑的任务")

    lock = current()
    if lock:
        holder = str(lock.get("game") or "")
        if holder and holder != GAME:
            lines.append(f"注意：另一个游戏脚本正占着锁（{holder}），这时跑不了。")

    recent = data.get("recent_runs") or []
    if isinstance(recent, list) and recent:
        lines.append("最近几次：")
        for row in recent[:5]:
            if not isinstance(row, dict):
                continue
            status = row.get("status") or row.get("result") or "?"
            lines.append(
                f"- {row.get('started_at') or row.get('start_time') or '?'} "
                f"{row.get('task') or '?'} → {status}"
            )
    return "\n".join(lines)


def _check_tasks(conf: dict, wanted: list[str]) -> str:
    """任务 + 开关校验（纯函数，方便单测）。

    返回空串 = 可以跑；否则是要原样交给模型的那句话。
    注意更新类**不看** feat_daily：关掉日常不代表不许更新。
    """
    unknown = [item for item in wanted if item not in TASK_NAMES]
    if unknown:
        return (
            "不认识这些任务：" + "、".join(unknown) + "。\n可选："
            + "、".join(f"{key}（{name}）" for key, name in TASK_NAMES.items())
        )
    updates = [item for item in wanted if item in UPDATE_TASKS]
    if updates:
        if not conf.get("feat_update", False):
            return (
                "这些是更新类操作：" + "、".join(UPDATE_TASKS[item] for item in updates) + "。\n"
                "它会下载并替换文件（更新小助手本体可能改变它的命令行行为），"
                "所以要你先确认：在「游戏」面板里打开「允许做更新类操作」再让我跑。"
            )
    elif not conf.get("feat_daily", True):
        return "星铁日常被你在「游戏」面板里关掉了；要跑先打开「允许跑星铁日常」。"

    weekly = [item for item in wanted if item in WEEKLY]
    if weekly and not conf.get("feat_weekly", False):
        return (
            "这些是周常：" + "、".join(weekly) + "。一次可能跑一两个小时，"
            "先在「游戏」面板里打开「允许跑周常」。"
        )
    return ""


_STEP_LABELS = {
    "redemption": "兑换码",
    "relic_cleanup": "遗器清理",
    "build_target": "培养目标",
    "support": "支援查询",
    "activity": "活动",
    "power": "清体力",
    "reward": "领奖励",
    "daily": "每日实训",
    "universe": "模拟宇宙",
    "divergent": "差分宇宙",
    "currencywars": "货币战争",
    "fight": "锄大地",
    "forgottenhall": "混沌回忆",
    "purefiction": "虚构叙事",
    "apocalyptic": "末日幻影",
}


def _record_steps_note(record: dict) -> str:
    """把 M7A 运行记录里的 steps 和 frames 提炼成可读的步骤成败与真实报错。"""
    if not isinstance(record, dict):
        return ""
    frame_errors: dict[str, str] = {}
    for item in record.get("frames") or []:
        if not isinstance(item, dict):
            continue
        step = str(item.get("step") or "").strip()
        err = str(item.get("error") or "").strip()
        if step and err and step not in frame_errors:
            frame_errors[step] = err

    succeeded: list[str] = []
    failed: list[str] = []
    for item in record.get("steps") or []:
        if not isinstance(item, dict):
            continue
        sid = str(item.get("id") or "").strip()
        st = str(item.get("status") or "").strip().lower()
        if not sid or st == "skipped":
            continue
        label = _STEP_LABELS.get(sid, TASK_NAMES.get(sid, sid))
        if st == "success":
            succeeded.append(label)
        elif st in ("failed", "error"):
            err = frame_errors.pop(sid, "")
            failed.append(f"{label}（{err}）" if err else label)

    for sid, err in frame_errors.items():
        label = _STEP_LABELS.get(sid, TASK_NAMES.get(sid, sid))
        failed.append(f"{label}（{err}）")

    parts: list[str] = []
    if succeeded:
        parts.append("已完成步骤：" + "、".join(succeeded))
    if failed:
        parts.append("失败步骤：" + "、".join(failed))
    return "；".join(parts)


_LONG_RUN_SECONDS = 30.0
_COMPLETED_STATUS_WORDS = (
    "success",
    "succeed",
    "complet",
    "done",
    "ok",
    "finish",
    "pass",
    "完成",
    "成功",
)
_FAILED_STATUS_WORDS = (
    "fail",
    "error",
    "exception",
    "stop",
    "cancel",
    "abort",
    "interrupt",
    "timeout",
    "失败",
    "异常",
    "停止",
    "中止",
    "取消",
    "超时",
)


def _record_marks_completed(record: dict) -> bool:
    """`m7a.exe` 的运行记录是否明确标记核心任务已完成。"""
    if not isinstance(record, dict):
        return False
    raw = record.get("status")
    if raw is None:
        return False
    text = str(raw).strip().lower()
    if not text:
        return False
    if any(word in text for word in _FAILED_STATUS_WORDS):
        return False
    return any(word in text for word in _COMPLETED_STATUS_WORDS)


def _anti_retry_note() -> str:
    return "（不要自动重试或改走游戏队列，请直接把以上步骤结果告诉用户，由用户决定是否重跑。）"


def m7a_daily(tasks: str = "", ctx=None, sync: bool = False) -> str:
    """跑星铁日常（走 m7a.exe，按退出码判定成败）。

    交互聊天场景（ctx 带 bridge 且未传 sync=True）会把真正执行交给后台任务，
    同步入口完成全部前置校验并立即返回；单测/非交互场景仍走原同步路径。
    """
    conf = _cfg(ctx)
    # 同回合硬拦截：本回合已经真实跑过一次星铁日常，绝不再拉起第二次进程
    blocked = reentry_block(GAME, "m7a_daily")
    if blocked:
        return blocked
    exe = _exe(conf)
    if not exe.is_file():
        return _missing_exe_message(conf)

    wanted = [item.strip() for item in str(tasks or "").split(",") if item.strip()] or ["main"]
    problem = _check_tasks(conf, wanted)
    if problem:
        return problem
    updates = [item for item in wanted if item in UPDATE_TASKS]

    # 先看状态：首次没确认、或设备/游戏路径有问题，早点给一句人话
    status = _status_json(conf)
    if status:
        if not status.get("first_run_completed"):
            return "三月七小助手还没完成首次确认：打开 March7th Launcher.exe 读一下免责声明再说。"
        if not status.get("cloud_game_enable") and not status.get("game_path_exists"):
            return (
                "游戏路径不对（config.yaml 的 game_path 指向不存在的位置）："
                f"{status.get('game_path') or '?'}。先在它的图形界面里设一下。"
            )
        active = status.get("active_run")
        if isinstance(active, dict) and active:
            return "它自己已经有一轮在跑了（运行编号 {}），等它结束或先说「停」。".format(
                active.get("run_id") or "?"
            )

    ok, why = claim(GAME, "m7a_daily")
    if not ok:
        return why

    timeout_min = float(conf.get("timeout_min") or 60)
    if updates:
        # 更新要下载/替换文件（游戏补丁可能有几个 G），别套用日常那 60 分钟
        timeout_min = max(timeout_min, 120.0)
    timeout = timeout_min * 60
    names = "、".join(TASK_NAMES.get(item, item) for item in wanted)
    elevation = str(status.get("elevation") or "")
    warn = "（会弹一次 UAC，需要点「是」）" if elevation == "uac" else ""
    kind = "（更新类，可能要下载较大的文件）" if updates else ""
    bridge = getattr(ctx, "bridge", None)

    def _worker(run_ctx, update_stage=None):
        def _record_external(
            ok: bool, text: str, exit_code: int, error: str = "", tail_logs=None
        ) -> None:
            """对话独立触发时回写管家（队列内部调用跳过，队列自己会写）。"""
            if game_queue.in_queue_call():
                return
            try:
                game_queue.record_external_run(
                    "m7a",
                    ok=ok,
                    summary=text,
                    started_at=datetime.fromtimestamp(started),
                    finished_at=datetime.now(),
                    duration_s=max(0.0, time.time() - started),
                    exit_code=exit_code,
                    tail_logs=tail_logs or [],
                    error=error,
                )
            except Exception:  # noqa: BLE001 - 回写失败不能影响日常结果
                logger.debug("M7A 外部运行回写失败", exc_info=True)

        try:
            if bridge is not None:
                try:
                    bridge.emit(
                        {
                            "type": "event",
                            "source": "m7a",
                            "text": f"开始跑星铁：{names}{kind}{warn}，跑完我把结果告诉你",
                        }
                    )
                except Exception:  # noqa: BLE001
                    pass
            if callable(update_stage):
                update_stage("正在运行 m7a.exe…")
            if bg_tasks.current_stopped():
                cancel_run(GAME)
                return {"text": "", "ok": False}
            started = time.time()
            record: dict = {}

            def on_event(ev: dict) -> None:
                # 它的最后一行是「完整运行记录」；把带 status / run_id 的那条记下来
                if "status" in ev or "run_id" in ev:
                    record.clear()
                    record.update(ev)

            result = run_json_events(
                [str(exe), *wanted, "--after-finish", "None", "--non-interactive", "--json"],
                timeout=timeout,
                on_event=on_event,
                on_start=lambda pid: set_pid(GAME, pid),
                cwd=str(exe.parent),
                tail_lines=200,
            )
            elapsed_s = max(0.0, time.time() - started)
            minutes = elapsed_s / 60

            if bg_tasks.current_stopped():
                cancel_run(GAME)
                return {"text": "", "ok": False}
            if result.timed_out:
                _call(conf, ["--control", "current", "stop"], timeout=30)
                timeout_note = (
                    f"等了 {minutes:.0f} 分钟还没结束，已经让它停手（--control current stop）。"
                    f"\n想跑更久就把「单次最长等待」调大（这次用的是 {timeout_min:.0f} 分钟"
                    + ("，更新类下限 120 分钟）" if updates else "）")
                )
                finish_run(
                    GAME,
                    exit_code=result.returncode if result.returncode is not None else -1,
                    summary=timeout_note,
                    elapsed_s=elapsed_s,
                    status="timeout",
                    tool="m7a_daily",
                )
                _record_external(
                    False,
                    timeout_note,
                    result.returncode if result.returncode is not None else -1,
                    "timeout",
                    result.tail,
                )
                return {"text": timeout_note, "ok": False}

            if not record:
                record = _newest_run(conf, started)
            record_status = str(record.get("status") or "").strip()
            record_completed = _record_marks_completed(record)
            shot = _share_shot(run_ctx, conf, record)
            shot_note = "\n（截图已经发到聊天里了）" if shot else ""

            code = result.returncode
            what = EXIT_TEXT.get(code, f"未知退出码 {code}")
            if code == 0:
                done = record.get("task") or names
                status_note = ""
                if record_status and not record_completed:
                    status_note = (
                        f"\n它的运行记录状态：{record_status}（与退出码 0 不一致，请一并告诉用户）。"
                    )
                text = (
                    f"星铁日常跑完了，用时 {minutes:.1f} 分钟（退出码 0）。任务：{done}。"
                    + status_note
                    + (f"\n它的记录：{_finished_at(record)}" if _finished_at(record) else "")
                    + shot_note
                )
                finish_run(
                    GAME,
                    exit_code=0,
                    summary=text,
                    elapsed_s=elapsed_s,
                    status=record_status or "success",
                    tool="m7a_daily",
                )
                _record_external(True, text, 0, "", result.tail)
                return {"text": text, "ok": True}

            detail = str(record.get("error") or record.get("reason") or "").strip()
            steps_note = _record_steps_note(record)
            tail = result.tail[-3:] if result.tail else []
            if record_completed:
                # 退出码非 0，但运行记录明确标记核心任务已完成（多半是收尾/非致命警告）
                head = (
                    f"星铁日常核心任务已经跑完，但进程退出码非 0"
                    f"（退出码 {code}：{what}，运行记录状态：{record_status}），"
                    f"用时 {minutes:.1f} 分钟。"
                )
                status_line = (
                    f"\n它的运行记录状态：{record_status}（与退出码 {code} 不一致，"
                    "可能只是收尾或非致命警告导致，别把它笼统说成任务失败）。"
                )
            else:
                head = f"没跑成（退出码 {code}：{what}），用时 {minutes:.1f} 分钟。"
                status_line = (
                    f"\n它的运行记录状态：{record_status}。" if record_status else ""
                )
            text = (
                head
                + status_line
                + (f"\n它给的原因：{detail}" if detail else "")
                + (f"\n步骤结果：{steps_note}" if steps_note else "")
                + (f"\n最后几行：{' / '.join(item.strip() for item in tail if item.strip())[:300]}" if tail else "")
                + shot_note
            )
            # 真跑起来了（超过数十秒，或已有步骤结果）时，明确禁止模型自动重试/绕道队列
            if elapsed_s >= _LONG_RUN_SECONDS or steps_note or record_completed:
                text += "\n" + _anti_retry_note()
            finish_run(
                GAME,
                exit_code=code,
                summary=text,
                elapsed_s=elapsed_s,
                status=record_status or ("completed" if record_completed else "failed"),
                tool="m7a_daily",
            )
            _record_external(False, text, code, detail or f"exit_code_{code}", result.tail)
            return {"text": text, "ok": False}
        finally:
            release(GAME)

    if bg_tasks.should_defer(ctx, sync):
        images: list[bytes] = []
        worker_ctx = bg_tasks.background_ctx(ctx, images)

        def _bg_worker(update_stage):
            result = _worker(worker_ctx, update_stage)
            result["images"] = images
            return result

        try:
            task = bg_tasks.start(
                "game_daily",
                "星铁日常",
                _bg_worker,
                game=GAME,
                cancel_fn=lambda: m7a_stop(ctx),
                bridge=bridge,
            )
        except Exception as exc:  # noqa: BLE001 - 后台线程起不来要把锁还回去
            cancel_run(GAME)
            release(GAME)
            return f"后台启动星铁日常失败：{exc}"
        return (
            f"已在后台启动星铁日常（任务编号 #{task['task_id']}），跑完后会自动把结果和截图发到聊天里；"
            "这期间可以正常聊别的，不需要等待或重复调用。"
        )

    result = _worker(ctx, None)
    return str(result.get("text") or "")


def m7a_stop(ctx=None) -> str:
    """停掉正在跑的星铁任务。"""
    conf = _cfg(ctx)
    if not _exe(conf).is_file():
        return _missing_exe_message(conf)
    lock = current()
    holder = str(lock.get("game") or "")
    if holder and holder != GAME:
        return f"现在跑的是「{holder}」，不是星铁，没动它。"
    code, out = _call(conf, ["--control", "current", "stop"], timeout=40)
    text = (out or "").strip().splitlines()
    last = text[-1] if text else ""
    if code == 0:
        return "已经让它停手了。" + (f"（{last}）" if last else "")
    return f"停不了（退出码 {code}）" + (f"：{last}" if last else "")

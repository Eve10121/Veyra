"""MAA 扩展的入口：把 MaaCore 子进程包成三个工具。

设计要点：
- 真正的 MaaCore 调用全在 `maa_runner.py` 子进程里跑，崩了不牵连聊天服务；
- 这里只管：读配置、起子进程、按超时收 JSON 行、拼一句人话给模型；
- 同一时间只允许一轮（`data/run.lock` 里有活着的 pid 就拒绝）。
"""

from __future__ import annotations

import json
import logging
import os
import queue
import subprocess
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
RUNNER = HERE / "maa_runner.py"

# 和宿主给扩展的日志用同一个通道（services/extensions.py 里是 ext.<名字>）
logger = logging.getLogger("ext.maa")

# 公共游戏锁在 app\services\game_lock.py。宿主进程里 app\ 本来就在 sys.path 上；
# 单独跑这个文件（调试/自测）时把仓库根的 app\ 补进去。
try:
    from services import bg_tasks  # noqa: E402
    from services import game_queue  # noqa: E402
    from services.game_lock import (  # noqa: E402
        alive,
        cancel_run,
        claim,
        current,
        describe,
        finish_run,
        kill,
        reentry_block,
        release,
        set_pid,
    )
except ImportError:  # pragma: no cover - 只在脱离宿主单独跑时走这里
    sys.path.insert(0, str(HERE.parents[2] / "app"))
    from services import bg_tasks  # noqa: E402
    from services import game_queue  # noqa: E402
    from services.game_lock import (  # noqa: E402
        alive,
        cancel_run,
        claim,
        current,
        describe,
        finish_run,
        kill,
        reentry_block,
        release,
        set_pid,
    )

GAME = "arknights"

CREATE_NO_WINDOW = 0x08000000

# 步骤 ID → 中文。**工具自己就该给中文**，别让模型照抄 startup/fight 这种内部 ID
# （2026-11-22 实测：她直接把 `startup、recruit、infrast、mall、award 都过了一遍` 念给了主人）。
STEP_LABELS = {
    "startup": "开始唤醒",
    "fight": "刷理智",
    "recruit": "自动公招",
    "infrast": "基建换班",
    "mall": "信用收支",
    "award": "领取奖励",
}
# MAA 回调里的 taskchain 名字（CamelCase），只用来把「最后状态」翻成人话
CHAIN_LABELS = {
    "StartUp": "开始唤醒",
    "Fight": "刷理智",
    "Recruit": "自动公招",
    "Infrast": "基建换班",
    "Mall": "信用收支",
    "Award": "领取奖励",
}


def step_names(values) -> str:
    """步骤 ID 列表 → 中文，逗号/顿号连起来；空就给「无」。"""
    names = [STEP_LABELS.get(str(item).strip(), str(item).strip()) for item in values or []]
    names = [name for name in names if name]
    return "、".join(names) or "无"


def event_text(value: str) -> str:
    """`Fight:FightTimes` → `刷理智:FightTimes`（只翻链名，子任务名保留）。"""
    text = str(value or "").strip()
    if not text:
        return "无"
    chain, _, rest = text.partition(":")
    label = next(
        (zh for key, zh in CHAIN_LABELS.items() if key.lower() == chain.lower()),
        chain,
    )
    return f"{label}:{rest}" if rest else label

DEFAULTS = {
    "maa_dir": "",
    "mode": "pc",
    "window_title": "明日方舟",
    "exclude_exe": "MAA.exe",
    "client_type": "Official",
    "stage": "",
    "start_game": True,
    "adb_path": "adb.exe",
    "adb_address": "127.0.0.1:16384",
    "adb_config": "MuMuEmulator12",
    # 连接设置是否跟随 MAA App（读 gui.json 的 ConnectSettings）。
    # 开了以后面板里的 adb_path/address/config 只在读不到 MAA 配置时兜底。
    "follow_maa_connect": True,
    # 跑完/失败后截一张游戏画面发到聊天里（MAA App 那种"完成后截图"）
    "shot_after_run": True,
    "timeout_min": 40,
    # 「游戏」面板里的覆盖值：留空 / 0 = 跟 MAA App 自己的配置走
    "fight_times": 0,
    "fight_medicine": 0,
    "recruit_times": 0,
    "recruit_preserve": "",
    "infrast_mode": "",
    "infrast_drones": "",
    "mall_first": "",
    "mall_blacklist": "",
}

OVERRIDE_KEYS = (
    "stage",
    "fight_times",
    "fight_medicine",
    "recruit_times",
    "recruit_preserve",
    "infrast_mode",
    "infrast_drones",
    "mall_first",
    "mall_blacklist",
)


def overrides_json(conf: dict) -> str:
    """把「游戏」面板里填的值打包成 --overrides 的 JSON；空值一律不传。"""
    payload = {}
    for key in OVERRIDE_KEYS:
        value = conf.get(key)
        if value in (None, "", 0, "0"):
            continue
        payload["fight_stage" if key == "stage" else key] = value
    return json.dumps(payload, ensure_ascii=False) if payload else ""


# —— 判「跑完了没有」——
# `AllTasksCompleted` 是 **msg code 3**，它的 JSON 里**没有 `what` 字段**
# （`what` 只属于 SubTask 消息）。2026-11-21 在 24 MB 核心日志里搜
# `"what":"AllTasksCompleted"` 出现 0 次 —— 所以以前那句兜底（下面 `_apply` 里
# 曾经写成 `what == "AllTasksCompleted"`）是死代码：`completed` 永远是 False，
# `maa_daily` 每一轮都报「跑了一半就停了」，今天这轮 15:01:12 明明有
# TaskChainCompleted + AllTasksCompleted 也照样报错。
ALL_TASKS_COMPLETED = 3


def _all_tasks_completed(code, data) -> bool:
    """核心是否宣布「全部任务完成」（code 3，或带 finished_tasks 的那条）。"""
    if isinstance(data, dict) and "finished_tasks" in data:
        return True
    try:
        return int(code) == ALL_TASKS_COMPLETED
    except (TypeError, ValueError):
        return False


def _finished_battles(data) -> int:
    """`FightTimes` 里 `details.finished` 为真时返回打了几场，否则 0。"""
    if not isinstance(data, dict) or str(data.get("what") or "") != "FightTimes":
        return 0
    details = data.get("details")
    if not isinstance(details, dict) or not details.get("finished"):
        return 0
    try:
        return int(details.get("times_finished") or 0)
    except (TypeError, ValueError):
        return 0


def _cfg(ctx) -> dict:
    conf = dict(DEFAULTS)
    if ctx is not None:
        try:
            conf.update({k: v for k, v in dict(ctx.config).items() if v is not None})
        except Exception:  # noqa: BLE001
            pass
    return conf


# —— 找 MAA 装在哪（别人电脑上路径不一样；没装要给句人话）——

MAA_SITE = "https://maa.plus"
COMMON_MAA_DIRS = (
    r"C:\Program Files\MAA",
    r"C:\Program Files (x86)\MAA",
    r"C:\MAA",
    r"C:\MaaAssistantArknights",
    r"D:\MAA",
    r"D:\Program Files\MAA",
    r"D:\MaaAssistantArknights",
    r"E:\MAA",
    r"E:\MaaAssistantArknights",
    r"F:\MAA",
)


def _has_core(folder) -> bool:
    """这个目录里有没有 MaaCore.dll（有才算一份可用的 MAA）。"""
    if not folder:
        return False
    try:
        return (Path(str(folder)) / "MaaCore.dll").is_file()
    except OSError:
        return False


def _running_maa_dir() -> str:
    """正在跑的 MAA.exe 在哪（绿色版丢在奇怪目录时，靠这个兜住）。"""
    import ctypes
    from ctypes import wintypes

    try:
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.restype = wintypes.HANDLE
        found: list[str] = []
        proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd, _lparam):
            pid = wintypes.DWORD(0)
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if not pid.value:
                return True
            handle = kernel32.OpenProcess(0x1000, False, pid.value)
            if not handle:
                return True
            try:
                buf = ctypes.create_unicode_buffer(512)
                size = wintypes.DWORD(512)
                if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                    if buf.value.lower().endswith("\\maa.exe"):
                        found.append(str(Path(buf.value).parent))
            finally:
                kernel32.CloseHandle(handle)
            return True

        user32.EnumWindows(proc_type(_cb), 0)
        return found[0] if found else ""
    except Exception:  # noqa: BLE001
        return ""


def resolve_maa_dir(conf: dict) -> str:
    """配置的 → 常见路径 → 正在跑的 MAA.exe 所在目录；都找不到返回空串。"""
    want = str(conf.get("maa_dir") or "").strip()
    if _has_core(want):
        return want
    for candidate in COMMON_MAA_DIRS:
        if _has_core(candidate):
            return candidate
    running = _running_maa_dir()
    return running if _has_core(running) else ""


def _missing_maa_text(conf: dict) -> str:
    where = f"配置里的 {conf.get('maa_dir')!r}"
    if COMMON_MAA_DIRS:
        where += "、" + "、".join(COMMON_MAA_DIRS)
    where += "，还有正在运行的 MAA.exe"
    return (
        "还没找到 MAA，所以我跑不了日常。\n"
        "这个扩展要调用本机的 MAA 核心（MaaCore.dll），不是 MAA 的界面。\n\n"
        "怎么办：\n"
        f"1. 去 {MAA_SITE} 下载（便携版，解压就能用；也可以从 GitHub Releases 下）\n"
        "2. 解压到任意目录，比如 D:\\MAA（里面要能看到 MaaCore.dll 和 resource 文件夹）\n"
        "3. 回来在「扩展」面板把「MAA 安装目录」改成那个路径\n\n"
        f"我已经找过{where}。"
    )


def _build_cmd(conf: dict, *, status: bool, tasks: str, user_dir: str) -> list[str]:
    cmd = [
        sys.executable, str(RUNNER),
        "--maa-dir", str(conf["maa_dir"]),
        "--mode", str(conf["mode"]),
        "--window-title", str(conf["window_title"]),
        "--exclude-exe", str(conf["exclude_exe"]),
        "--client-type", str(conf["client_type"]),
        "--stage", str(conf["stage"]),
        "--start-game", "1" if conf.get("start_game") else "0",
        "--adb-path", str(conf["adb_path"]),
        "--adb-address", str(conf["adb_address"]),
        "--adb-config", str(conf["adb_config"]),
        "--tasks", tasks,
        "--user-dir", user_dir,
    ]
    overrides = overrides_json(conf)
    if overrides:
        cmd += ["--overrides", overrides]
    if status:
        cmd.append("--status")
    return cmd


def _run(cmd: list[str], timeout: float) -> tuple[list[dict], bool, int, str]:
    """起子进程并收 JSON 行。返回 (事件, 是否超时, 返回码, stderr)。"""
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        creationflags=CREATE_NO_WINDOW,
    )
    lines: "queue.Queue[str]" = queue.Queue()

    def _pump():
        assert proc.stdout is not None
        for line in proc.stdout:
            lines.put(line)
        lines.put("")

    thread = threading.Thread(target=_pump, daemon=True)
    thread.start()

    events: list[dict] = []
    deadline = time.time() + timeout
    timed_out = False
    while True:
        left = deadline - time.time()
        if left <= 0:
            timed_out = True
            break
        try:
            line = lines.get(timeout=min(left, 1.0))
        except queue.Empty:
            if proc.poll() is not None:
                break
            continue
        if not line:
            break
        line = line.strip()
        if not line:
            continue
        try:
            events.append(json.loads(line))
        except ValueError:
            events.append({"t": "garbage", "raw": line[:200]})
        if events and events[-1].get("t") == "fatal":
            break

    if timed_out:
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass
    try:
        proc.wait(timeout=10)
    except Exception:  # noqa: BLE001
        pass
    err = ""
    try:
        assert proc.stderr is not None
        err = proc.stderr.read()[-800:]
    except Exception:  # noqa: BLE001
        pass
    return events, timed_out, int(proc.returncode or 0), err


# —— 工具 ——


def maa_status(ctx=None) -> str:
    conf = _cfg(ctx)
    maa_dir = resolve_maa_dir(conf)
    if not maa_dir:
        return _missing_maa_text(conf)
    conf["maa_dir"] = maa_dir
    events, timed_out, code, err = _run(_build_cmd(conf, status=True, tasks="", user_dir=""), 90)
    fatal = next((e for e in events if e.get("t") == "fatal"), None)
    version = next((e.get("version") for e in events if e.get("t") == "version"), "?")
    il = next((e.get("value") for e in events if e.get("t") == "integrity"), "?")
    lines = [f"MAA {version}｜连接方式 {conf['mode']}｜目录 {conf['maa_dir']}｜本进程 {il}"]
    if fatal:
        lines.append(f"用不了：{fatal.get('msg')}")
        if err.strip():
            lines.append(f"stderr: {err.strip()[:300]}")
        return "\n".join(lines)
    if timed_out:
        lines.append("查询超时（90 秒）")
        return "\n".join(lines)

    gui = next((e for e in events if e.get("t") == "maa_gui"), {})
    if gui.get("running"):
        whose = "、".join(str(w.get("pid")) for w in (gui.get("windows") or [])[:3])
        lines.append(f"MAA 正开着（pid={whose}）——它会和我抢同一个游戏窗口，跑日常前先退出它")

    if conf["mode"] == "adb":
        adb = next((e.get("output") for e in events if e.get("t") == "adb"), "")
        online = [ln for ln in str(adb).splitlines() if ln.strip().endswith("device")]
        lines.append(f"adb {conf['adb_address']}：" + ("在线" if online else "没看到在线设备"))
        if adb:
            lines.append("adb devices 输出：" + str(adb).strip().replace("\n", " / ")[:300])
    else:
        picked = next((e.get("picked") for e in events if e.get("t") == "windows"), None)
        if picked:
            lines.append(
                f"游戏窗口：{picked.get('title')}（hwnd={picked.get('hwnd')}, "
                f"exe={picked.get('exe')}）"
            )
        else:
            near = next((e.get("candidates") for e in events if e.get("t") == "windows"), None) or []
            listing = "；".join(f"{w.get('exe')}:{w.get('title')[:30]}" for w in near[:3])
            lines.append(
                f"游戏窗口：没找到标题等于/开头于「{conf['window_title']}」的窗口"
                + (f"（相近的：{listing}）" if listing else "（一个相近的都没有，客户端没开？）")
            )
    steps = ["startup", "fight", "recruit", "infrast", "mall", "award"]
    enabled = [step for step in steps if conf.get(f"feat_{step}", True)]
    disabled = [step for step in steps if step not in enabled]
    if disabled:
        lines.append(
            f"面板步骤开关：已开启 {step_names(enabled)}；已关闭 {step_names(disabled)}"
        )
    lines.append(describe(GAME))
    return "\n".join(lines)


def _ensure_device(conf: dict) -> str:
    """跑日常前确保设备在线。

    **开不开模拟器是每个游戏脚本自己的事**（见 `services/emulator_boot.py`）：
    manifest 里写了 `"emulator": "mumu"` 才会真去开；PC 端游戏不声明就永远不碰 MuMu。
    MAA 另外还要 `mode=adb` 才走这条路（pc 模式是挂游戏窗口，跟模拟器无关）。

    返回空串 = 就绪；非空 = 直接回给模型的失败原因。
    """
    if str(conf.get("mode") or "pc").lower() != "adb":
        return ""
    try:
        from services.emulator_boot import ensure
    except ImportError:  # pragma: no cover - 脱离宿主单独跑时不管开机
        return ""
    return ensure(
        "maa",
        str(conf.get("adb_path") or "adb.exe"),
        str(conf.get("adb_address") or "127.0.0.1:16384"),
    )


def _collect_events(proc, lines, pump, timeout: float, apply) -> bool:
    """读 runner 的 JSON 事件直到结束/超时，返回是否超时。

    `apply(ev)` 返回 True 表示该停（fatal）。两个坑都在这里：

    1. **进程退出时管道里还压着最后几行**（`done` 往往就是最后一行）。老代码在
       `poll() is not None` 时直接 break，于是把"跑完了"读成"跑了一半"——
       2026-11-20 实测：MAA 日志 17:01:32 有 AllTasksCompleted，工具却报失败。
       所以主循环退出后要再排空一次，并给泵线程几秒钟。
    2. 事件逐行 JSON；解析失败就跳过，不能让一行脏数据终止整轮。
    """
    deadline = time.time() + timeout
    timed_out = False
    while True:
        left = deadline - time.time()
        if left <= 0:
            timed_out = True
            break
        try:
            line = lines.get(timeout=min(left, 2.0))
        except queue.Empty:
            if proc.poll() is not None:
                break
            continue
        if not line:
            break
        try:
            ev = json.loads(line.strip())
        except ValueError:
            continue
        if apply(ev):
            break

    if timed_out:
        return True

    # 排空：进程刚退出时可能还有没读到的行
    drain_deadline = time.time() + 5
    while time.time() < drain_deadline:
        try:
            line = lines.get(timeout=0.2)
        except queue.Empty:
            if not pump.is_alive():
                break
            continue
        if not line:
            break
        try:
            ev = json.loads(line.strip())
        except ValueError:
            continue
        apply(ev)
    return False


def _maa_connect_settings(maa_dir: str) -> dict:
    """读 MAA App 的「连接设置」（`config/gui.json` → `Configurations.<Current>.Gui.ConnectSettings`）。

    返回 {'adb_path','adb_address','adb_config'}，读不到就是空 dict。
    2026-11-20：用户问"连接设置怎么同步"——MAA 把它存在 gui.json 里（不是 gui.new.json），
    字段名是 AdbPath / Address / Config，和任务参数不在同一个文件。
    """
    base = Path(maa_dir or "") / "config"
    for filename in ("gui.json", "gui.new.json"):
        try:
            data = json.loads((base / filename).read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        current = data.get("Current") or "Default"
        gui = ((data.get("Configurations") or {}).get(current) or {}).get("Gui") or {}
        connect = gui.get("ConnectSettings") if isinstance(gui, dict) else None
        if not isinstance(connect, dict):
            continue
        address = str(connect.get("Address") or "").strip()
        adb_path = str(connect.get("AdbPath") or "").strip()
        adb_config = str(connect.get("Config") or "").strip()
        if address or adb_path:
            return {
                "adb_path": adb_path,
                "adb_address": address,
                "adb_config": adb_config,
            }
    return {}


def _grab_screen(conf: dict) -> bytes:
    """抓一张游戏画面（只有 adb 模式能做；pc 窗口捕获模式返回空）。

    2026-11-20 用户要求："跑完/失败时像 MAA App 那样截个图给我"。
    """
    if str(conf.get("mode") or "") != "adb":
        return b""
    adb = str(conf.get("adb_path") or "").strip()
    address = str(conf.get("adb_address") or "").strip()
    if not adb:
        return b""
    cmd = [adb] + (["-s", address] if address else []) + [
        "exec-out", "screencap", "-p",
    ]
    try:
        proc = subprocess.run(
            cmd, capture_output=True, timeout=25, creationflags=CREATE_NO_WINDOW
        )
    except Exception:  # noqa: BLE001 - 截图失败不能影响结果
        logger.debug("截图失败", exc_info=True)
        return b""
    data = proc.stdout or b""
    return data if data.startswith(b"\x89PNG") else b""


def _share_shot(ctx, conf: dict) -> str:
    """截图 → 存进聊天图片库 → 推到页面；返回图片地址（失败返回空串）。"""
    if not conf.get("shot_after_run", True):
        return ""
    png = _grab_screen(conf)
    if not png:
        return ""
    try:
        from services import chat_media

        ref = chat_media.save(png, "image/png")
        url = chat_media.url(ref)
    except Exception:  # noqa: BLE001
        logger.debug("保存截图失败", exc_info=True)
        return ""
    capture = getattr(ctx, "_bg_capture", None) if ctx is not None else None
    if isinstance(capture, list):
        capture.append(bytes(png))
        return url
    bridge = getattr(ctx, "bridge", None) if ctx is not None else None
    if bridge is not None:
        try:
            # 只发 url，不发 dataURL：手机截图 1MB+，塞进 SSE 会卡
            bridge.emit({"type": "image", "url": url})
        except Exception:  # noqa: BLE001
            pass
        try:  # 顺手记进这一轮，重进软件后还能在历史里看到
            media = getattr(bridge, "_turn_media", None)
            if isinstance(media, list):
                media.append(ref)
        except Exception:  # noqa: BLE001
            pass
    return url


def _params_note(resolved: dict) -> str:
    """把 runner 回传的「最终参数」压成一行，方便用户确认到底跟没跟 MAA App 一致。"""
    bits: list[str] = []
    infrast = resolved.get("infrast") if isinstance(resolved, dict) else None
    if isinstance(infrast, dict) and infrast:
        mode = infrast.get("mode")
        # 核心要的是枚举数字（0 常规 / 10000 自定义 / 20000 队列轮换）
        mode_name = {0: "常规", 10000: "自定义", 20000: "队列轮换"}.get(
            mode if isinstance(mode, int) else -1, str(mode or "")
        )
        drones = str(infrast.get("drones") or "").strip()
        if mode_name or drones:
            bits.append("基建 " + "/".join(x for x in (mode_name, drones) if x))
        facility = infrast.get("facility")
        if isinstance(facility, list) and facility:
            bits.append("设施 " + ">".join(str(x) for x in facility[:4]))
    fight = resolved.get("fight") if isinstance(resolved, dict) else None
    if isinstance(fight, dict) and fight.get("stage"):
        bits.append(f"刷图 {fight['stage']}")
    recruit = resolved.get("recruit") if isinstance(resolved, dict) else None
    if isinstance(recruit, dict) and recruit.get("times"):
        bits.append(f"公招 {recruit['times']} 次")
    mall = resolved.get("mall") if isinstance(resolved, dict) else None
    if isinstance(mall, dict) and mall.get("buy_first"):
        bits.append("商店优先 " + "、".join(str(x) for x in list(mall["buy_first"])[:3]))
    return ("本次参数：" + "；".join(bits)) if bits else ""


def _sync_connect(conf: dict, maa_dir: str) -> None:
    """连接设置跟随 MAA App（2026-11-20）：开机之前合并，保证 adb 用同一套。

    **单独成函数**是因为这段一旦抛异常，整个 maa_daily 就崩在"启动"这一步
    （2026-11-21 实测：这里用了没定义的 logger，日常直接跑不起来）。
    读不到、解析失败都只是"不覆盖面板值"，绝不能往外抛。
    """
    if not conf.get("follow_maa_connect", True):
        return
    try:
        synced = _maa_connect_settings(maa_dir)
    except Exception:  # noqa: BLE001 - 读不到就用面板里的值
        synced = {}
    if not synced:
        return
    for key in ("adb_path", "adb_address", "adb_config"):
        value = str(synced.get(key) or "").strip()
        if value:
            conf[key] = value
    try:
        logger.info(
            "连接设置跟随 MAA：%s（%s/%s）",
            conf.get("adb_address"),
            conf.get("adb_config"),
            conf.get("adb_path"),
        )
    except Exception:  # noqa: BLE001 - 记日志失败也不能影响跑日常
        pass


def _maa_core_dir(ctx) -> str:
    try:
        if ctx is not None and callable(getattr(ctx, "path", None)):
            return str(ctx.path("core"))
    except Exception:  # noqa: BLE001 - 测试替身没 path 时退回扩展自己的 data\core
        pass
    return str(HERE / "data" / "core")


def maa_daily(tasks: str = "", ctx=None, sync: bool = False) -> str:
    conf = _cfg(ctx)
    # 同回合硬拦截：本回合已经真实跑过明日方舟日常，绝不再拉起第二次进程
    blocked = reentry_block(GAME, "maa_daily")
    if blocked:
        return blocked
    maa_dir = resolve_maa_dir(conf)
    if not maa_dir:
        return _missing_maa_text(conf)
    conf["maa_dir"] = maa_dir

    # 连接设置跟随 MAA App（2026-11-20）：要让 `_ensure_device` 和 runner 用同一套 adb，
    # 所以必须在这里、**开机之前**合并。
    _sync_connect(conf, maa_dir)

    # 「游戏」面板里的开关（manifest 的 features）
    if not conf.get("feat_daily", True):
        return "「一键长草」被你在「游戏」面板里关掉了；要跑先在面板里把它打开。"
    steps = ["startup", "fight", "recruit", "infrast", "mall", "award"]
    enabled = [step for step in steps if conf.get(f"feat_{step}", True)]
    requested = [item.strip() for item in (tasks or "").split(",") if item.strip()]
    wanted = requested or steps
    skipped = [item for item in wanted if item not in enabled]
    wanted = [item for item in wanted if item in enabled]
    if not wanted:
        return (
            "要跑的步骤都在「游戏」面板里关掉了："
            + step_names(skipped or steps)
            + "。先在面板里打开再试。"
        )
    tasks = ",".join(wanted)
    skipped_note = (
        f"（主人在「游戏」面板里关掉未执行的步骤：{step_names(skipped)}，属于正常跳过）"
        if skipped
        else ""
    )

    ok, why = claim(GAME, "maa_daily")
    if not ok:
        return why

    timeout_min = conf.get("timeout_min") or 40
    try:
        timeout = float(timeout_min) * 60
    except (TypeError, ValueError):
        timeout = 40 * 60
    user_dir = _maa_core_dir(ctx)

    cmd = _build_cmd(conf, status=False, tasks=tasks or "", user_dir=user_dir)
    bridge = getattr(ctx, "bridge", None) if ctx is not None else None

    def _worker(run_ctx, update_stage=None):
        try:
            # 模拟器冷启动 + 状态探测都放后台线程：同步入口秒回，不锁死对话。
            if callable(update_stage):
                update_stage("正在启动模拟器并连接设备…")
            boot_error = _ensure_device(conf)
            if boot_error:
                cancel_run(GAME)
                return {"text": boot_error, "ok": False}

            # 先看一眼 MAA 客户端在不在：它和 runner 抢同一个游戏窗口。
            # 2026-11-19 实测：GUI 开着时 runner 跑到「基建确认按钮」就停住（15 分钟），
            # 用户那边 MAA 自己跑完了，她再去查状态只能说「没在跑」，两边对不上。
            if callable(update_stage):
                update_stage("正在检查 MAA 状态…")
            try:
                _core_dir = _maa_core_dir(ctx)
                _ev, _timed, _, _ = _run(
                    _build_cmd(conf, status=True, tasks="", user_dir=_core_dir), 20
                )
                _gui = next((e for e in _ev if e.get("t") == "maa_gui"), None)
                if _gui and _gui.get("running"):
                    _pids = "、".join(
                        str(w.get("pid")) for w in (_gui.get("windows") or [])[:3]
                    )
                    cancel_run(GAME)
                    return {
                        "text": (
                            f"MAA 客户端正开着（pid={_pids}），它会和我抢同一个游戏窗口——"
                            "先把它退出，我再正式跑一轮（这次我没启动）。"
                        ),
                        "ok": False,
                    }
            except Exception:  # noqa: BLE001 - 查不到就别拦着，照常跑
                pass
            if bg_tasks.current_stopped():
                cancel_run(GAME)
                return {"text": "", "ok": False}

            started = time.time()
            env = dict(os.environ)
            env["PYTHONIOENCODING"] = "utf-8"
            try:
                proc = subprocess.Popen(
                    cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    encoding="utf-8", errors="replace", env=env, creationflags=CREATE_NO_WINDOW,
                )
            except Exception as exc:  # noqa: BLE001
                cancel_run(GAME)
                return {"text": f"起不了 MAA 子进程：{exc}", "ok": False}
            set_pid(GAME, proc.pid)

            # 立刻在对话里留一句"开跑了"：一轮要跑十几分钟，
            # 不先说一声，页面上就是十几分钟的"正在输入"（2026-11-18 用户反馈）。
            try:
                if bridge is not None:
                    names = step_names([part for part in (tasks or "").split(",") if part])
                    bridge.emit(
                        {
                            "type": "event",
                            "source": "maa",
                            "text": (
                                f"开始跑明日方舟日常（{names or '全部'}），大概十几分钟，"
                                "跑完我把结果告诉你"
                            ),
                        }
                    )
            except Exception:  # noqa: BLE001 - 通知失败不能影响跑日常
                pass
            if callable(update_stage):
                update_stage("正在运行 MAA…")

            log_tail: list[str] = []
            lines: "queue.Queue[str]" = queue.Queue()

            def _record_external(ok: bool, text: str, exit_code: int, error: str = "") -> None:
                """对话独立触发时回写管家（队列内部调用跳过，队列自己会写）。"""
                if game_queue.in_queue_call():
                    return
                try:
                    game_queue.record_external_run(
                        "maa",
                        ok=ok,
                        summary=text,
                        started_at=datetime.fromtimestamp(started),
                        finished_at=datetime.now(),
                        duration_s=elapsed_s,
                        exit_code=exit_code,
                        tail_logs=log_tail,
                        error=error,
                    )
                except Exception:  # noqa: BLE001 - 回写失败不能影响日常结果
                    logger.debug("MAA 外部运行回写失败", exc_info=True)

            def _pump():
                assert proc.stdout is not None
                for line in proc.stdout:
                    lines.put(line)
                lines.put("")

            pump = threading.Thread(target=_pump, daemon=True)
            pump.start()

            added: list[str] = []
            resolved: dict[str, dict] = {}
            completed = False
            fatal = ""
            last_event = ""
            battles = 0

            def _apply(ev: dict) -> bool:
                """处理 runner 的一行事件。返回 True = 该停了（fatal）。"""
                nonlocal completed, fatal, last_event, battles
                kind = ev.get("t")
                if kind == "task_added":
                    added.append(str(ev.get("name")))
                elif kind == "params":
                    # runner 回传的最终参数（含从 MAA App 读到的）——用来回答"到底跟没跟 MAA 一致"
                    name = str(ev.get("name") or "")
                    if name:
                        resolved[name] = ev.get("params") or {}
                elif kind == "done":
                    # 只升不降：cb 里已经看到完成信号时，别被一条说 false 的 done 覆盖回去
                    completed = completed or bool(ev.get("completed"))
                    seen = ev.get("battles")
                    try:
                        if seen:
                            battles = int(seen)
                    except (TypeError, ValueError):
                        pass
                elif kind == "fatal":
                    fatal = str(ev.get("msg") or "")
                elif kind == "cb":
                    data = ev.get("data") or {}
                    if isinstance(data, dict):
                        what = str(data.get("what") or "")
                        chain = str(data.get("taskchain") or "")
                        # 兜底信号：核心宣布全部完成（code 3 / 带 finished_tasks）。
                        # 2026-11-21 之前这里判的是 what == "AllTasksCompleted"，那个字段不存在（见上方常量）。
                        if _all_tasks_completed(ev.get("code"), data):
                            completed = True
                        won = _finished_battles(data)
                        if won:
                            battles = won
                        if chain and what:
                            last_event = f"{chain}:{what}"
                if len(log_tail) < 40:
                    log_tail.append(json.dumps(ev, ensure_ascii=False)[:400])
                return bool(fatal)

            timed_out = _collect_events(proc, lines, pump, timeout, _apply)

            if timed_out:
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass
            try:
                proc.wait(timeout=15)
            except Exception:  # noqa: BLE001
                pass

            minutes = (time.time() - started) / 60
            elapsed_s = minutes * 60
            if bg_tasks.current_stopped():
                cancel_run(GAME)
                return {"text": "", "ok": False}
            if fatal:
                run_exit, run_status, run_summary = 1, "failed", f"没跑起来：{fatal}"
            elif timed_out:
                run_exit, run_status, run_summary = -1, "timeout", f"跑了 {minutes:.1f} 分钟还没结束"
            elif completed:
                run_exit, run_status, run_summary = 0, "success", f"日常跑完了，用时 {minutes:.1f} 分钟。"
            else:
                run_exit, run_status, run_summary = 1, "failed", f"跑了一半就停了，用时 {minutes:.1f} 分钟。"
            finish_run(
                GAME,
                exit_code=run_exit,
                summary=run_summary,
                elapsed_s=elapsed_s,
                status=run_status,
                tool="maa_daily",
            )

            # 跑完/失败都截一张（2026-11-20 用户要求："像 MAA App 那样截个图给我"）
            shot = _share_shot(run_ctx, conf)
            shot_note = "\n（截图已经发到聊天里了）" if shot else ""

            params_note = _params_note(resolved)
            if fatal:
                text = (
                    f"没跑起来：{fatal}\n（用时 {minutes:.1f} 分钟，一步都没做）" + shot_note
                )
                _record_external(False, text, 1, fatal)
                return {"text": text, "ok": False}
            if timed_out:
                text = (
                    f"跑了 {minutes:.1f} 分钟还没结束，已按超时停手（配置 timeout_min={timeout_min}）。"
                    f"已加上：{step_names(added)}。最后状态：{event_text(last_event)}{skipped_note}"
                    + (f"\n{params_note}" if params_note else "")
                    + shot_note
                )
                _record_external(False, text, -1, "timeout")
                return {"text": text, "ok": False}
            if completed:
                won = f"，刷了 {battles} 场" if battles else ""
                text = (
                    f"日常跑完了，用时 {minutes:.1f} 分钟。"
                    f"执行的步骤：{step_names(added)}{won}。{skipped_note}"
                    + "要更细的日志我可以去 core 目录翻。"
                    # 参数放最后并另起一行：以前排在「要更细的…」前面，两条都没换行，
                    # 拼出来是「…本次参数：刷图 TL-9要更细的日志…」（2026-11-21 实测）
                    + (f"\n{params_note}" if params_note else "")
                    + shot_note
                )
                _record_external(True, text, 0)
                return {"text": text, "ok": True}
            # 进程自己退了但没收到 AllTasksCompleted
            detail = "；".join(log_tail[-3:]) if log_tail else ""
            won = f"，刷了 {battles} 场" if battles else ""
            text = (
                f"跑了一半就停了，用时 {minutes:.1f} 分钟。已加上：{step_names(added)}{won}；"
                f"最后状态：{event_text(last_event)}。底层最后几行：{detail[:400]}"
                + (f"\n{params_note}" if params_note else "")
                + shot_note
            )
            _record_external(False, text, 1, "incomplete")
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
                "明日方舟日常",
                _bg_worker,
                game=GAME,
                cancel_fn=lambda: maa_stop(ctx),
                bridge=bridge,
            )
        except Exception as exc:  # noqa: BLE001 - 后台线程起不来要把锁还回去
            cancel_run(GAME)
            release(GAME)
            return f"后台启动明日方舟日常失败：{exc}"
        return (
            f"已在后台启动明日方舟日常（任务编号 #{task['task_id']}），跑完后会自动把结果和截图发到聊天里；"
            "这期间可以正常聊别的，不需要等待或重复调用。"
        )

    result = _worker(ctx, None)
    return str(result.get("text") or "")


def maa_stop(ctx=None) -> str:
    info = current()
    pid = int(info.get("pid") or 0)
    whose = str(info.get("game") or "")
    if not pid:
        return "现在没有在跑的日常。"
    if whose and whose != GAME:
        return f"「{whose}」正在跑（pid={pid}），那个不归 MAA 管，别误杀。"
    if pid == os.getpid():
        return "任务尚在准备阶段，已标记停止（未拉起游戏子进程）。"
    if not alive(pid):
        release(GAME)
        return "上一轮已经结束了（锁是残留的，已清掉）。"
    killed = kill(pid)
    time.sleep(1.0)
    still = alive(pid)
    if not still:
        release(GAME)
        return "已停手。"
    return (
        f"发了结束信号但 pid={pid} 还活着"
        f"（TerminateProcess {'返回真' if killed else '失败'}），你再确认一下。"
    )

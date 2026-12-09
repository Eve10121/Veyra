"""MaaCore 的独立子进程。

为什么要单独一个进程：MaaCore 是原生 DLL，一旦崩了（图像识别那块偶发），
在宿主进程里崩就是把整个聊天服务带走。所以这边只做「连上 → 跑任务 → 把回调
吐成一行行 JSON」，父进程负责超时和杀。

输出协议（每行一个 JSON）：
  {"t":"version","version":"v6.21.3"}
  {"t":"cb","code":2,"data":{...}}           原始回调
  {"t":"attached","hwnd":123,"title":"明日方舟"}
  {"t":"connected","adb":"...","address":"...","config":"..."}
  {"t":"tasks","ids":[1,2,3]}
  {"t":"started"}
  {"t":"done","completed":true,"seconds":123.4}
  {"t":"fatal","msg":"..."}
"""

from __future__ import annotations

import argparse
import ctypes
import json
import os
import sys
import time
from ctypes import wintypes

# GUI 里「PrintWindow / PostMessageWithWindowPos / SendMessage」对应的数值
# （取自 E:\MAA\debug\gui.log 里 AsstProxy 打的那行）
SCREENCAP_WIN32 = 16
MOUSE_WIN32 = 256
KEYBOARD_WIN32 = 2


def emit(**kw) -> None:
    sys.stdout.write(json.dumps(kw, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def fail(msg: str, code: int = 2) -> None:
    emit(t="fatal", msg=str(msg))
    raise SystemExit(code)


def load_core(maa_dir: str):
    dll = os.path.join(maa_dir, "MaaCore.dll")
    if not os.path.isfile(dll):
        fail(f"找不到 {dll}")
    if hasattr(os, "add_dll_directory"):
        try:
            os.add_dll_directory(maa_dir)
        except OSError:
            pass
    os.environ["PATH"] = maa_dir + os.pathsep + os.environ.get("PATH", "")
    lib = ctypes.WinDLL(dll)
    lib.AsstGetVersion.restype = ctypes.c_char_p
    lib.AsstLoadResource.restype = ctypes.c_bool
    lib.AsstLoadResource.argtypes = (ctypes.c_char_p,)
    lib.AsstSetUserDir.restype = ctypes.c_bool
    lib.AsstSetUserDir.argtypes = (ctypes.c_char_p,)
    lib.AsstCreateEx.restype = ctypes.c_void_p
    lib.AsstCreateEx.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    lib.AsstDestroy.argtypes = (ctypes.c_void_p,)
    lib.AsstConnect.restype = ctypes.c_bool
    lib.AsstConnect.argtypes = (
        ctypes.c_void_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
        ctypes.c_char_p,
    )
    lib.AsstAttachWindow.restype = ctypes.c_bool
    lib.AsstAttachWindow.argtypes = (
        ctypes.c_void_p,
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_int,
    )
    lib.AsstAppendTask.restype = ctypes.c_int
    lib.AsstAppendTask.argtypes = (ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p)
    lib.AsstStart.restype = ctypes.c_bool
    lib.AsstStart.argtypes = (ctypes.c_void_p,)
    lib.AsstStop.restype = ctypes.c_bool
    lib.AsstStop.argtypes = (ctypes.c_void_p,)
    lib.AsstRunning.restype = ctypes.c_bool
    lib.AsstRunning.argtypes = (ctypes.c_void_p,)
    return lib


def _proc_exe(pid: int) -> str:
    """pid 对应的 exe 文件名（拿不到返回空串）。"""
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = wintypes.HANDLE
    handle = kernel32.OpenProcess(0x1000, False, int(pid))  # QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(512)
        size = wintypes.DWORD(512)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
            return buf.value.rsplit("\\", 1)[-1]
        return ""
    finally:
        kernel32.CloseHandle(handle)


def list_windows() -> list[dict]:
    """所有可见的顶层窗口：hwnd / title / pid / exe。"""
    user32 = ctypes.windll.user32
    rows: list[dict] = []
    proc_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def _cb(hwnd, _lparam):
        if not user32.IsWindowVisible(hwnd):
            return True
        length = user32.GetWindowTextLengthW(hwnd)
        if length <= 0:
            return True
        buf = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, buf, length + 1)
        pid = wintypes.DWORD(0)
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        rows.append(
            {
                "hwnd": int(hwnd),
                "title": buf.value,
                "pid": int(pid.value),
                "exe": _proc_exe(pid.value),
            }
        )
        return True

    user32.EnumWindows(proc_type(_cb), 0)
    return rows


def pick_window(rows: list[dict], title: str, exclude: str) -> dict | None:
    """选窗口：先精确同名，再前缀，最后包含；始终排除 exclude（MAA 自己的窗口）。

    为什么要这么麻烦：MAA 主窗标题里就带着「明日方舟」四个字
    （`MAA (管理员) - … - 明日方舟 PC 端…`），按「包含」选必然选错。
    """
    blocked = {e.strip().lower() for e in (exclude or "").split(",") if e.strip()}
    usable = [w for w in rows if (w["exe"] or "").lower() not in blocked]
    for bucket in (
        lambda w: w["title"] == title,
        lambda w: w["title"].startswith(title),
        lambda w: title in w["title"],
    ):
        hit = next((w for w in usable if bucket(w)), None)
        if hit:
            return hit
    return None


def self_integrity() -> str:
    """当前进程的完整性级别（Low/Medium/High）。"""
    advapi32 = ctypes.windll.advapi32
    kernel32 = ctypes.windll.kernel32
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    advapi32.OpenProcessToken.argtypes = (
        wintypes.HANDLE,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.HANDLE),
    )
    advapi32.GetTokenInformation.argtypes = (
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    )
    advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    advapi32.GetSidSubAuthorityCount.argtypes = (ctypes.c_void_p,)
    advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)
    advapi32.GetSidSubAuthority.argtypes = (ctypes.c_void_p, ctypes.c_uint)

    class _SAA(ctypes.Structure):
        _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]

    class _TML(ctypes.Structure):
        _fields_ = [("Label", _SAA)]

    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0008, ctypes.byref(token)):
        return "?"
    try:
        size = wintypes.DWORD(0)
        advapi32.GetTokenInformation(token, 25, None, 0, ctypes.byref(size))
        if not size.value:
            return "?"
        buf = ctypes.create_string_buffer(size.value)
        if not advapi32.GetTokenInformation(token, 25, buf, size.value, ctypes.byref(size)):
            return "?"
        sid = ctypes.cast(buf, ctypes.POINTER(_TML)).contents.Label.Sid
        if not sid:
            return "?"
        count = advapi32.GetSidSubAuthorityCount(sid).contents.value
        rid = advapi32.GetSidSubAuthority(sid, count - 1).contents.value
        return {0x1000: "Low", 0x2000: "Medium", 0x3000: "High", 0x4000: "System"}.get(rid, hex(rid))
    finally:
        kernel32.CloseHandle(token)


def adb_devices(adb_path: str, address: str = "") -> str:
    """先 connect 再 devices —— 只读 devices 会因为 adb server 重启而看不到设备。"""
    import subprocess

    def _run(argv):
        try:
            out = subprocess.run(
                argv,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            )
            return (out.stdout or "") + (out.stderr or "")
        except Exception as exc:  # noqa: BLE001
            return f"<adb 调用失败：{exc}>"

    head = ""
    if address:
        head = _run([adb_path, "connect", address]).strip()
    return (head + "\n" + _run([adb_path, "devices"])).strip()


# —— 回调归类 ——
# `AllTasksCompleted` 是 **msg code 3**（官方 AsstMsg：3=AllTasksCompleted，
# 10000/10002 才属于 TaskChain*）。它的 JSON 只有
# `{"finished_tasks":[...],"taskchain":...,"taskid":...,"uuid":...}`，
# **没有 `what` 字段**——`what` 只出现在 SubTask 消息（SubTaskExtraInfo）里。
#
# 2026-11-21 的教训：以前这里（和 maa_tools.py 里那一份）都写成
# `what == "AllTasksCompleted"`，在 24 MB、跨一个多月的核心日志里搜
# `"what":"AllTasksCompleted"` 出现 **0 次**，所以那句是死代码：
# `done_flag["all"]` 永远是 False，`done{completed:false}` 恒成立，
# `maa_daily` 于是**每一轮**都报「跑了一半就停了」，`日常跑完了` 那条分支不可达。
ALL_TASKS_COMPLETED = 3


def finished_battles(data: dict) -> int:
    """`FightTimes` 回调里 `details={"finished":true,"times_finished":2}` → 2。

    没打完（finished 不为真）或不是 FightTimes 就返回 0。
    """
    if not isinstance(data, dict) or str(data.get("what") or "") != "FightTimes":
        return 0
    details = data.get("details")
    if not isinstance(details, dict) or not details.get("finished"):
        return 0
    try:
        return int(details.get("times_finished") or 0)
    except (TypeError, ValueError):
        return 0


def fold_callback(code, data, flags: dict) -> None:
    """把一条核心回调折进 flags（纯函数，方便单测）。

    flags: `{"all": bool, "chains": [...], "battles": int}`
    """
    if not isinstance(data, dict):
        return
    try:
        msg = int(code)
    except (TypeError, ValueError):
        msg = -1
    # 两种写法都认：code 3 是协议定义，`finished_tasks` 是它的结构特征
    # （万一以后码位变了，结构还在就能认出来）
    if msg == ALL_TASKS_COMPLETED or "finished_tasks" in data:
        flags["all"] = True
    battles = finished_battles(data)
    if battles:
        flags["battles"] = battles
    chain = data.get("taskchain")
    if isinstance(chain, str) and chain:
        chains = flags.setdefault("chains", [])
        if chain not in chains:
            chains.append(chain)


def maa_gui_task(maa_dir: str, type_name: str, name: str = "") -> dict:
    """读 MAA 自己 GUI 里某条任务的设置（`$type` 匹配）。

    ⚠️ **读到了 ≠ 跑得一样**（2026-11-20 的教训）：这个函数只保证"把 GUI 的字段取出来"，
    真正发给核心的是 `*_params()` 里重新映射过的 payload，字段名/枚举值都可能和 GUI 不同
    （基建 `Mode:"Rotation"` → 核心要 `20000`）。以前这里的注释写成"让 Veyra 跑的和 App
    里配的一致"，是**没验证过的结论**，害用户以为已经同步。

    要确认一致，只能比核心日志：`<MAA目录>\\debug\\asst.log` 的 `append_task <Type> {...}`
    对 `build_tasks()` 的输出（步骤见交接文档 §99.3）。

    MAA 的 GUI 把任务队列存在 `config\\gui.new.json` 的
    `Configurations.<当前方案>.TaskQueue[]` 里，每条带 `$type`（InfrastTask / FightTask …）。
    **`FightTask` 有两条**（「理智作战」和「剩余理智」），所以能按 `Name` 精确挑；
    没给 name 或没找到就退回第一条同类型的。
    读不到就返回 {}，退回内置默认。**任务勾选（IsEnable）不跟**——跑哪些由 Veyra 的
    「游戏」面板 features 决定，两套开关混在一起会互相打脸。
    """
    from pathlib import Path

    base = Path(maa_dir or "") / "config"
    for filename in ("gui.new.json", "gui.json"):
        path = base / filename
        try:
            data = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        current = data.get("Current") or "Default"
        configurations = data.get("Configurations")
        if not isinstance(configurations, dict):
            continue
        queue = (configurations.get(current) or {}).get("TaskQueue") or []
        first_match = {}
        for task in queue:
            if not isinstance(task, dict) or str(task.get("$type")) != type_name:
                continue
            if name and str(task.get("Name") or "") == name:
                return task
            if not first_match:
                first_match = task
        if first_match:
            return first_match
    return {}


def maa_gui_infrast(maa_dir: str) -> dict:
    """读 MAA 自己 GUI 里的「基建换班」设置（读不到返回 {}）。"""
    return maa_gui_task(maa_dir, "InfrastTask")


# MAA App 在信用商店黑名单里**额外硬编码**的几个干员名（MAA.dll 里的 UTF-16 字符串）。
# GUI 只显示用户填的那几项，实际发给核心时会并上这三个；不补就会去信件物。
_MALL_DEFAULT_BLACKLIST = ("讯使", "嘉维尔", "坚雷")

_INFRAST_MODE = {
    # 取值来自 MAA 官方《集成文档》：0=Default(常规)、10000=Custom(自定义)、20000=Rotation(队列轮换)。
    # 2026-11-20 两个教训：① 核心要**数字枚举**，传 "rotation" 不报错但会静默按默认跑；
    # ② normal/custom 的数字我一开始也填错了（把 10000 当成常规），是对着文档才修对的。
    "normal": 0,
    "default": 0,
    "custom": 10000,
    "rotation": 20000,
}


def _facility_list(gui: dict) -> list[str]:
    """从 MAA 的 RoomList 取「启用的设施 + 原顺序」（缺 IsEnabled = 启用）。"""
    rooms = gui.get("RoomList") if isinstance(gui, dict) else None
    if not isinstance(rooms, list):
        return []
    out: list[str] = []
    for item in rooms:
        if not isinstance(item, dict):
            continue
        if item.get("IsEnabled") is False:
            continue
        room = str(item.get("Room") or "").strip()
        if room:
            out.append(room)
    return out

_INFRAST_KEYS = (
    ("OriginiumShardAutoReplenishment", "replenish"),
    ("DormFilterNotStationed", "dorm_notstationed_enabled"),
    ("ReceptionMessageBoard", "reception_message_board"),
    ("ReceptionClueExchange", "reception_clue_exchange"),
    ("SendClue", "reception_send_clue"),
    ("DormTrustEnabled", "dorm_trust_enabled"),
    ("ContinueTraining", "continue_training"),
    ("FiammettaRecoveryEnabled", "fiammetta_recovery_enabled"),
    ("UsePinusSylvestris", "use_pinus_sylvestris"),
    ("UsePerceptionInformation", "use_perception_information"),
    ("UseWorldlyPlight", "use_worldly_plight"),
    ("UseAbyssalHunter", "use_abyssal_hunter"),
)


def infrast_params(args, base: dict) -> dict:
    """内置默认 ← MAA App ← 「游戏」面板（越往后越优先）。"""
    params = dict(base)
    gui = maa_gui_task(getattr(args, "maa_dir", "") or "", "InfrastTask")
    if gui:
        mode = str(gui.get("Mode") or "").strip().lower()
        if mode in _INFRAST_MODE:
            params["mode"] = _INFRAST_MODE[mode]
        drones = str(gui.get("UsesOfDrones") or "").strip()
        if drones:
            params["drones"] = drones
        if "DormThreshold" in gui:
            try:
                params["threshold"] = round(float(gui["DormThreshold"]) / 100.0, 3)
            except (TypeError, ValueError):
                pass
        for src, dst in _INFRAST_KEYS:
            if src in gui:
                params[dst] = bool(gui[src])
        if any(k in gui for k in ("FiammettaTarget1", "FiammettaTarget2", "FiammettaTarget3")):
            targets = [
                str(gui.get(k) or "").strip()
                for k in ("FiammettaTarget1", "FiammettaTarget2", "FiammettaTarget3")
            ]
            params["fiammetta_targets"] = [t for t in targets if t]
        if isinstance(gui.get("RoomList"), list):
            params["facility"] = _facility_list(gui)
        if params.get("mode") == _INFRAST_MODE["custom"]:
            filename = str(gui.get("Filename") or "").strip()
            if filename:
                params["filename"] = filename
            plan_index = _int_of(gui, "PlanSelect")
            if plan_index is not None and plan_index >= 0:
                params["plan_index"] = plan_index
    ov = _overrides(args)
    mode = _text_of(ov, "infrast_mode").lower()
    if mode in _INFRAST_MODE:
        params["mode"] = _INFRAST_MODE[mode]
    drones = _text_of(ov, "infrast_drones")
    if drones:
        params["drones"] = drones
    return params


def _as_list(value) -> list[str]:
    """MAA 的 gui.new.json 里这几个字段类型不统一：
    StagePlan / PreserveTagList 存数组，FirstList / BlackList 存分号分隔的字符串。
    """
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return []
        for sep in (";", "；", ",", "，", "|"):
            if sep in text:
                return [part.strip() for part in text.split(sep) if part.strip()]
        return [text]
    return []


def _overrides(args) -> dict:
    """「游戏」面板里填的值；留空就是空 dict（= 全跟 MAA App）。"""
    raw = getattr(args, "overrides", "") or ""
    if isinstance(raw, dict):
        return raw
    try:
        data = json.loads(raw)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def _text_of(source: dict, key: str) -> str:
    return str(source.get(key) or "").strip()


def _split_list(text: str) -> list[str]:
    """逗号 / 中文逗号 / 分号 都认。"""
    value = str(text or "").replace("，", ",").replace("；", ",").replace(";", ",")
    return [part.strip() for part in value.split(",") if part.strip()]


def _int_of(gui: dict, key: str):
    try:
        return int(gui[key])
    except (KeyError, TypeError, ValueError):
        return None


def fight_params(args, base: dict) -> dict:
    """内置默认 ← MAA App ← 「游戏」面板（越往后越优先）。

    对应 MAA 的「理智作战」（不是「剩余理智」——那条 Veyra 目前不跑）。
    """
    params = dict(base)
    gui = maa_gui_task(getattr(args, "maa_dir", "") or "", "FightTask", "理智作战")
    if gui:
        stage_list = _as_list(gui.get("StagePlan"))
        if stage_list:
            params["stage"] = stage_list[0]
        medicine = _int_of(gui, "MedicineCount")
        params["medicine"] = (medicine or 0) if gui.get("UseMedicine") else 0
        stone = _int_of(gui, "StoneCount")
        params["stone"] = (stone or 0) if gui.get("UseStone") else 0
        if "EnableTimesLimit" in gui:
            limit = _int_of(gui, "TimesLimit")
            params["times"] = (limit or 0) if gui.get("EnableTimesLimit") else 2147483647
        series = _int_of(gui, "Series")
        if series is not None:
            params["series"] = series
        if gui.get("UseExpiringMedicine"):
            params["medicine_expire_days"] = _int_of(gui, "MedicineExpireDays") or 0
        else:
            params["medicine_expire_days"] = 0
        # 文档里 Fight 还有这几个字段，App 会带（缺了不影响刷图，但行为/上报不一致，
        # 其中 client_type 还关系到"游戏崩了自动重连继续刷"）
        params["server"] = "CN"
        params["client_type"] = str(getattr(args, "client_type", "") or "Official")
        params["report_to_penguin"] = True
        params["report_to_yituliu"] = True
        # penguin_id / yituliu_id 为空时**不发**（MAA App 就是这么发的，文档也标可选）
        if "IsDrGrandet" in gui:
            params["DrGrandet"] = bool(gui.get("IsDrGrandet"))
        # 指定掉落数量：只有 GUI 里开了"目标掉落"才发（文档：key=item_id, value=数量）
        if gui.get("EnableTargetDrop"):
            drop_id = str(gui.get("DropId") or "").strip()
            count = _int_of(gui, "DropCount") or 0
            if drop_id and count > 0:
                params["drops"] = {drop_id: count}
    ov = _overrides(args)
    stage = _text_of(ov, "fight_stage")
    if stage:
        params["stage"] = stage
    times = _int_of(ov, "fight_times")
    if times and times > 0:
        params["times"] = times
    medicine = _int_of(ov, "fight_medicine")
    if medicine and medicine > 0:
        params["medicine"] = medicine
    return params


def recruit_params(args, base: dict) -> dict:
    r"""内置默认 ← MAA App ← 「游戏」面板（越往后越优先）。

    2026-11-20：按 MAA App 实际发给核心的 payload 对齐（拿 E:\MAA\debug\asst.log 对的），
    补上 force_refresh / extra_tags_mode / first_tags / recruitment_time / 上报开关，
    并把 select/confirm 的推导改成 App 那样：confirm = 勾选的星级，select = 其中的 4 星以上。
    """
    params = dict(base)
    gui = maa_gui_task(getattr(args, "maa_dir", "") or "", "RecruitTask")
    if gui:
        times = _int_of(gui, "MaxTimes")
        if times is not None:
            params["times"] = times
        # confirm = 所有勾选的星级；select = 其中 4 星以上（App 实测 confirm=[3,4,5]、select=[4,5]）
        chosen = [level for level in (3, 4, 5, 6) if bool(gui.get(f"Level{level}Choose"))]
        if chosen:
            params["confirm"] = chosen
            params["select"] = [level for level in chosen if level >= 4]
        if "RefreshLevel3" in gui:
            params["refresh"] = bool(gui.get("RefreshLevel3"))
        if "ForceRefresh" in gui:
            params["force_refresh"] = bool(gui.get("ForceRefresh"))
        extra = _int_of(gui, "ExtraTagMode")
        if extra is not None:
            params["extra_tags_mode"] = extra
        first = _as_list(gui.get("Level3PreferTags"))
        if first or "PreferTagEnabled" in gui:
            params["first_tags"] = first if bool(gui.get("PreferTagEnabled", True)) else []
        tags = _as_list(gui.get("PreserveTagList"))
        if tags or "PreserveTagList" in gui:
            keep = bool(gui.get("PreserveTagEnabled", True))
            params["preserve_tags"] = tags if keep else []
        if "Level3RecruitmentPermitReserveEnabled" in gui:
            reserve = _int_of(gui, "Level3RecruitmentPermitReserve") or 0
            params["level3_recruitment_permit_reserve"] = (
                reserve if bool(gui.get("Level3RecruitmentPermitReserveEnabled")) else 0
            )
        # 招募时长：App 发的是 {"3":540,"4":540,"5":540,"6":540}
        params["recruitment_time"] = {
            str(level): (_int_of(gui, f"Level{level}Time") or 540)
            for level in (3, 4, 5, 6)
        }
        # 这几个 App 默认就发（GUI 里没单独暴露），保持与之一致
        params.setdefault("set_time", True)
        params.setdefault("server", "CN")
        params.setdefault("report_to_penguin", True)
        params.setdefault("penguin_id", "")
        params.setdefault("report_to_yituliu", True)
        params.setdefault("yituliu_id", "")
    ov = _overrides(args)
    times = _int_of(ov, "recruit_times")
    if times and times > 0:
        params["times"] = times
    tags = _split_list(_text_of(ov, "recruit_preserve"))
    if tags:
        params["preserve_tags"] = tags
    return params


def mall_params(args, base: dict) -> dict:
    r"""内置默认 ← MAA App ← 「游戏」面板（越往后越优先）。

    2026-11-20：按 App 实际 payload 补齐 only_buy_discount / reserve_max_credit /
    credit_fight / formation_index / force_shopping_if_credit_full。
    """
    params = dict(base)
    gui = maa_gui_task(getattr(args, "maa_dir", "") or "", "MallTask")
    if gui:
        for src, dst in (
            ("Shopping", "shopping"),
            ("VisitFriends", "visit_friends"),
            ("OnlyBuyDiscount", "only_buy_discount"),
            ("ReserveMaxCredit", "reserve_max_credit"),
            ("CreditFight", "credit_fight"),
        ):
            if src in gui:
                params[dst] = bool(gui[src])
        formation = _int_of(gui, "CreditFightFormation")
        if formation is not None:
            params["formation_index"] = formation
        first = _as_list(gui.get("FirstList"))
        if first:
            params["buy_first"] = first
        black = _as_list(gui.get("BlackList"))
        if black or "BlackList" in gui:
            # MAA App 会在这份黑名单后面**再补三个干员名**（讯使/嘉维尔/坚雷），
            # 那三个是硬编码在 MAA.dll 里的默认值（GUI 里看不到）。
            # 为和 App 行为一致，这里也补上；MAA 以后改了这里可能要多一个。
            params["blacklist"] = list(dict.fromkeys([*black, *_MALL_DEFAULT_BLACKLIST]))
        # App 实际发的就是 True（GUI 里没有这个开关，是它内部默认），
        # 文档的缺省是 false —— 以 App 的实际行为为准，否则信用溢出时购买行为会不同。
        params["force_shopping_if_credit_full"] = True
    ov = _overrides(args)
    first = _split_list(_text_of(ov, "mall_first"))
    if first:
        params["buy_first"] = first
    black = _split_list(_text_of(ov, "mall_blacklist"))
    if black:
        params["blacklist"] = black
    return params


def award_params(args, base: dict) -> dict:
    """内置默认 + MAA GUI 的「领取奖励」（GUI 优先）。

    2026-11-20：App 的 payload 里还有 recruit（= GUI 的 FreeGacha）和 signinevent
    （= GUI 的 SignInEvent），以前漏了。
    """
    params = dict(base)
    gui = maa_gui_task(getattr(args, "maa_dir", "") or "", "AwardTask")
    if not gui:
        return params
    for src, dst in (
        ("Award", "award"),
        ("Mail", "mail"),
        ("Orundum", "orundum"),
        ("Mining", "mining"),
        ("SpecialAccess", "specialaccess"),
        ("FreeGacha", "recruit"),
        ("SignInEvent", "signinevent"),
    ):
        if src in gui:
            params[dst] = bool(gui[src])
    return params


def build_tasks(args) -> list[tuple[str, dict]]:
    wanted = [w.strip() for w in (args.tasks or "").split(",") if w.strip()]
    stage = args.stage or ""
    client = args.client_type or "Official"
    start_game = str(getattr(args, "start_game", "1")).lower() not in ("0", "false", "no", "")
    plan = [
        ("startup", "StartUp", {"client_type": client, "start_game_enabled": start_game}),
        (
            "fight",
            "Fight",
            fight_params(
                args,
                {
                    # 以下缺省值对齐 MAA 集成文档（只在读不到 MAA 配置时才会用到）
                    "stage": stage,
                    "medicine": 0,
                    "medicine_expire_days": 0,
                    "stone": 0,
                    "times": 2147483647,
                    "series": 1,
                    "report_to_penguin": False,
                },
            ),
        ),
        (
            "recruit",
            "Recruit",
            recruit_params(
                args,
                {
                    "select": [],
                    "confirm": [],
                    "refresh": False,
                    "times": 0,
                    "set_time": True,
                    "expedite": False,
                    "extra_tags_mode": 0,
                    "preserve_tags": [],
                },
            ),
        ),
        (
            "infrast",
            "Infrast",
            infrast_params(
                args,
                {
                    "facility": [
                        "Mfg",
                        "Trade",
                        "Control",
                        "Power",
                        "Reception",
                        "Office",
                        "Dorm",
                    ],
                    # 0 = Default(常规)；显式写，免得核心缺省时行为不明
                    "mode": 0,
                    "drones": "_NotUse",
                    "threshold": 0.3,
                    "replenish": False,
                    "dorm_notstationed_enabled": False,
                    "reception_message_board": True,
                    "reception_clue_exchange": True,
                    "reception_send_clue": True,
                },
            ),
        ),
        (
            "mall",
            "Mall",
            mall_params(
                args,
                {
                    "shopping": True,
                    "visit_friends": True,
                    "buy_first": [],
                    "blacklist": [],
                    "force_shopping_if_credit_full": False,
                    "only_buy_discount": False,
                    "reserve_max_credit": False,
                    "credit_fight": False,
                    "formation_index": 0,
                },
            ),
        ),
        (
            "award",
            "Award",
            award_params(
                args,
                {
                    "award": True,
                    "mail": False,
                    "recruit": False,
                    "orundum": False,
                    "mining": False,
                    "specialaccess": False,
                    "signinevent": False,
                },
            ),
        ),
    ]
    if not wanted:
        return [(n, t, p) for n, t, p in plan]
    pick = [(n, t, p) for n, t, p in plan if n in wanted]
    return pick or [(n, t, p) for n, t, p in plan]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--maa-dir", required=True)
    ap.add_argument("--mode", default="pc")
    ap.add_argument("--window-title", default="明日方舟")
    ap.add_argument("--exclude-exe", default="MAA.exe")
    ap.add_argument("--client-type", default="Official")
    ap.add_argument("--stage", default="")
    ap.add_argument("--start-game", default="1")
    ap.add_argument("--adb-path", default="adb.exe")
    ap.add_argument("--adb-address", default="127.0.0.1:16384")
    ap.add_argument("--adb-config", default="MuMuEmulator12")
    ap.add_argument("--tasks", default="")
    ap.add_argument("--user-dir", default="")
    # 「游戏」面板里填的值（JSON）。留空 = 全部跟 MAA App 的配置走。
    ap.add_argument("--overrides", default="")
    ap.add_argument("--status", action="store_true")
    args = ap.parse_args()

    lib = load_core(args.maa_dir)
    version = (lib.AsstGetVersion() or b"").decode("utf-8", "replace")
    emit(t="version", version=version)

    if args.status:
        emit(t="integrity", value=self_integrity())
        rows = list_windows()
        maa_gui = [w for w in rows if (w["exe"] or "").lower() == "maa.exe"]
        emit(
            t="maa_gui",
            running=bool(maa_gui),
            windows=[{"hwnd": w["hwnd"], "title": w["title"], "pid": w["pid"]} for w in maa_gui],
        )
        if args.mode == "adb":
            text = adb_devices(args.adb_path, args.adb_address)
            emit(t="adb", output=text[:800])
        else:
            pick = pick_window(rows, args.window_title, args.exclude_exe)
            near = [
                {"hwnd": w["hwnd"], "title": w["title"], "exe": w["exe"]}
                for w in rows
                if args.window_title in w["title"] or (w["exe"] or "").lower() == "maa.exe"
            ]
            emit(t="windows", picked=pick, candidates=near)
        return 0

    if args.user_dir:
        os.makedirs(args.user_dir, exist_ok=True)
        lib.AsstSetUserDir(args.user_dir.encode("utf-8"))
    if not lib.AsstLoadResource(args.maa_dir.encode("utf-8")):
        fail("AsstLoadResource 失败：资源加载不了")
    # MAA 热更新的活动关卡与任务覆盖放在 <maa_dir>\cache\resource 下；
    # 官方 App 会二次调用 AsstLoadResource(<maa_dir>\cache) 叠加，否则热更活动关会被核心拒掉。
    cache_dir = os.path.join(args.maa_dir, "cache")
    if os.path.isdir(os.path.join(cache_dir, "resource")):
        lib.AsstLoadResource(cache_dir.encode("utf-8"))

    events: list[dict] = []
    done_flag = {"all": False, "chains": [], "battles": 0}

    CB = ctypes.CFUNCTYPE(None, ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p)

    @CB
    def on_msg(code, details, _arg):
        text = (details or b"").decode("utf-8", "replace")
        try:
            data = json.loads(text)
        except ValueError:
            data = {"raw": text[:400]}
        emit(t="cb", code=int(code), data=data)
        fold_callback(code, data, done_flag)

    ptr = lib.AsstCreateEx(on_msg, None)
    if not ptr:
        fail("AsstCreateEx 失败")

    try:
        if args.mode == "adb":
            ok = lib.AsstConnect(
                ptr,
                args.adb_path.encode("utf-8"),
                args.adb_address.encode("utf-8"),
                args.adb_config.encode("utf-8"),
            )
            emit(t="connected" if ok else "connect_failed",
                 adb=args.adb_path, address=args.adb_address, config=args.adb_config)
            if not ok:
                fail(f"连不上 {args.adb_address}（adb 没起来 / 地址不对 / 模拟器没开）")
        else:
            rows = list_windows()
            maa_gui = next(
                (w for w in rows if (w["exe"] or "").lower() == "maa.exe"), None
            )
            if maa_gui:
                fail(
                    f"MAA 正开着（pid={maa_gui['pid']}，标题 {maa_gui['title'][:40]!r}）。"
                    "它和我会抢同一个游戏窗口，两边一起发按键必然乱——先在托盘里退出 MAA，再让我跑。"
                )
            pick = pick_window(rows, args.window_title, args.exclude_exe)
            if not pick:
                near = [
                    f"{w['exe']}:{w['title'][:40]}"
                    for w in rows
                    if args.window_title in w["title"]
                    or "arknights" in (w["exe"] or "").lower()
                ]
                fail(
                    f"没找到游戏窗口（标题要等于或开头于「{args.window_title}」，"
                    f"且 exe 不是 {args.exclude_exe}）。相近的窗口：{'；'.join(near) or '一个都没有'}"
                    "——客户端没开？"
                )
            hwnd, title = pick["hwnd"], pick["title"]
            ok = lib.AsstAttachWindow(
                ptr, ctypes.c_void_p(hwnd), SCREENCAP_WIN32, MOUSE_WIN32, KEYBOARD_WIN32
            )
            emit(t="attached" if ok else "attach_failed", hwnd=hwnd, title=title,
                 exe=pick["exe"])
            if not ok:
                il = self_integrity()
                fail(
                    f"挂窗口失败（hwnd={hwnd}, exe={pick['exe']}, title={title!r}），"
                    f"当前进程完整性={il}。PC 客户端要管理员权限（MAA 自己就是以管理员运行的）；"
                    "要么把 Veyra 用管理员身份启动，要么把连接方式改成 adb 去连 MuMu。"
                )

        ids = []
        for name, task_type, params in build_tasks(args):
            # 把**最终解析出来的参数**发回去：用户在面板上分不清"跟 MAA"还是"自己的默认"，
            # 也不知道 MAA App 那边改了有没有生效（2026-11-20 用户就为此困惑过）。
            emit(t="params", name=name, type=task_type, params=params)
            tid = lib.AsstAppendTask(
                ptr, task_type.encode("utf-8"),
                json.dumps(params, ensure_ascii=False).encode("utf-8"),
            )
            if tid == 0:
                fail(f"任务 {task_type} 没加上（参数被核心拒了）")
            ids.append(tid)
            emit(t="task_added", name=name, type=task_type, id=tid)
        emit(t="tasks", ids=ids)

        if not lib.AsstStart(ptr):
            fail("AsstStart 失败")
        emit(t="started")
        t0 = time.time()

        while lib.AsstRunning(ptr):
            if done_flag["all"]:
                break
            time.sleep(1.0)
        elapsed = round(time.time() - t0, 1)
        # 宽限：`AsstRunning` 翻 False 与最后那条 AllTasksCompleted 回调可能只差零点几秒。
        # 2026-11-21 实测：AllTasksCompleted 在 15:01:12.703 到，1 秒轮询的循环
        # 在 12.7~13.7 之间就退出了；不等这 2 秒，照样会把「跑完了」读成「跑了一半」。
        grace = time.time() + 2.0
        while not done_flag["all"] and time.time() < grace:
            time.sleep(0.05)
        emit(t="done", completed=bool(done_flag["all"]), seconds=elapsed,
             chains=done_flag["chains"], battles=int(done_flag.get("battles") or 0))
        return 0
    finally:
        try:
            lib.AsstStop(ptr)
        except Exception:
            pass
        try:
            lib.AsstDestroy(ptr)
        except Exception:
            pass


if __name__ == "__main__":
    sys.exit(main())

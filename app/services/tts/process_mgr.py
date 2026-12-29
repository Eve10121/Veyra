r"""TTS 配置读写、本地 GPT-SoVITS 进程生命周期与端口清理。"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from pathlib import Path

from paths import DATA_DIR

from .synthesizer import health
from .text_cache import CACHE_DIR, MAX_CHARS, logger


def _pkg_attr(name: str, default):
    """兼容测试直接对 services.tts.<name> 做 monkeypatch。"""
    pkg = sys.modules.get("services.tts")
    return getattr(pkg, name, default) if pkg is not None else default


# —— 可选的推理配置 ——
# 一个 yaml 就是一套模型组合；面板给个下拉，省得手打文件名。
_YAML_VERSION = re.compile(r"^\s*version:\s*(\S+)", re.M)
_YAML_VITS = re.compile(r"^\s*vits_weights_path:\s*(.+?)\s*$", re.M)


def list_variants(home: str) -> list[dict]:
    """列出 GPT-SoVITS 目录下的 tts_infer*.yaml，顺带读出用了什么版本/权重。"""
    root = Path(home) if home else None
    if root is None or not root.is_dir():
        return []
    found: list[dict] = []
    for path in sorted(root.glob("tts_infer*.yaml")):
        try:
            text = path.read_text(encoding="utf-8-sig")
        except OSError:
            continue
        version = (_YAML_VERSION.search(text) or [None, ""])[1] if _YAML_VERSION.search(text) else ""
        vits = ""
        match = _YAML_VITS.search(text)
        if match:
            vits = Path(match.group(1).strip().strip("'\"")).name
        found.append({"name": path.name, "version": version, "weights": vits})
    return found


# —— 配置 ——
# 单独放一个文件，不进 .env 也不动内核的 Settings：
# 这是「怎么念」的事，属于这一层的实现细节。

CONFIG_FILE = DATA_DIR / "config" / "tts.json"

DEFAULTS: dict[str, object] = {
    "backend": "off",           # off | gpt_sovits | system | cloud
    "mode": "click",            # click = 点她的消息才念 | auto = 回复到了直接念
    # 点消息时念多少（2026-12-01）：
    #   line  = 只念点的那一条气泡（原来的行为）
    #   reply = 念这条回复的整段（同一轮拆成好几条时，避免只念半句）
    "click_scope": "line",
    "endpoint": "http://127.0.0.1:9880",
    "ref_audio": "",            # 参考音频的绝对路径
    "ref_text": "",             # 参考音频里说的那句话
    "ref_lang": "ja",
    "text_lang": "zh",
    "max_chars": MAX_CHARS,
    # 自动拉起本地服务（不装 GPT-SoVITS 的人这三项留空就行）
    "autostart": True,
    "home": "",                 # GPT-SoVITS 目录（含 api_v2.py）
    "python": "",               # 它自带的 python.exe
    "server_config": "tts_infer_v4.yaml",
    # —— 云端 TTS ——
    # style=openai：POST {base}/audio/speech，直接返回音频字节（OpenAI / 中转站）
    # style=qwen  ：千问AI平台 DashScope 风格，先返回一个音频 URL 再下载
    "cloud_style": "openai",
    "cloud_base_url": "https://anyaigc.ai/v1",
    "cloud_model": "gpt-4o-mini-tts",
    "cloud_voice": "alloy",
    # 情绪 → 音色（2026-11-30）：只填想区分的，留空/缺省 = 用 cloud_voice。
    # 例如 {"sad": "qwen-audio-3.1-tts-flash-bailian-xxxx"}
    "emotion_voices": {},
    "cloud_api_key": "",
    # BreezeBlue 使用固定的官方接口，切换时不借用其他平台的密钥和音色。
    "breezeblue_api_key": "",
    "breezeblue_voice": "",
    "breezeblue_model": "",
    "breezeblue_instructions": "",
}

_BACKENDS = ("off", "gpt_sovits", "system", "cloud")
_CLOUD_STYLES = ("openai", "qwen", "breezeblue")
_MODES = ("click", "auto")
_CLICK_SCOPES = ("line", "reply")


def load_config() -> dict:
    """读配置，缺项用默认值补齐；坏文件当没配过。"""
    data = dict(DEFAULTS)
    cfg_file = _pkg_attr("CONFIG_FILE", CONFIG_FILE)
    try:
        # utf-8-sig：用记事本/PowerShell 存过的文件会带 BOM，带 BOM 时 json 会解析失败，
        # 而失败又被当成「没配过」静默回退默认值——那是最难查的一类问题
        raw = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return data
    if not isinstance(raw, dict):
        return data
    for key in DEFAULTS:
        if key in raw:
            data[key] = raw[key]
    if data["backend"] not in _BACKENDS:
        data["backend"] = "off"
    if data.get("mode") not in _MODES:
        data["mode"] = "click"
    if data.get("click_scope") not in _CLICK_SCOPES:
        data["click_scope"] = "line"
    data["autostart"] = bool(data.get("autostart"))
    try:
        data["max_chars"] = max(20, min(400, int(data["max_chars"])))
    except (TypeError, ValueError):
        data["max_chars"] = MAX_CHARS
    # 情绪 → 音色：只收「非空字符串 → 非空字符串」，坏值直接丢（别让一条坏配置拖垮朗读）
    voices = data.get("emotion_voices")
    if not isinstance(voices, dict):
        voices = {}
    data["emotion_voices"] = {
        str(key).strip().lower(): str(value).strip()
        for key, value in voices.items()
        if str(key).strip() and str(value).strip()
    }
    return data


def voice_for(emotion: str, cfg: dict) -> str:
    """这一句用哪个音色：情绪配了专门音色就用它，否则回主音色。

    只认模型明确带的标签（`[[emotion:sad]]`），关键词猜出来的情绪不参与音色路由 ——
    猜错的代价是「语气和音色对不上」，比不变还怪。
    """
    if (cfg or {}).get("cloud_style") == "breezeblue":
        return str(cfg.get("breezeblue_voice") or "").strip()
    fallback = str((cfg or {}).get("cloud_voice") or "").strip()
    key = str(emotion or "").strip().lower()
    if not key:
        return fallback
    voices = (cfg or {}).get("emotion_voices")
    if not isinstance(voices, dict):
        return fallback
    mapped = str(voices.get(key) or "").strip()
    return mapped or fallback


def save_config(updates: dict) -> tuple[bool, str, dict]:
    """校验并保存。返回 (成功?, 错误, 新配置)。"""
    current = load_config()
    before = dict(current)   # 用来判断「模型配置是不是真的变了」
    for key, value in (updates or {}).items():
        if key not in DEFAULTS:
            return False, f"不认识的字段：{key}", current
        if key == "backend":
            if value not in _BACKENDS:
                return False, "backend 只能是 off / gpt_sovits / system / cloud", current
            current[key] = value
        elif key == "mode":
            if value not in _MODES:
                return False, "mode 只能是 click / auto", current
            current[key] = value
        elif key == "click_scope":
            if value not in _CLICK_SCOPES:
                return False, "click_scope 只能是 line / reply", current
            current[key] = value
        elif key == "autostart":
            current[key] = bool(value)
        elif key == "max_chars":
            try:
                current[key] = max(20, min(400, int(value)))
            except (TypeError, ValueError):
                return False, "max_chars 要是数字", current
        elif key in ("cloud_api_key", "breezeblue_api_key"):
            # 页面拿到的是打码值（…abcd）；留空或原样回传都算「不修改」，
            # 否则一保存就把真 key 覆盖成 "…abcd" 了
            text = str(value or "").strip()
            if not text or text.startswith("…"):
                continue
            current[key] = text
        elif key == "cloud_style":
            if value not in _CLOUD_STYLES:
                return False, "cloud_style 只能是 " + " / ".join(_CLOUD_STYLES), current
            current[key] = value
        elif key == "emotion_voices":
            if not isinstance(value, dict):
                return False, "emotion_voices 要是对象（情绪 → 音色 ID）", current
            current[key] = {
                str(k).strip().lower(): str(v).strip()
                for k, v in value.items()
                if str(k).strip() and str(v).strip()
            }
        else:
            current[key] = str(value or "").strip()

    if current["backend"] == "gpt_sovits":
        ref = str(current.get("ref_audio") or "")
        if not ref:
            return False, "用 GPT-SoVITS 必须填参考音频", current
        if not Path(ref).is_file():
            return False, f"参考音频不存在：{ref}", current
        if not str(current.get("ref_text") or "").strip():
            return False, "参考音频必须有对应的文字（否则克隆会跑偏）", current
        if not str(current.get("endpoint") or "").startswith(("http://", "https://")):
            return False, "endpoint 要以 http:// 开头", current
        if current.get("autostart"):
            home = str(current.get("home") or "")
            exe = str(current.get("python") or "")
            if not home or not (Path(home) / "api_v2.py").is_file():
                return False, f"自动拉起需要填对目录（要有 api_v2.py）：{home or '(空)'}", current
            if not exe or not Path(exe).is_file():
                return False, f"自动拉起需要填对 python.exe：{exe or '(空)'}", current

    if current["backend"] == "cloud" and current["cloud_style"] == "breezeblue":
        if not current["breezeblue_api_key"]:
            return False, "请填写 BreezeBlue API Key", current
        if not voice_for("", current):
            return False, "请填写 BreezeBlue 音色 ID，或先获取音色再选择", current
    elif current["backend"] == "cloud":
        base = str(current.get("cloud_base_url") or "")
        if not base.startswith(("http://", "https://")):
            return False, "云端接口地址要以 http:// 或 https:// 开头", current
        if not str(current.get("cloud_model") or "").strip():
            return False, "云端 TTS 要填模型名（比如 gpt-4o-mini-tts）", current
        if not str(current.get("cloud_api_key") or "").strip():
            return False, "云端 TTS 要填 API Key", current

    changed_model = any(
        before.get(k) != current.get(k) for k in ("server_config", "home", "python")
    )
    cfg_file = _pkg_attr("CONFIG_FILE", CONFIG_FILE)
    try:
        cfg_file.parent.mkdir(parents=True, exist_ok=True)
        tmp = cfg_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(current, ensure_ascii=False, indent=1), encoding="utf-8")
        tmp.replace(cfg_file)
    except OSError as exc:
        logger.exception("语音配置写入失败")
        return False, f"配置没写进 data\\config：{exc}", current
    if changed_model and current["backend"] == "gpt_sovits":
        logger.info("模型配置变了，重启语音服务")
        threading.Thread(target=_restart, args=(current,), name="tts-restart", daemon=True).start()
    return True, "", current


def _restart(cfg: dict) -> None:
    """换模型后自动重启：先关掉我们起的那个，再按新配置起。

    服务如果是用户手动起的（managed=False），我们只能如实告诉他需要手动重启——
    自作主张去杀一个不是自己拉起来的进程是不对的。
    """
    state = server_state()
    if state["state"] == "ready" and not state["managed"]:
        msg = "配置已保存，但当前语音服务不是应用拉起的，要手动重启它才会用新模型"
        logger.warning(msg)
        with _LOCK:
            _SERVER["note"] = msg
        return
    with _LOCK:
        _SERVER["note"] = ""
    stop_server()
    ensure_started(cfg)


def status() -> dict:
    """给页面看的：开关、后端、参考音频、服务在不在。"""
    cfg = load_config()
    reachable = False
    if cfg["backend"] == "gpt_sovits" and cfg.get("endpoint"):
        reachable = health(str(cfg["endpoint"]))
    return {
        "backend": cfg["backend"],
        "mode": cfg.get("mode", "click"),
        # 点消息时念这条还是念整段（2026-12-01）
        "click_scope": cfg.get("click_scope", "line"),
        "autostart": bool(cfg.get("autostart")),
        "endpoint": cfg.get("endpoint", ""),
        "ref_audio": cfg.get("ref_audio", ""),
        "ref_text": cfg.get("ref_text", ""),
        "ref_lang": cfg.get("ref_lang", "ja"),
        "text_lang": cfg.get("text_lang", "zh"),
        "max_chars": cfg.get("max_chars", MAX_CHARS),
        "reachable": reachable,
        "cached": len(list(CACHE_DIR.glob("*.wav"))) if CACHE_DIR.is_dir() else 0,
        "server": server_state(reachable),
        "variants": list_variants(str(cfg.get("home") or "")),
    }


# —— 本地合成服务的生命周期 ——
# 只负责我们自己拉起来的那个进程；别人手动起的，我们不去碰（也不去关）。

_LOCK = threading.Lock()
_SERVER: dict[str, object] = {"proc": None, "state": "idle", "error": "", "since": 0.0}
# 状态：idle（没起过）| starting | ready | failed | stopped

LAUNCH_TIMEOUT = 240.0  # 冷启动 40~60 秒，v4 还要编 CUDA graph，给足余量


def mark_starting() -> None:
    """同步把状态切到 starting，免得启动线程还没跑就返回一个过期的 ready。"""
    with _LOCK:
        _SERVER.update({"state": "starting", "error": "", "since": time.time()})


def server_state(reachable: bool | None = None) -> dict:
    """当前服务状态。`reachable` 传了就用来纠正过期的 ready——
    进程可能已经死了，但字典里还留着上次的成功。"""
    proc = _SERVER.get("proc")
    alive = bool(proc is not None and getattr(proc, "poll", lambda: 1)() is None)
    state = str(_SERVER["state"])
    if state == "ready" and reachable is False and not alive:
        state = "stopped"
    return {
        "state": state,
        "pid": int(getattr(proc, "pid", 0) or 0) if alive else 0,
        "error": _SERVER["error"],
        "managed": alive,
        "note": str(_SERVER.get("note") or ""),
    }


def _spawn(cfg: dict):
    home = str(cfg.get("home") or "")
    exe = str(cfg.get("python") or "")
    conf = str(cfg.get("server_config") or "tts_infer_v4.yaml")
    # GPT-SoVITS 会把「当前生效的配置」回写进启动时用的那个 yaml。直接用它自己的
    # 文件，预设会被运行时状态覆盖（我们就遇到过 v4 被写成 v2）。
    # 所以每次启动都从源预设复制一份到我们自己的缓存目录，交给它写那份副本。
    src = Path(home) / conf
    if not src.is_file():
        raise FileNotFoundError(f"找不到推理配置：{src}")
    active = CACHE_DIR / "active-infer.yaml"
    active.parent.mkdir(parents=True, exist_ok=True)
    active.write_bytes(src.read_bytes())
    cmd = [exe, "api_v2.py", "-a", "127.0.0.1", "-p", "9880", "-c", str(active)]
    flags = 0
    if os.name == "nt":
        # 不要弹黑框：这套是后台服务，用户只看窗口
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    logger.info("拉起语音服务：%s（工作目录 %s）", " ".join(cmd), home)
    # 给它一个我们自己的临时目录：系统 TMP 在某些受限环境里不可写，
    # 这时候 torch/tempfile 会在 import 阶段就抛 "No usable temporary directory"
    tmp_dir = DATA_DIR / "cache" / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    # 子进程的 stdout 是文件（非终端）→ 默认块缓冲；被 kill 时缓冲全丢，
    # 日志就成了一张白纸。强制不缓冲，出问题才有东西可看。
    env["PYTHONUNBUFFERED"] = "1"
    env.update({"TMP": str(tmp_dir), "TEMP": str(tmp_dir), "TMPDIR": str(tmp_dir)})
    # 子进程的输出一定要留住：它起不来的时候，只有这份日志能说明原因
    log_dir = DATA_DIR / "logs"
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "tts-server.log"
    stream = open(log_path, "ab", buffering=0)
    stream.write(f"\n\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} 启动 =====\n".encode("utf-8"))
    return subprocess.Popen(  # noqa: S603 - 参数来自用户自己的配置
        cmd,
        cwd=home or None,
        stdout=stream,
        stderr=stream,
        creationflags=flags,
        env=env,
    )


# 走系统外壳启动：新进程的父进程是 explorer，不是我们。
# 某些受限会话（远程工具拉起的进程树）里，Popen 出来的子进程会被连带限制/回收，
# 这条路能绕开——代价是我们不再拥有它的进程句柄。

_SHELL_MARKER = CACHE_DIR / "shell-service.pid"
# 2026-10-25 实测：正常冷启动到第 35 秒时子进程已占 747 MB 且仍在加载，被这条
# 阈值当成「没起来」误杀；交接文档记录的首次启动本身就要 40~60 秒。改成 120 秒
# 留一倍余量——「进程树受限」那种永远不监听的情况仍然会触发（总超时 240 秒，
# 换外壳之后还够再起一次）。
SHELL_FALLBACK_AFTER = 120.0


def _shell_script(home: str, exe: str, active: Path, log_path: Path, tmp_dir: Path) -> str:
    """生成交给 wscript 的启动脚本（纯函数，方便单独验证语法）。

    引号一律用 Chr(34) 拼，不在 VBScript 字符串里双写。旧版生成出来是 sh.Run
    后面跟着三个连续双引号再接路径，cscript 直接报「语句未结束」，从没执行过。
    外层那对引号是给 cmd 的：命令行里引号超过两个且含空格路径时，cmd /c 会
    剥掉首尾各一个引号，所以整体再包一层（cmd /c ""<exe>" args "…" 2>&1"）。

    TMP/TEMP 必须在这里重新指一次：走外壳时子进程继承的是 wscript 的环境，
    而应用自己的 TEMP 是 C:\\Users\\...\\AppData\\Local\\Temp —— 低完整性进程
    写不进去，torchmetrics 一 import 就抛「No usable temporary directory」。
    """
    body = (
        'cmd = "cmd /c " & q & q & "' + exe + '" & q'
        ' & " api_v2.py -a 127.0.0.1 -p 9880 -c " & q & "' + str(active) + '" & q'
        ' & " >> " & q & "' + str(log_path) + '" & q & " 2>&1" & q'
    )
    return (
        'Set sh = CreateObject("WScript.Shell")\r\n'
        f'sh.Environment("PROCESS")("TMP") = "{tmp_dir}"\r\n'
        f'sh.Environment("PROCESS")("TEMP") = "{tmp_dir}"\r\n'
        f'sh.Environment("PROCESS")("TMPDIR") = "{tmp_dir}"\r\n'
        'sh.Environment("PROCESS")("PYTHONUNBUFFERED") = "1"\r\n'
        f'sh.CurrentDirectory = "{home}"\r\n'
        "q = Chr(34)\r\n"
        f"{body}\r\n"
        "sh.Run cmd, 0, False\r\n"
    )


def _shell_launch(cfg: dict) -> bool:
    """用「资源管理器/外壳」启动服务，返回是否成功发出请求。"""
    home = str(cfg.get("home") or "")
    exe = str(cfg.get("python") or "")
    conf = str(cfg.get("server_config") or "")
    src = Path(home) / conf
    if not src.is_file():
        logger.warning("外壳启动失败：找不到 %s", src)
        return False
    active = CACHE_DIR / "active-infer.yaml"
    active.parent.mkdir(parents=True, exist_ok=True)
    active.write_bytes(src.read_bytes())
    log_path = DATA_DIR / "logs" / "tts-server.log"
    log_path.parent.mkdir(parents=True, exist_ok=True)

    # .vbs 让窗口完全不出现；//B 让 wscript 出错时也不弹窗。
    vbs = CACHE_DIR / "start-service.vbs"
    tmp_dir = DATA_DIR / "cache" / "tmp"
    tmp_dir.mkdir(parents=True, exist_ok=True)
    vbs.write_text(
        _shell_script(str(Path(home)), exe, active, log_path, tmp_dir), encoding="utf-8"
    )
    # 不用 os.startfile：它走 ShellExecute，在有些环境下会一直不返回，把调用它的
    # 线程（tts-boot）卡死——2026-10-25 就这样卡了 4 分钟以上，state 永远停在
    # starting，连 240 秒超时都没执行到。
    wscript = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "wscript.exe"
    try:
        subprocess.Popen(  # noqa: S603 - 参数全部来自本地配置，不是外部输入
            [str(wscript), "//B", str(vbs)],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError as exc:
        logger.warning("外壳启动失败：%s", exc)
        return False
    logger.info("已改用外壳方式启动语音服务（wscript //B，不受调用者进程树限制）")
    # 外壳启动拿不到进程句柄，退出时只能按端口反查（见 stop_server，2026-11-27）
    _SERVER["shell"] = True
    _SERVER["port"] = _endpoint_port(cfg)
    return True


def ensure_started(cfg: dict | None = None, timeout: float = LAUNCH_TIMEOUT) -> dict:
    """确保服务在跑：已经在跑就立刻返回，否则拉起来并等它就绪。

    这个过程要几十秒，所以只应该在线程里调（页面轮询 status 看进度）。
    """
    cfg = cfg or load_config()
    endpoint = str(cfg.get("endpoint") or "")
    if endpoint and health(endpoint):
        with _LOCK:
            if _SERVER["state"] != "ready":
                _SERVER.update({"state": "ready", "error": "", "since": time.time()})
        return server_state()

    with _LOCK:
        since = float(_SERVER.get("since") or 0)
        stale = (
            _SERVER["state"] == "starting"
            and since > 0
            and time.time() - since > timeout + 60
        )
        if _SERVER["state"] == "starting" and not stale:
            # 已经有人在起，别重复拉
            already = True
        else:
            if stale:
                # 2026-10-25：启动线程被 os.startfile 卡死过，state 永远停在
                # starting，界面上再点「启动服务」会被当成「已经有人在起」而干等。
                logger.warning(
                    "上一次启动停在 starting 已超过 %.0f 秒，重新拉起", time.time() - since
                )
            already = False
            _SERVER.update({"state": "starting", "error": "", "since": time.time()})
    if not already:
        try:
            proc = _spawn(cfg)
        except Exception as exc:  # noqa: BLE001 - 起不来就是失败，页面要能看到原因
            logger.exception("语音服务启动失败")
            with _LOCK:
                _SERVER.update({"state": "failed", "error": f"启动失败：{exc}"})
            return server_state()
        with _LOCK:
            _SERVER["proc"] = proc

    deadline = time.time() + timeout
    started_at = time.time()
    switched = False
    while time.time() < deadline:
        # Popen 起的进程迟迟不监听：很可能被调用者的进程树限制了，换外壳方式再来一次
        if not switched and time.time() - started_at > SHELL_FALLBACK_AFTER:
            proc = _SERVER.get("proc")
            if proc is not None and proc.poll() is None and not health(endpoint, timeout=1.0):
                logger.info("Popen 起的服务 %.0f 秒没监听，改用外壳方式", SHELL_FALLBACK_AFTER)
                try:
                    proc.terminate()
                except OSError:
                    pass
                with _LOCK:
                    _SERVER["proc"] = None
                switched = _shell_launch(cfg)
                started_at = time.time()
        if health(endpoint, timeout=1.0):
            with _LOCK:
                _SERVER.update({"state": "ready", "error": ""})
            logger.info("语音服务就绪")
            return server_state()
        proc = _SERVER.get("proc")
        if proc is not None and proc.poll() is not None:
            with _LOCK:
                _SERVER.update({"state": "failed", "error": f"进程退出（返回码 {proc.returncode}），看安装目录的日志"})
            return server_state()
        time.sleep(1.0)

    # 超时不等于失败：进程还活着就说明它在加载（大模型 + CUDA graph 可能很久）。
    # 这时候标记 failed 会误导用户去重启，反而打断正在进行的加载。
    proc = _SERVER.get("proc")
    if proc is not None and proc.poll() is None:
        with _LOCK:
            _SERVER.update(
                {
                    "state": "starting",
                    "note": f"已经等了 {timeout:.0f} 秒还没就绪。一直这样请双击 tools\\\\start-tts.bat 手动启动（它不依赖本程序的进程树）",
                }
            )
        logger.warning("语音服务仍在加载（超时 %.0f 秒，进程还活着）", timeout)
    else:
        with _LOCK:
            _SERVER.update({"state": "failed", "error": f"等了 {timeout:.0f} 秒还没就绪，进程已退出"})
    return server_state()


def _endpoint_port(cfg: dict) -> int:
    """配置里的 endpoint 端口；解析不出来就用 GPT-SoVITS 的默认 9880。"""
    found = re.search(r":(\d+)", str(cfg.get("endpoint") or ""))
    try:
        return int(found.group(1)) if found else 9880
    except ValueError:
        return 9880


def _pid_listening(port: int) -> int:
    """谁在监听这个端口（Windows netstat）。拿不到返回 0。"""
    if os.name != "nt" or port <= 0:
        return 0
    try:
        out = subprocess.run(
            ["netstat", "-ano", "-p", "TCP"],
            capture_output=True,
            text=True,
            timeout=5,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return 0
    for line in out.splitlines():
        parts = line.split()
        if len(parts) >= 5 and parts[3] == "LISTENING" and parts[1].endswith(f":{port}"):
            try:
                return int(parts[4])
            except ValueError:
                continue
    return 0


def _kill_pid_tree(pid: int) -> None:
    """结束整个进程树：外壳启动时真正跑 api_v2.py 的是孙进程。"""
    if pid <= 0:
        return
    try:
        subprocess.run(
            ["taskkill", "/PID", str(pid), "/T", "/F"],
            capture_output=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            timeout=10,
        )
    except (OSError, subprocess.SubprocessError):
        logger.exception("结束语音服务进程 %s 失败（不影响退出）", pid)


def stop_server() -> dict:
    """把我们拉起来的那个进程关掉。别人手动起的不要动。

    两条启动路径都要收（2026-11-27）：
    - `_spawn()` 有进程句柄，直接 terminate/kill；
    - 外壳启动（`wscript //B`）拿不到句柄，只能按端口反查 pid 再 taskkill /T。
      之前只收前者，退出后 TTS 服务会一直挂在后台。
    """
    proc = _SERVER.get("proc")
    shell = bool(_SERVER.get("shell"))
    port = int(_SERVER.get("port") or 0)
    alive_proc = proc is not None and proc.poll() is None
    pid_listening = _pkg_attr("_pid_listening", _pid_listening)
    kill_pid_tree = _pkg_attr("_kill_pid_tree", _kill_pid_tree)
    shell_pid = pid_listening(port) if (shell and not alive_proc) else 0
    if not alive_proc and not shell_pid:
        with _LOCK:
            _SERVER.update({"state": "stopped", "error": ""})
            _SERVER["proc"] = None
            _SERVER["shell"] = False
        return server_state()
    if alive_proc:
        logger.info("关闭语音服务（pid %s）", proc.pid)
        try:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        except OSError:
            logger.exception("关闭语音服务失败（不影响退出）")
    if shell_pid:
        logger.info("关闭外壳启动的语音服务（pid %s，端口 %s）", shell_pid, port)
        kill_pid_tree(shell_pid)
    with _LOCK:
        _SERVER.update({"state": "stopped", "error": ""})
        _SERVER["proc"] = None
        _SERVER["shell"] = False
    return server_state()

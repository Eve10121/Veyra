r"""退出时要收掉自己拉起的后台服务（2026-11-27）。

`/api/quit` 之后 ASR（9881）和 TTS（9880）两个 worker 会留在后台：
- ASR 压根没有 `stop()`，退出后一直占着 9881；
- TTS 的 `stop_server()` 只收 `Popen` 句柄，而外壳启动（`wscript //B`）那条路
  拿不到句柄，进程会一直挂着。

这里钉住：两条启动路径都能收干净，且「不是我们起的」绝不去动。
"""

from __future__ import annotations

from services import asr, tts


class _FakeProc:
    """够用的 Popen 替身：poll/terminate/wait/kill。"""

    def __init__(self, pid: int = 4242) -> None:
        self.pid = pid
        self.terminated = False
        self.killed = False
        self.returncode = None

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        self.returncode = 0
        return 0

    def kill(self):
        self.killed = True


def _reset_server(**overrides) -> None:
    tts._SERVER.clear()
    tts._SERVER.update({"proc": None, "state": "idle", "error": "", "since": 0.0})
    tts._SERVER.update(overrides)


def test_asr_stop_terminates_spawned_process():
    proc = _FakeProc()
    asr._proc = proc
    try:
        asr.stop(wait=0.1)
        assert proc.terminated
        assert asr._proc is None
    finally:
        asr._proc = None


def test_asr_stop_without_process_is_noop():
    asr._proc = None
    asr.stop(wait=0.1)  # 不抛异常就算过
    assert asr._proc is None


def test_tts_stop_terminates_tracked_process():
    proc = _FakeProc(pid=555)
    _reset_server(proc=proc)
    try:
        state = tts.stop_server()
        assert proc.terminated
        assert tts._SERVER.get("proc") is None
        assert state["state"] == "stopped"
    finally:
        _reset_server()


def test_tts_stop_kills_shell_started_service():
    """外壳启动：没有句柄，按端口反查 pid 再结束进程树。"""
    killed: list[int] = []
    original_pid = tts._pid_listening
    original_kill = tts._kill_pid_tree
    tts._pid_listening = lambda port: 1234
    tts._kill_pid_tree = lambda pid: killed.append(pid)
    _reset_server(shell=True, port=9880)
    try:
        tts.stop_server()
        assert killed == [1234]
        assert tts._SERVER.get("shell") is False
    finally:
        tts._pid_listening = original_pid
        tts._kill_pid_tree = original_kill
        _reset_server()


def test_tts_stop_leaves_foreign_service_alone():
    """不是我们起的（没 proc 也没 shell 标记）→ 连端口都不去查。"""
    probed: list[int] = []
    original_pid = tts._pid_listening
    tts._pid_listening = lambda port: probed.append(port) or 1234
    _reset_server(shell=False, port=9880)
    try:
        tts.stop_server()
        assert probed == []
    finally:
        tts._pid_listening = original_pid
        _reset_server()

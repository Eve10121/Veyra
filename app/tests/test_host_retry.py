r"""WebView2 宿主没出窗口时重试一次（2026-11-27）。

2026-11-27 20:19:43 实测：宿主进程起来了但 8 秒内没窗口 → 回退 Chrome
（丢托盘图标，窗口图标也换成页面 favicon）。20:20:36 重开一次就好了 ——
所以 `open_window` 现在最多拉 2 次，两次都没窗口才抛 `HostUnavailable` 让调用方回退。

这里用假的 Popen + 假的 `_wait_for_window`，不真的拉进程。
"""

from __future__ import annotations

import host_webview


class _FakeProc:
    def __init__(self) -> None:
        self.pid = 4242
        self.terminated = False

    def terminate(self) -> None:
        self.terminated = True

    def wait(self, timeout=None):
        return 0


class _FakeSubprocess:
    DEVNULL = -3

    def __init__(self) -> None:
        self.spawned: list[_FakeProc] = []

    def Popen(self, args, **kwargs):  # noqa: N802 - 冒充 subprocess.Popen
        proc = _FakeProc()
        self.spawned.append(proc)
        return proc


def _install(waits: list[bool]):
    """把宿主相关的三样东西换成假的；返回 (fake_subprocess, 还原函数)。"""
    fake = _FakeSubprocess()
    calls = {"n": 0}

    def fake_wait(titles, timeout):
        calls["n"] += 1
        index = min(calls["n"] - 1, len(waits) - 1)
        return waits[index]

    saved = {
        "subprocess": host_webview.subprocess,
        "missing_parts": host_webview.missing_parts,
        "wait": host_webview._wait_for_window,
        "pause": host_webview.WINDOW_RETRY_PAUSE,
    }
    host_webview.subprocess = fake
    host_webview.missing_parts = lambda: []
    host_webview._wait_for_window = fake_wait
    host_webview.WINDOW_RETRY_PAUSE = 0.0

    def restore() -> None:
        host_webview.subprocess = saved["subprocess"]
        host_webview.missing_parts = saved["missing_parts"]
        host_webview._wait_for_window = saved["wait"]
        host_webview.WINDOW_RETRY_PAUSE = saved["pause"]

    return fake, calls, restore


def test_open_window_retries_once_and_succeeds():
    fake, calls, restore = _install([False, True])
    try:
        result = host_webview.open_window("http://127.0.0.1:1/", ["Veyra · 本地对话"])
    finally:
        restore()

    assert result == "WebView2 窗口"
    assert calls["n"] == 2, "第一次没窗口，第二次才成功"
    assert len(fake.spawned) == 2
    assert fake.spawned[0].terminated is True, "没出窗口的那个必须关掉，别留着占 userdata"
    assert fake.spawned[1].terminated is False


def test_open_window_gives_up_after_two_attempts():
    fake, calls, restore = _install([False])
    raised = None
    try:
        host_webview.open_window("http://127.0.0.1:1/", ["Veyra · 本地对话"])
    except host_webview.HostUnavailable as exc:
        raised = exc
    finally:
        restore()

    assert raised is not None, "两次都没窗口就该抛 HostUnavailable 交给调用方回退"
    assert "2 次" in str(raised)
    assert calls["n"] == 2
    assert all(proc.terminated for proc in fake.spawned)


def test_open_window_without_titles_does_not_wait():
    fake, calls, restore = _install([False])
    try:
        result = host_webview.open_window("http://127.0.0.1:1/", None)
    finally:
        restore()

    assert result == "WebView2 窗口"
    assert calls["n"] == 0
    assert len(fake.spawned) == 1

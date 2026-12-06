"""桌宠轻量情境感知（久坐阈值、深夜上限、全局冷却、敏感黑名单、全屏与勿扰跳过）测试。"""

from __future__ import annotations

from datetime import datetime, timedelta

from services import context_watcher as cw


def _prefs(**overrides):
    base = {
        "context_watch_enabled": True,
        "context_focus_minutes": 90.0,
        "context_night_hour": "23:30",
        "context_use_llm": False,
        "context_apps": "",
    }
    base.update(overrides)
    return base


def test_focus_threshold_and_cooldown():
    emitted: list[tuple[str, str | None]] = []
    watcher = cw.ContextWatcher(on_bubble=lambda text, emo: emitted.append((text, emo)))
    prefs = _prefs(context_focus_minutes=60.0)
    t0 = datetime(2026, 12, 6, 14, 0, 0)
    coding = cw.ForegroundSample("code", "coding")

    # 刚开始和 59 分钟内不触发
    assert watcher.step(coding, now=t0, prefs=prefs) is None
    assert watcher.step(coding, now=t0 + timedelta(minutes=59), prefs=prefs) is None

    # 满 60 分钟触发久坐提醒
    hit = watcher.step(coding, now=t0 + timedelta(minutes=60), prefs=prefs)
    assert hit is not None and hit["kind"] == "focus"
    assert len(emitted) == 1

    # 30 分钟后未满 60 分钟冷却不重复触发
    assert watcher.step(coding, now=t0 + timedelta(minutes=90), prefs=prefs) is None

    # 再满 60 分钟后允许再次触发
    hit2 = watcher.step(coding, now=t0 + timedelta(minutes=121), prefs=prefs)
    assert hit2 is not None and hit2["kind"] == "focus"


def test_late_night_once_per_night_across_midnight():
    watcher = cw.ContextWatcher()
    prefs = _prefs(context_night_hour="23:30")
    browsing = cw.ForegroundSample("chrome", "browsing")

    # 23:20 尚未到设定时间
    assert watcher.step(browsing, now=datetime(2026, 12, 6, 23, 20, 0), prefs=prefs) is None

    # 23:40 触发深夜关心
    hit = watcher.step(browsing, now=datetime(2026, 12, 6, 23, 40, 0), prefs=prefs)
    assert hit is not None and hit["kind"] == "night"

    # 跨零点到 00:35（超过 45 分钟全局冷却，但仍属于同一逻辑夜晚）-> 绝不二次触发
    assert watcher.step(browsing, now=datetime(2026, 12, 7, 0, 35, 0), prefs=prefs) is None


def test_global_cooldown_and_daily_cap():
    watcher = cw.ContextWatcher()
    prefs = _prefs(context_focus_minutes=45.0, context_apps="starrail,genshinimpact,blender,unity,godot")
    t = datetime(2026, 12, 6, 10, 0, 0)

    # 先触发一次应用彩蛋
    h1 = watcher.step(cw.ForegroundSample("starrail", "gaming"), now=t, prefs=prefs)
    assert h1 is not None and h1["kind"] == "app"

    # 10 分钟后切到另一个白名单应用 -> 被 45 分钟全局冷却拦截
    assert watcher.step(cw.ForegroundSample("genshinimpact", "gaming"), now=t + timedelta(minutes=10), prefs=prefs) is None

    # 每隔 50 分钟各切一个白名单应用，验证每日最多 4 条（含第 1 条）
    apps = ["blender", "unity", "godot", "starrail"]
    hits = [h1]
    cur = t
    for app in apps:
        cur += timedelta(minutes=50)
        res = watcher.step(cw.ForegroundSample(app, "gaming"), now=cur, prefs=prefs)
        if res is not None:
            hits.append(res)
    assert len(hits) == cw.DAILY_MAX_BUBBLES


def test_sensitive_blacklist_fullscreen_quiet_and_pet_offline():
    # 敏感进程与隐私窗口标题直接归类为 private
    cat1, priv1 = cw.classify_process("KeePassXC.exe", "MyVault")
    assert cat1 == "private" and priv1 is True
    cat2, priv2 = cw.classify_process("chrome.exe", "工商银行网上银行 - InPrivate")
    assert cat2 == "private" and priv2 is True
    cat3, priv3 = cw.classify_process("WeChat.exe", "好友聊天")
    assert cat3 == "private" and priv3 is True

    watcher = cw.ContextWatcher()
    prefs = _prefs(context_night_hour="23:30")
    night_t = datetime(2026, 12, 6, 23, 45, 0)

    # 敏感黑名单静默
    assert watcher.step(cw.ForegroundSample("keepassxc", "private", is_private=True), now=night_t, prefs=prefs) is None
    # 全屏静默
    assert watcher.step(cw.ForegroundSample("vlc", "video", is_fullscreen=True), now=night_t, prefs=prefs) is None
    # 勿扰静默
    assert watcher.step(cw.ForegroundSample("code", "coding"), now=night_t, prefs=prefs, quiet_left=15.0) is None
    # 桌宠未运行静默
    assert watcher.step(cw.ForegroundSample("code", "coding"), now=night_t, prefs=prefs, pet_alive=False) is None
    # 总开关关闭静默
    assert watcher.step(cw.ForegroundSample("code", "coding"), now=night_t, prefs=_prefs(context_watch_enabled=False)) is None


def test_interest_app_easter_egg_and_4h_cooldown():
    emitted: list[tuple[str, str | None]] = []
    watcher = cw.ContextWatcher(on_bubble=lambda text, emo: emitted.append((text, emo)))
    prefs = _prefs(context_apps="starrail")
    t0 = datetime(2026, 12, 6, 15, 0, 0)

    # 首次切入白名单应用：触发 happy 表情 + <=15 字短气泡
    h1 = watcher.step(cw.ForegroundSample("starrail", "gaming"), now=t0, prefs=prefs)
    assert h1 is not None and h1["kind"] == "app" and h1["emotion"] == "happy"
    assert len(h1["text"]) <= 15

    # 切走再在 2 小时后切回：同应用 4 小时冷却内不重复触发
    watcher.step(cw.ForegroundSample("chrome", "browsing"), now=t0 + timedelta(hours=1), prefs=prefs)
    assert watcher.step(cw.ForegroundSample("starrail", "gaming"), now=t0 + timedelta(hours=2), prefs=prefs) is None

    # 满 4 小时后再切回：允许触发
    watcher.step(cw.ForegroundSample("chrome", "browsing"), now=t0 + timedelta(hours=4, minutes=1), prefs=prefs)
    h2 = watcher.step(cw.ForegroundSample("starrail", "gaming"), now=t0 + timedelta(hours=4, minutes=2), prefs=prefs)
    assert h2 is not None and h2["kind"] == "app"

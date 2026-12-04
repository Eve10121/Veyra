"""模型输出的 JSON 动作：解析、校验、变成一句人话。

模型经常手滑：坐标写超范围、字段名拼错、把 JSON 包在代码块里。
这里统一兜住，并把「为什么不对」回喂给下一轮，让它自己改——比直接失败重来省钱。
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass

from .adb import KEY_CODES

_PACKAGE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_]*(\.[A-Za-z0-9_]+)+$")

ACTION_TYPES = {"tap", "swipe", "text", "key", "launch", "wait", "done", "home", "back"}


class ActionError(ValueError):
    """动作不合法，消息可以直接回给模型当纠错提示。"""


@dataclass(frozen=True)
class Action:
    type: str
    x: int | None = None
    y: int | None = None
    x2: int | None = None
    y2: int | None = None
    duration: int = 200
    text: str = ""
    key: str = ""
    package: str = ""
    seconds: float = 1.0
    message: str = ""
    think: str = ""

    def describe(self) -> str:
        if self.type == "tap":
            return f"点击 ({self.x},{self.y})"
        if self.type == "swipe":
            return f"滑动 ({self.x},{self.y})→({self.x2},{self.y2})"
        if self.type == "text":
            shown = self.text if len(self.text) <= 20 else self.text[:20] + "…"
            return f"输入「{shown}」"
        if self.type == "key":
            return f"按键 {self.key}"
        if self.type == "launch":
            return f"打开 {self.package}"
        if self.type == "wait":
            return f"等待 {self.seconds}s"
        if self.type == "home":
            return "回到桌面"
        if self.type == "back":
            return "返回"
        return "完成"


def extract_json(raw: str) -> dict:
    """从模型回复里抠出 JSON 对象。

    模型经常在 JSON 后面再补一句解释，或者干脆输出两个对象。
    所以不能要求“整段就是一个 JSON”，只取第一个完整的对象，后面的一律忽略。
    """
    text = (raw or "").strip()
    if not text:
        raise ActionError("模型返回了空内容")

    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()

    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        start = text.find("{")
        if start < 0:
            raise ActionError(f"模型没有返回 JSON：{text[:120]}")
        try:
            data, _end = json.JSONDecoder().raw_decode(text, start)
        except json.JSONDecodeError as exc:
            raise ActionError(f"JSON 解析失败：{exc}") from exc

    if not isinstance(data, dict):
        raise ActionError("JSON 顶层必须是对象")
    return data


def _int_field(data: dict, key: str) -> int:
    if key not in data:
        raise ActionError(f"缺少字段 {key}")
    try:
        return int(float(data[key]))
    except (TypeError, ValueError) as exc:
        raise ActionError(f"字段 {key} 必须是整数，当前是 {data[key]!r}") from exc


def parse_action(
    raw: str,
    *,
    screen: tuple[int, int] = (1080, 1920),
    allow_packages: tuple[str, ...] = (),
    deny_packages: tuple[str, ...] = (),
) -> Action:
    data = extract_json(raw)
    action_type = str(data.get("action") or data.get("type") or "").strip().lower()
    if action_type not in ACTION_TYPES:
        raise ActionError(
            f"不支持的 action：{action_type!r}，只能是 {'/'.join(sorted(ACTION_TYPES))}"
        )

    width, height = screen
    think = str(data.get("think") or data.get("reason") or "")[:200]

    if action_type == "tap":
        x, y = _int_field(data, "x"), _int_field(data, "y")
        if not (0 <= x < width and 0 <= y < height):
            raise ActionError(f"坐标 ({x},{y}) 超出屏幕范围 {width}x{height}")
        return Action("tap", x=x, y=y, think=think)

    if action_type == "swipe":
        x1, y1 = _int_field(data, "x1"), _int_field(data, "y1")
        x2, y2 = _int_field(data, "x2"), _int_field(data, "y2")
        for name, value, limit in (("x1", x1, width), ("x2", x2, width)):
            if not 0 <= value < limit:
                raise ActionError(f"{name}={value} 超出宽度 {limit}")
        for name, value, limit in (("y1", y1, height), ("y2", y2, height)):
            if not 0 <= value < limit:
                raise ActionError(f"{name}={value} 超出高度 {limit}")
        duration = int(data.get("duration") or 200)
        return Action("swipe", x=x1, y=y1, x2=x2, y2=y2, duration=max(50, min(3000, duration)), think=think)

    if action_type == "text":
        value = str(data.get("text") or "")
        if not value.strip():
            raise ActionError("text 不能为空")
        if len(value) > 200:
            raise ActionError("text 太长，请分多次输入")
        return Action("text", text=value, think=think)

    if action_type == "key":
        key = str(data.get("key") or "").strip().lower()
        if not key:
            raise ActionError("缺少字段 key")
        if key not in KEY_CODES and not key.isdigit():
            raise ActionError(f"不认识的按键 {key!r}，可用：{'/'.join(sorted(KEY_CODES))}")
        return Action("key", key=key, think=think)

    if action_type == "launch":
        package = str(data.get("package") or "").strip()
        if not _PACKAGE_RE.match(package):
            raise ActionError(f"包名不合法：{package!r}，应该像 com.example.app")
        if deny_packages and package in deny_packages:
            raise ActionError(f"这个应用被禁止操作：{package}")
        if allow_packages and package not in allow_packages:
            raise ActionError(f"只允许操作这些应用：{', '.join(allow_packages)}")
        return Action("launch", package=package, think=think)

    if action_type == "wait":
        raw = data.get("seconds")
        try:
            seconds = 1.0 if raw is None else float(raw)
        except (TypeError, ValueError) as exc:
            raise ActionError("seconds 必须是数字") from exc
        return Action("wait", seconds=max(0.2, min(10.0, seconds)), think=think)

    if action_type == "done":
        message = str(data.get("message") or "做完了").strip()
        return Action("done", message=message[:500], think=think)

    return Action(action_type, think=think)

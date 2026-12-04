"""把 uiautomator 的 XML 变成模型看得懂的控件清单。

模型看图猜坐标经常差几十像素，点了没反应就开始死循环。
有控件树就用控件树：文字、类名、坐标都是真的，token 还比图片省。
"""

from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from typing import Iterator

_BOUNDS_RE = re.compile(r"\[(-?\d+),(-?\d+)\]\[(-?\d+),(-?\d+)\]")

# 这些属性为空/无意义的节点直接跳过
_NOISE_CLASSES = {
    "android.widget.FrameLayout",
    "android.widget.LinearLayout",
    "android.widget.RelativeLayout",
    "android.widget.ScrollView",
    "android.view.ViewGroup",
}

MAX_NODES = 60


@dataclass
class UiNode:
    text: str = ""
    desc: str = ""
    resource_id: str = ""
    class_name: str = ""
    package: str = ""
    clickable: bool = False
    scrollable: bool = False
    enabled: bool = True
    checked: bool = False
    selected: bool = False
    password: bool = False
    bounds: tuple[int, int, int, int] = (0, 0, 0, 0)
    children: list["UiNode"] = field(default_factory=list)

    @property
    def center(self) -> tuple[int, int]:
        x1, y1, x2, y2 = self.bounds
        return (x1 + x2) // 2, (y1 + y2) // 2

    @property
    def area(self) -> int:
        x1, y1, x2, y2 = self.bounds
        return max(0, x2 - x1) * max(0, y2 - y1)

    def label(self) -> str:
        return self.text or self.desc or ""

    def is_usable(self) -> bool:
        """有文字、有描述、可点、可滚动，四者占一个才有用。"""
        if not self.enabled:
            return False
        if self.area <= 0:
            return False
        return bool(self.label()) or self.clickable or self.scrollable


def _bool(value: str | None) -> bool:
    return (value or "").lower() == "true"


def _parse_bounds(raw: str | None) -> tuple[int, int, int, int]:
    if not raw:
        return (0, 0, 0, 0)
    match = _BOUNDS_RE.search(raw)
    if not match:
        return (0, 0, 0, 0)
    return tuple(int(part) for part in match.groups())  # type: ignore[return-value]


def parse(xml_text: str) -> UiNode:
    """解析 dump 出来的 XML，返回根节点。解析失败抛 ValueError。"""
    text = (xml_text or "").strip()
    if not text:
        raise ValueError("控件树为空")
    # 有些机器会在 XML 前打印一句 "UI hierchary dumped to: ..."
    start = text.find("<hierarchy")
    if start < 0:
        start = text.find("<?xml")
    if start > 0:
        text = text[start:]

    try:
        root_element = ET.fromstring(text)
    except ET.ParseError as exc:
        raise ValueError(f"控件树不是合法 XML：{exc}") from exc

    def convert(element: ET.Element) -> UiNode:
        node = UiNode(
            text=(element.get("text") or "").strip(),
            desc=(element.get("content-desc") or "").strip(),
            resource_id=(element.get("resource-id") or "").strip(),
            class_name=(element.get("class") or "").strip(),
            package=(element.get("package") or "").strip(),
            clickable=_bool(element.get("clickable")),
            scrollable=_bool(element.get("scrollable")),
            enabled=_bool(element.get("enabled")) or element.get("enabled") is None,
            checked=_bool(element.get("checked")),
            selected=_bool(element.get("selected")),
            password=_bool(element.get("password")),
            bounds=_parse_bounds(element.get("bounds")),
        )
        node.children = [convert(child) for child in element if child.tag == "node"]
        return node

    if root_element.tag == "node":
        return convert(root_element)
    children = [convert(child) for child in root_element if child.tag == "node"]
    return UiNode(class_name="hierarchy", children=children)


def walk(node: UiNode) -> Iterator[UiNode]:
    yield node
    for child in node.children:
        yield from walk(child)


@dataclass
class UiView:
    index: int
    node: UiNode
    clickable: bool = False

    @property
    def center(self) -> tuple[int, int]:
        return self.node.center


def interactive(node: UiNode, *, limit: int = MAX_NODES) -> list[UiView]:
    """挑出「能点/有字」的控件，去重后编上号。

    注意 clickable 是「有效可点」：Android 里列表行的文字本身常常 clickable=false，
    但它的父容器可点，点上去照样有反应。所以要沿祖先链一起判断，
    否则会把大量正常条目误标成「不可点」。
    """
    seen: set[tuple[str, tuple[int, int, int, int]]] = set()
    result: list[UiView] = []

    def visit(current: UiNode, parent_clickable: bool) -> None:
        effective = parent_clickable or current.clickable
        if current.is_usable() and not (
            current.class_name in _NOISE_CLASSES and not current.label()
        ):
            key = (current.label() or current.resource_id, current.bounds)
            if key not in seen and len(result) < limit:
                seen.add(key)
                result.append(
                    UiView(index=len(result) + 1, node=current, clickable=effective)
                )
        for child in current.children:
            if len(result) >= limit:
                return
            visit(child, effective)

    visit(node, False)
    return result


def format_for_prompt(views: list[UiView], *, max_chars: int = 2500) -> str:
    """压成给模型看的多行文本，控制长度。"""
    if not views:
        return "（没有解析到控件，只能看截图判断）"
    lines: list[str] = []
    used = 0
    for view in views:
        node = view.node
        name = node.label()
        if node.password:
            name = "（密码框）"
        bits = [f"[{view.index}]"]
        if name:
            bits.append(f'"{name[:40]}"')
        if node.resource_id:
            short_id = node.resource_id.split("/")[-1]
            bits.append(f"id={short_id[:30]}")
        if node.class_name:
            bits.append(node.class_name.split(".")[-1])
        x, y = view.center
        bits.append(f"@({x},{y})")
        if view.clickable:
            bits.append("可点")
        elif node.scrollable:
            bits.append("可滚动")
        else:
            bits.append("不可点")
        if view.clickable and node.scrollable:
            bits.append("可滚动")
        if node.checked:
            bits.append("已选中")
        if node.selected:
            bits.append("当前项")
        line = " ".join(bits)
        if used + len(line) > max_chars:
            lines.append(f"…还有 {len(views) - view.index + 1} 个控件未列出")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join(lines)


def find(views: list[UiView], *, text: str = "", resource_id: str = "") -> UiView | None:
    """按文字/资源 id 找控件，测试和调试时好用。"""
    for view in views:
        node = view.node
        if text and text in node.label():
            return view
        if resource_id and node.resource_id.endswith(resource_id):
            return view
    return None


def packages(views: list[UiView]) -> list[str]:
    found = {view.node.package for view in views if view.node.package}
    return sorted(found)

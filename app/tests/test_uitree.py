from __future__ import annotations

from agent_core.android import uitree

SAMPLE = """<?xml version='1.0' encoding='UTF-8' standalone='yes' ?>
<hierarchy rotation="0">
  <node index="0" text="" resource-id="" class="android.widget.FrameLayout" package="tv.danmaku.bili" content-desc="" clickable="false" enabled="true" bounds="[0,0][1080,2400]">
    <node index="0" text="推荐" resource-id="tv.danmaku.bili:id/tab" class="android.widget.TextView" package="tv.danmaku.bili" content-desc="" clickable="true" enabled="true" bounds="[0,120][270,200]"/>
    <node index="1" text="" resource-id="tv.danmaku.bili:id/search" class="android.widget.ImageView" package="tv.danmaku.bili" content-desc="搜索" clickable="true" enabled="true" bounds="[900,120][1040,200]"/>
    <node index="2" text="" resource-id="" class="android.widget.Button" package="tv.danmaku.bili" content-desc="" clickable="false" enabled="false" bounds="[0,300][100,400]"/>
  </node>
</hierarchy>
"""


def test_parse_and_interactive():
    root = uitree.parse(SAMPLE)
    views = uitree.interactive(root)
    assert len(views) == 2
    assert views[0].node.text == "推荐"
    assert views[0].center == (135, 160)
    assert views[1].node.desc == "搜索"
    assert views[1].center == (970, 160)


def test_disabled_nodes_are_dropped():
    root = uitree.parse(SAMPLE)
    labels = [v.node.label() for v in uitree.interactive(root)]
    assert "" not in labels


def test_format_for_prompt():
    views = uitree.interactive(uitree.parse(SAMPLE))
    text = uitree.format_for_prompt(views)
    assert '[1] "推荐"' in text
    assert "可点" in text
    assert "@(135,160)" in text


def test_format_empty():
    assert "没有解析到控件" in uitree.format_for_prompt([])


def test_find_by_text_and_id():
    views = uitree.interactive(uitree.parse(SAMPLE))
    assert uitree.find(views, text="搜索").index == 2
    assert uitree.find(views, resource_id="id/tab").index == 1
    assert uitree.find(views, text="不存在") is None


def test_packages():
    views = uitree.interactive(uitree.parse(SAMPLE))
    assert uitree.packages(views) == ["tv.danmaku.bili"]


def test_parse_with_leading_noise():
    noisy = "UI hierchary dumped to: /sdcard/veyra_ui.xml\n" + SAMPLE
    assert len(uitree.interactive(uitree.parse(noisy))) == 2


def test_parse_invalid_raises():
    try:
        uitree.parse("<hierarchy><node")
    except ValueError:
        return
    raise AssertionError("应该抛 ValueError")


def test_parse_empty_raises():
    try:
        uitree.parse("")
    except ValueError:
        return
    raise AssertionError("应该抛 ValueError")


def test_password_field_is_masked():
    xml = """<hierarchy><node text="123456" password="true" class="android.widget.EditText"
            bounds="[0,0][100,100]" enabled="true" clickable="true" package="a.b"/></hierarchy>"""
    views = uitree.interactive(uitree.parse(xml))
    text = uitree.format_for_prompt(views)
    assert "密码框" in text
    assert "123456" not in text


def test_limit_respected():
    nodes = "".join(
        f'<node text="项{i}" class="android.widget.TextView" bounds="[0,{i}][100,{i + 10}]"'
        ' enabled="true" clickable="true" package="a.b"/>'
        for i in range(100)
    )
    root = uitree.parse(f'<hierarchy><node class="x" bounds="[0,0][1,1]">{nodes}</node></hierarchy>')
    assert len(uitree.interactive(root, limit=10)) == 10

from __future__ import annotations

from agent_core.android import uitree

# 列表行：父容器可点，里面的文字本身不可点 —— 点上去照样有反应
NESTED = """<hierarchy>
  <node class="android.widget.LinearLayout" clickable="true" bounds="[0,0][1080,200]">
    <node text="型号" class="android.widget.TextView" clickable="false" bounds="[40,40][300,90]"/>
  </node>
</hierarchy>"""

# 纯标题：没有可点的祖先
PLAIN = """<hierarchy>
  <node class="android.widget.LinearLayout" clickable="false" bounds="[0,0][1080,200]">
    <node text="设备详细信息" class="android.widget.TextView" clickable="false"
          bounds="[40,40][400,90]"/>
  </node>
</hierarchy>"""


def test_text_inside_clickable_parent_counts_as_clickable():
    views = uitree.interactive(uitree.parse(NESTED))
    target = uitree.find(views, text="型号")
    assert target is not None
    assert target.clickable is True
    assert "可点" in uitree.format_for_prompt(views)


def test_plain_header_is_marked_not_clickable():
    views = uitree.interactive(uitree.parse(PLAIN))
    target = uitree.find(views, text="设备详细信息")
    assert target is not None
    assert target.clickable is False
    text = uitree.format_for_prompt(views)
    assert "不可点" in text


def test_scrollable_container_marked():
    xml = """<hierarchy><node class="android.widget.ListView" scrollable="true"
            clickable="false" bounds="[0,0][1080,1800]"/></hierarchy>"""
    views = uitree.interactive(uitree.parse(xml))
    assert "可滚动" in uitree.format_for_prompt(views)

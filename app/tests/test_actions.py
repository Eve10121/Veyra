from __future__ import annotations

from agent_core.android.actions import ActionError, parse_action
from tests.support import raises

SCREEN = (1080, 2400)


def test_tap_ok():
    action = parse_action('{"action":"tap","x":120,"y":340}', screen=SCREEN)
    assert action.type == "tap"
    assert (action.x, action.y) == (120, 340)


def test_tap_out_of_range():
    with raises(ActionError) as info:
        parse_action('{"action":"tap","x":2000,"y":340}', screen=SCREEN)
    assert "超出屏幕" in str(info.value)


def test_fenced_json_is_accepted():
    raw = '```json\n{"action":"tap","x":1,"y":2}\n```'
    assert parse_action(raw, screen=SCREEN).x == 1


def test_json_with_chatter():
    raw = '我来点一下：{"action":"tap","x":5,"y":6} 就这样'
    assert parse_action(raw, screen=SCREEN).y == 6


def test_json_followed_by_explanation():
    """模型经常在 JSON 后面补一句解释，不能因此判失败。"""
    raw = '{"action":"tap","x":12,"y":34}\n这个按钮在右上角，应该就是搜索'
    action = parse_action(raw, screen=SCREEN)
    assert (action.x, action.y) == (12, 34)


def test_two_json_objects_takes_first():
    raw = '{"action":"tap","x":1,"y":2}{"action":"done","message":"ok"}'
    assert parse_action(raw, screen=SCREEN).type == "tap"


def test_json_with_trailing_brace_in_prose():
    raw = '{"action":"done","message":"好了"} （完成）}'
    assert parse_action(raw, screen=SCREEN).type == "done"


def test_unknown_action():
    with raises(ActionError) as info:
        parse_action('{"action":"explode"}', screen=SCREEN)
    assert "不支持的 action" in str(info.value)


def test_missing_field():
    with raises(ActionError) as info:
        parse_action('{"action":"tap","x":1}', screen=SCREEN)
    assert "缺少字段" in str(info.value)


def test_non_numeric_coordinate():
    with raises(ActionError):
        parse_action('{"action":"tap","x":"左边","y":1}', screen=SCREEN)


def test_broken_json():
    with raises(ActionError) as info:
        parse_action("我觉得应该点一下", screen=SCREEN)
    assert "没有返回 JSON" in str(info.value)


def test_swipe_clamped_duration():
    action = parse_action(
        '{"action":"swipe","x1":10,"y1":20,"x2":30,"y2":40,"duration":99999}', screen=SCREEN
    )
    assert action.duration == 3000


def test_swipe_default_duration_is_200():
    """300ms 在 Android 12 上偏慢，容易被判成长按。"""
    action = parse_action('{"action":"swipe","x1":10,"y1":900,"x2":10,"y2":300}', screen=SCREEN)
    assert action.duration == 200


def test_swipe_out_of_range():
    with raises(ActionError):
        parse_action('{"action":"swipe","x1":10,"y1":20,"x2":30,"y2":9999}', screen=SCREEN)


def test_text_ok_and_too_long():
    assert parse_action('{"action":"text","text":"猫咪"}', screen=SCREEN).text == "猫咪"
    with raises(ActionError):
        parse_action('{"action":"text","text":"%s"}' % ("啊" * 201), screen=SCREEN)


def test_empty_text_rejected():
    with raises(ActionError):
        parse_action('{"action":"text","text":"   "}', screen=SCREEN)


def test_key_validation():
    assert parse_action('{"action":"key","key":"back"}', screen=SCREEN).key == "back"
    with raises(ActionError):
        parse_action('{"action":"key","key":"delete_everything"}', screen=SCREEN)


def test_launch_package_rules():
    action = parse_action('{"action":"launch","package":"tv.danmaku.bili"}', screen=SCREEN)
    assert action.package == "tv.danmaku.bili"

    with raises(ActionError):
        parse_action('{"action":"launch","package":"bili"}', screen=SCREEN)

    with raises(ActionError) as info:
        parse_action(
            '{"action":"launch","package":"com.example.bank"}',
            screen=SCREEN,
            deny_packages=("com.example.bank",),
        )
    assert "禁止" in str(info.value)

    with raises(ActionError) as info:
        parse_action(
            '{"action":"launch","package":"com.other.app"}',
            screen=SCREEN,
            allow_packages=("tv.danmaku.bili",),
        )
    assert "只允许" in str(info.value)


def test_wait_is_clamped():
    assert parse_action('{"action":"wait","seconds":999}', screen=SCREEN).seconds == 10.0
    assert parse_action('{"action":"wait","seconds":0}', screen=SCREEN).seconds == 0.2


def test_done_message():
    action = parse_action('{"action":"done","message":"已经打开B站"}', screen=SCREEN)
    assert action.type == "done"
    assert action.message == "已经打开B站"


def test_think_is_kept():
    action = parse_action('{"action":"tap","x":1,"y":2,"think":"点搜索框"}', screen=SCREEN)
    assert action.think == "点搜索框"


def test_describe_is_human_readable():
    assert parse_action('{"action":"tap","x":1,"y":2}', screen=SCREEN).describe() == "点击 (1,2)"
    assert "打开" in parse_action('{"action":"launch","package":"a.b"}', screen=SCREEN).describe()

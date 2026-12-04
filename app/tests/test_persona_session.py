"""每个会话一份人设：自己的那份优先，没有就跟随全局。"""

from __future__ import annotations

import os
from pathlib import Path

from services import persona
from tests.support import test_tmp_root


class _NoopVersions:
    """测试里不碰真实的版本库。"""

    @staticmethod
    def snapshot(*args, **kwargs):
        return None


persona.versions = _NoopVersions()  # noqa: SLF001 - 故意替换掉快照


def _tmp() -> Path:
    base = test_tmp_root() / "persona_session_test"
    base.mkdir(parents=True, exist_ok=True)
    for path in base.rglob("*"):
        if path.is_file():
            path.unlink()
    return base


def _patch(data_dir: Path):
    old = persona.PERSONA_DIR, persona.SESSION_DIR
    persona.PERSONA_DIR = data_dir
    persona.SESSION_DIR = data_dir / "sessions"
    return old


def _restore(old):
    persona.PERSONA_DIR, persona.SESSION_DIR = old


def test_session_persona_overrides_global():
    data = _tmp()
    old = _patch(data)
    try:
        persona.save("全局人设")
        assert persona.text_for("web:a") == "全局人设"

        persona.save_session("web:a", "A 的人设")
        assert persona.text_for("web:a") == "A 的人设"
        assert persona.text_for("web:b") == "全局人设"  # 别的会话不受影响

        # 全局改了，独立的那份不动
        persona.save("新全局")
        assert persona.text_for("web:a") == "A 的人设"
        assert persona.text_for("web:b") == "新全局"
    finally:
        _restore(old)


def test_reset_session_falls_back_to_global():
    data = _tmp()
    old = _patch(data)
    try:
        persona.save("全局人设")
        persona.save_session("web:a", "A 的人设")
        persona.reset_session("web:a")
        assert persona.text_for("web:a") == "全局人设"
        assert persona.load_session("web:a") == ""
    finally:
        _restore(old)


def test_ensure_session_copies_global_when_blank():
    data = _tmp()
    old = _patch(data)
    try:
        persona.save("全局人设")
        assert persona.ensure_session("web:new") == "全局人设"
        assert persona.session_path("web:new").is_file()
        # 再调一次不会覆盖已有的
        persona.save_session("web:new", "我自己写的")
        assert persona.ensure_session("web:new") == "我自己写的"
    finally:
        _restore(old)


def test_ensure_session_uses_given_text():
    data = _tmp()
    old = _patch(data)
    try:
        persona.save("全局人设")
        assert persona.ensure_session("web:new", "专门写的") == "专门写的"
        assert persona.text_for("web:new") == "专门写的"
    finally:
        _restore(old)


def test_meta_for_reports_own_or_global():
    data = _tmp()
    old = _patch(data)
    try:
        persona.save("全局人设")
        view = persona.meta_for("web:a")
        assert view["has_own"] is False
        assert view["global_chars"] == 4
        persona.save_session("web:a", "A 的人设")
        view = persona.meta_for("web:a")
        assert view["has_own"] is True
        assert view["chars"] == len("A 的人设")
    finally:
        _restore(old)


def test_empty_session_persona_rejected():
    data = _tmp()
    old = _patch(data)
    try:
        try:
            persona.save_session("web:a", "   ")
        except ValueError as exc:
            assert "不能为空" in str(exc)
        else:  # pragma: no cover
            raise AssertionError("空人设应该被拒绝")
    finally:
        _restore(old)

from __future__ import annotations

from pathlib import Path

from agent_core import skill

from tests.support_agent import AgentHarness, FakeLLM, make_stimulus

SKILLS_DIR = Path(__file__).resolve().parents[1] / "skills"


def test_decorator_registers_spec():
    @skill.tool("echo_test", description="回声", requires=lambda s: True)
    async def echo(ctx):
        return "hi"

    spec = skill.get("echo_test")
    assert spec is not None
    assert spec.description == "回声"
    assert spec.schema()["function"]["name"] == "echo_test"


def test_spec_uses_docstring_when_no_description():
    @skill.tool("doc_test")
    async def whatever(ctx):
        """从文档里来的说明"""

    spec = skill.get("doc_test")
    assert spec.description == "从文档里来的说明"


def test_requires_gate(make_settings):
    @skill.tool("gated_test", requires=lambda s: s.time_tool)
    async def gated(ctx):
        return "x"

    spec = skill.get("gated_test")
    assert spec.enabled(make_settings(time_tool=True)) is True
    assert spec.enabled(make_settings(time_tool=False)) is False


def test_load_directory():
    from tests.test_persistence import scratch

    folder = scratch()
    (folder / "demo.py").write_text(
        "from agent_core.skill import tool\n"
        "@tool('loaded_demo', description='加载来的')\n"
        "async def handler(ctx):\n"
        "    return 'ok'\n",
        encoding="utf-8",
    )
    (folder / "_skip.py").write_text("raise SystemExit('不该被加载')\n", encoding="utf-8")

    loaded = skill.load(folder)

    assert loaded == ["demo"]
    assert skill.get("loaded_demo") is not None


def build(make_settings, **overrides):
    overrides.setdefault("time_aware", False)
    skill.load(SKILLS_DIR)
    settings = make_settings(rate_limit_seconds=0, **overrides)
    return AgentHarness(settings, FakeLLM("好"))


def test_dispatcher_offers_skill_tool(make_settings):
    harness = build(make_settings)
    names = [t["function"]["name"] for t in harness.tools.schemas(make_stimulus(text="几点了"))]
    assert "get_time" in names


def test_disabled_skill_is_hidden(make_settings):
    harness = build(make_settings, time_tool=False)
    names = [t["function"]["name"] for t in harness.tools.schemas(make_stimulus(text="几点了"))]
    assert "get_time" not in names


async def test_dispatcher_runs_skill_handler(make_settings):
    @skill.tool("run_me", description="跑一下")
    async def run_me(ctx):
        return f"收到：{ctx.event['user_id']}"

    harness = build(make_settings)
    stim = make_stimulus(text="跑一下", raw={"user_id": 12345})

    note, image, send = await harness.tools.run(
        {"function": {"name": "run_me", "arguments": "{}"}}, stim
    )

    assert note == "收到：12345"
    assert image is None and send is False


async def test_skill_error_does_not_crash(make_settings):
    @skill.tool("boom_test", description="会炸")
    async def boom(ctx):
        raise RuntimeError("坏了")

    harness = build(make_settings)
    stim = make_stimulus(text="试试")

    note, _, _ = await harness.tools.run(
        {"function": {"name": "boom_test", "arguments": "{}"}}, stim
    )

    assert "执行出错" in note


async def test_owner_only_skill_is_blocked_for_others(make_settings):
    @skill.tool("owner_only_test", description="主人专用", owner_only=True)
    async def owner_only(ctx):
        return "给了"

    harness = build(make_settings, owner_qqs=("999",))
    stim = make_stimulus(text="给我", session_key="private:20001", is_owner=False)

    note, _, _ = await harness.tools.run(
        {"function": {"name": "owner_only_test", "arguments": "{}"}}, stim
    )

    assert "只有主人" in note

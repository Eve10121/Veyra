r"""Agent 的装配与热重载：`settings` / `agent` 的唯一持有者。

传输层（`chat_web.Bridge`）只调这里，不再自己拼配置、不再自己 build_agent。
作用域与规则见 `docs/ARCHITECTURE.md` §5：

- 先按新配置装配，装配成功才落盘、才替换（避免写进一个起不来的配置）；
- 基线用 `.env`（`base_settings`），否则「恢复默认」恢复不出来；
- 正在回复时调用方用 `busy=True` 拦住（返回 409），本模块不碰会话锁。

以后加人设热重载时，这里再加 `reconfigure(scope)`，外部调用方式不变。
"""

from __future__ import annotations

import logging
from dataclasses import replace

import config_overlay
from agent_setup import build_agent
from paths import DATA_DIR

logger = logging.getLogger("agent_service")


class AgentService:
    def __init__(self, base_settings, settings, agent) -> None:
        self._base = base_settings or settings
        self._settings = settings
        self._agent = agent
        # 当前这套配置也记一份档案：升级上来的第一次，它还没在 profiles.json 里
        config_overlay.seed_active_profile(DATA_DIR, settings)

    @property
    def settings(self):
        return self._settings

    @property
    def agent(self):
        return self._agent

    # —— 只读视图 ——
    def config_view(self) -> dict:
        from agent_core.engine.agent import desktop_vision_model

        payload = config_overlay.describe(self._settings, DATA_DIR)
        payload["desktop_vision_model"] = desktop_vision_model(
            self._settings, getattr(self._agent, "vision_llm", None)
        )
        # 真正在用的模型（装配后以 llm 为准，避免「页面显示 A、实际调 B」）
        payload["effective_model"] = getattr(
            self._agent.llm, "model", self._settings.model
        )
        return payload

    # —— 写 ——
    def rebuild(self) -> tuple[bool, str]:
        """按当前 settings（含人设）重建 Agent；扩展开关变化时用。"""
        try:
            new_agent = build_agent(self._settings)
        except Exception as exc:  # noqa: BLE001 - 失败保持原样
            logger.exception("重建 Agent 失败")
            return False, str(exc)
        self._agent = new_agent
        return True, ""

    def reload_persona(self, text: str) -> tuple[bool, str]:
        """换上新的系统提示（人设），成功才替换；失败返回原因。"""
        candidate = replace(self._settings, system_prompt=text)
        try:
            new_agent = build_agent(candidate)
        except Exception as exc:  # noqa: BLE001 - 装不起来就保持原样
            logger.exception("人设装配失败")
            return False, f"人设没能生效：{exc}"
        self._settings = candidate
        self._agent = new_agent
        logger.info("人设已更新：%s 字", len(text))
        return True, ""

    def update_config(self, updates: dict, *, busy: bool = False) -> tuple[bool, str, dict, int]:
        """保存 / 恢复默认 / 换 key，并热切换。返回 (成功?, 错误, 新配置, 状态码)。

        支持的 payload：改字段、`{"reset": true|["model"]}`、`{"clear_key": true}`。
        """
        if busy:
            return False, "正在回复，等这一轮说完再改", {}, 409

        payload = dict(updates or {})
        reset = payload.pop("reset", None)
        clear_key = bool(payload.pop("clear_key", False))
        values, errors = config_overlay.clean(payload)
        if errors:
            return False, "；".join(errors), {}, 400
        secret_updates = {
            key: payload[key] for key in config_overlay.SECRET_KEYS if key in payload
        }
        if not values and not secret_updates and reset is None and not clear_key:
            return False, "没有要改的东西", {}, 400

        # 先算「改完的覆盖层 / 密钥」，再装配，最后落盘
        overrides = config_overlay.load_overrides(DATA_DIR)
        secret = config_overlay.load_secret(DATA_DIR)
        if reset is True:
            overrides.clear()
        elif reset:
            if not isinstance(reset, (list, tuple)):
                return False, "reset 只能是 true 或字段名数组", {}, 400
            for key in reset:
                overrides.pop(str(key), None)
        if clear_key:
            secret.pop("api_key", None)
        overrides.update(values)
        for key, value in secret_updates.items():
            value = str(value or "").strip()
            if value:
                secret[key] = value
            else:
                secret.pop(key, None)

        # 换地址时决定用哪个 key：页面没填就用「这家档案里存过的」，
        # 一家都没存过就拒绝 —— 不拿上一家的 key 去打新地址（§20 安全阀的服务端版）
        target_base = str(overrides.get("base_url") or self._base.base_url)
        if not clear_key:
            key, error = config_overlay.pick_key(
                DATA_DIR,
                base_url=target_base,
                current_base_url=self._settings.base_url,
                current_key=self._settings.api_key,
                provided=str(secret_updates.get("api_key") or ""),
            )
            if error:
                return False, error, {}, 400
            if key and key != (self._settings.api_key or ""):
                secret["api_key"] = key

        candidate = config_overlay.apply(self._base, overrides, secret)
        try:
            new_agent = build_agent(candidate)
        except Exception as exc:  # noqa: BLE001 - 装配失败就保持原样
            logger.exception("新配置装配失败")
            return False, f"配置没能生效：{exc}", {}, 400

        try:
            config_overlay.write_overrides(DATA_DIR, overrides)
            config_overlay.write_secret(DATA_DIR, secret)
        except OSError as exc:
            logger.exception("配置写入失败")
            return False, f"配置没写进 data\\config：{exc}", {}, 500

        # 顺手记一份「这家」的档案（地址 / 模型 / key），下次点 chip 直接还原
        try:
            config_overlay.save_profile(
                DATA_DIR, candidate.base_url, candidate.model, secret.get("api_key")
            )
        except OSError as exc:  # 档案只是便利功能，写不进去不该让保存失败
            logger.warning("服务商档案没写进去（配置本身已生效）：%s", exc)

        self._settings = candidate
        self._agent = new_agent
        logger.info(
            "配置已更新：model=%s base_url=%s 覆盖字段=%s 密钥来源=%s",
            candidate.model,
            candidate.base_url,
            sorted(overrides) or "（无，全用 .env）",
            "data\\config" if "api_key" in secret else ".env",
        )
        return True, "", self.config_view(), 200

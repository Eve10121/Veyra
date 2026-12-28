"""HTTP 传输层：路由表在这里组装（见 docs/ARCHITECTURE.md §2）。"""

from __future__ import annotations

from . import (
    routes_app,
    routes_backup,
    routes_chat,
    routes_config,
    routes_extensions,
    routes_game_play,
    routes_games,
    routes_kb,
    routes_media,
    routes_mcp,
    routes_memory,
    routes_onboarding,
    routes_persona,
    routes_pet,
    routes_proactive,
    routes_schedules,
    routes_sessions,
    routes_tasks,
    routes_theater,
    routes_tts,
    routes_ui,
    routes_versions,
)
from .http import Router

router = Router()
routes_chat.register(router)
routes_pet.register(router)
routes_sessions.register(router)
routes_tts.register(router)
routes_media.register(router)
routes_config.register(router)
routes_persona.register(router)
routes_memory.register(router)
routes_kb.register(router)
routes_onboarding.register(router)
routes_ui.register(router)
routes_extensions.register(router)
routes_mcp.register(router)
routes_games.register(router)
routes_game_play.register(router)
routes_versions.register(router)
routes_backup.register(router)
routes_proactive.register(router)
routes_schedules.register(router)
routes_tasks.register(router)
routes_theater.register(router)
routes_app.register(router)

__all__ = ["router"]

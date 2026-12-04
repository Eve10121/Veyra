"""Agent 的共享核心：配置、会话、模型客户端、搜索、技能、记忆、工具表。

历史：这个包早期源自 QQ 机器人项目，QQ 渠道已于 2026-11-12 下线，
2026-11-18 将实现整体迁入 ``agent_core``，2026-12-03 已彻底移除旧 ``app\\qqbot\\`` 兼容层。

模块划分：
    config      —— 读取 .env 与环境变量
    session     —— 多轮对话上下文与落盘（含"只显示"的桌面任务记录）
    llm         —— DeepSeek（OpenAI 兼容）客户端
    memory      —— 摘要压缩
    websearch   —— 搜索 / 取网页
    skill       —— skills/ 目录里的工具
    images / text_utils —— 图片与纯文本清洗
    tools       —— 工具表（给 engine/ 用）
    engine/     —— 渠道无关对话内核（原根目录 agent/，2026-12-03 迁入）
    android/    —— adb / 模拟器 / 界面树（游戏脚本那套）
"""

from __future__ import annotations

__version__ = "1.0.0"

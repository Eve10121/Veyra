"""多轮对话上下文（可持久化）。

裁剪策略是双重的：先按轮数、再按字符预算，避免把 .env 里的 MAX_TOKENS 之外的钱也花掉。

持久化：
- 开启后每个会话存成一个 JSON 文件，聊一句写一次（原子替换，断电不会写坏）；
- 进程重启后按需从磁盘加载，聊到哪儿接哪儿；
- 文件超过 TTL 就视为“隔天了”，不再加载，相当于重新认识。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import time
from collections import deque
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Deque, Iterable

logger = logging.getLogger("agent_core.session")

MAX_FILE_BYTES = 256 * 1024

# 「你最近做过什么」只留半小时：再久就不是"刚才"了，
# 两周前开过一次模拟器还天天跟她说「你刚开过机」，她就会一直念叨
# "模拟器开着呢"（2026-11-18 用户实测）。
ACTION_TTL_SECONDS = 30 * 60

# 已归档的旧轮**仍然留在会话文件里**（聊天记录不能因为压了摘要就消失），
# 但落盘时最多留这么多条，免得会话文件越过 MAX_FILE_BYTES 之后整份写不进去。
# 更早的在 data\memory\archive\ 里另有一份，翻得到，只是页面上不再显示。
ARCHIVE_KEEP_TURNS = 2000


def in_context(turn: dict) -> bool:
    """这一轮要不要发给模型。

    两种不进上下文、但**要留在聊天记录里**的轮次：
    - `display_only`：桌面任务补的两条只显示记录；
    - `archived`：已经压进摘要的旧轮（2026-11-19 起改成打标记，不再删）。
    """
    return not turn.get("display_only") and not turn.get("archived")


@dataclass
class Conversation:
    key: str
    turns: Deque[dict[str, str]] = field(default_factory=deque)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_active: float = field(default_factory=time.monotonic)
    on_change: Callable[["Conversation"], None] | None = field(default=None, repr=False, compare=False)
    max_turns: int = field(default=0, repr=False, compare=False)
    summary: str = ""
    # 人给这个会话起的名字（空 = 列表里显示 key）
    title: str = ""
    # 最近做过的操作（调过哪些工具、结果如何）。不进 turns，
    # 但下一轮会贴给她看，免得她「忘了自己刚开过机」又重来一遍。
    actions: Deque[dict[str, str]] = field(default_factory=lambda: deque(maxlen=8))
    # 会话模式：chat = 只聊天（工具收窄、不自动动手），work = 允许动手。
    # 定义与语义见 services\session_mode.py。新会话默认对话；
    # 老会话文件里没有这个字段，from_dict 按 work 处理（不改动老会话的行为）。
    mode: str = "chat"
    # 宿主已经替内核记过这一轮的「用户说」了（见 add_user）。
    # 内核 agent\agent.py:220 是**整轮结束**才 add_user + add_assistant，
    # 跑游戏日常这种一轮几分钟到十几分钟的活，中途重开软件/刷新页面，
    # 用户那句在磁盘上就还不存在（2026-11-21 实测：8 分钟那轮，历史里没有用户气泡）。
    # 所以 chat_web 收到消息时先自己 add_user 落盘，再置这个标记让内核那次空转。
    echo_pending: bool = field(default=False, repr=False, compare=False)

    def add_action(self, tool: str, summary: str) -> None:
        self.actions.append(
            {"tool": str(tool), "summary": str(summary)[:80], "at": time.time()}
        )
        self.last_active = time.monotonic()
        self._notify()

    def actions_note(self) -> str:
        """给下一轮用的「你刚才做过什么」。没有、或者太旧，就返回空串。

        带时间戳是必须的：以前只取"最近 3 次"，2026-11-08 开过一次模拟器，
        两周后每一轮还在跟她讲「你最近做过：power_on_emulator…」，
        她就一直以为模拟器还开着、主动跟主人说"模拟器开着就开着吧"。
        """
        if not self.actions:
            return ""
        now = time.time()
        recent = [
            item
            for item in self.actions
            if now - float(item.get("at") or 0) <= ACTION_TTL_SECONDS
        ]
        if not recent:
            return ""
        items = recent[-3:]
        return "（你最近做过：" + "；".join(
            f"{item['tool']}：{item['summary']}" for item in items
        ) + "。已经做过的事别重复做，直接接着往下说）"

    def recall_note(self, text: str) -> str:
        """注入钩子：本轮要给模型补的额外内容，默认空。

        2026-12-01：资料本（facts）下线后，这里只留给
        `services\\memory_recall.py` 在运行期把「翻到的旧账 / 长期档案」
        替换进来（它只影响这一轮发给模型的内容，不写进聊天记录）。
        """
        return ""

    def _trim(self) -> None:
        """兜底防线：正常情况摘要会把溢出的对话吃掉，这里只是防止无限增长。

        只按**还在上下文里**的轮数算：归档过的旧轮留在文件里给人看，
        不该把上下文的上限占满，更不该被这条兜底逻辑顺手删掉。
        """
        if self.max_turns <= 0:
            return
        hard_limit = self.max_turns * 2 + 10
        # 先清已经不在上下文里的（归档 / 只显示），它们不占上下文额度
        while (
            len(self.turns) > hard_limit
            and self.turns
            and not in_context(self.turns[0])
        ):
            self.turns.popleft()
        live = sum(1 for turn in self.turns if in_context(turn))
        while live > hard_limit:
            for index, turn in enumerate(self.turns):
                if in_context(turn):
                    del self.turns[index]
                    live -= 1
                    break
            else:  # pragma: no cover - 没有可删的了，理论上到不了
                break

    def add_user(self, content: str, *, at: int | None = None) -> None:
        # 内核那一份：宿主已经在收到消息时记过同样的内容了，跳过（见 echo_pending）。
        # 内容对不上就照常记 —— 宁可多一条，也别把主人说的话弄丢。
        if self.echo_pending:
            self.echo_pending = False
            last = self.turns[-1] if self.turns else None
            if (
                isinstance(last, dict)
                and last.get("role") == "user"
                and str(last.get("content") or "") == str(content or "")
            ):
                return
        self.turns.append({"role": "user", "content": content, "at": at or int(time.time())})
        self.last_active = time.monotonic()
        self._trim()
        self._notify()

    def add_assistant(self, content: str) -> None:
        self.turns.append({"role": "assistant", "content": content, "at": int(time.time())})
        self.last_active = time.monotonic()
        self._trim()
        self._notify()

    def add_display(self, role: str, content: str, images=None, *, at: int | None = None) -> None:
        """只给人看的记录：进历史、进页面，但**不进模型上下文**。

        桌面任务走一次性上下文（模型看不见，免得上一单拖着下一单），
        但主人要能在对话里翻到"我说了什么、她做了什么"，所以事后补两条这种轮次。
        `build_messages()` 会把带 display_only 的整条跳过。
        """
        turn: dict = {
            "role": "assistant" if str(role) == "assistant" else "user",
            "content": str(content or ""),
            "at": at or int(time.time()),
            "display_only": True,
        }
        if images:
            turn["images"] = list(images)
        self.turns.append(turn)
        self.last_active = time.monotonic()
        self._trim()
        self._notify()

    # —— 归档 ——

    @property
    def live_turns(self) -> list[dict]:
        """还在上下文里的轮次（不含已归档 / 只显示的）。

        摘要的触发判据、切片都用这个，**不能**用 len(self.turns)：
        归档只是打标记，turns 的长度不会掉下去。
        """
        return [turn for turn in self.turns if in_context(turn)]

    @property
    def archived_count(self) -> int:
        return sum(1 for turn in self.turns if turn.get("archived"))

    def mark_archived(self, turns: Iterable[dict]) -> int:
        """把这些轮标记成「已归档」：退出上下文，但**留在聊天记录里**。

        以前的写法是 `turns.popleft()`，于是压一次摘要，主人页面上的历史就少
        10 条，而且再也找不回来（归档文件页面不读）。现在只打标记：
        `build_messages()` 跳过它们，`history()` 照常渲染（带一条分隔线）。
        """
        stamp = time.time()
        marked = 0
        for turn in turns:
            if not isinstance(turn, dict) or turn.get("archived"):
                continue
            turn["archived"] = True
            turn["archived_at"] = stamp
            marked += 1
        if marked:
            self.last_active = time.monotonic()
            self._notify()
        return marked

    def clear(self) -> None:
        self.turns.clear()
        self.summary = ""  # 摘要也是记忆的一部分，一起清掉
        self.actions.clear()
        self.last_active = time.monotonic()
        self._notify()

    def remove_turns(self, indexes: Iterable[int]) -> int:
        """按 turns 下标删消息（页面右键删除用），返回真正删掉的条数。

        从后往前删，前面的下标才不会错位；越界/非法的直接忽略。
        """
        unique = set()
        for raw in indexes or ():
            try:
                unique.add(int(raw))
            except (TypeError, ValueError):
                continue
        removed = 0
        for index in sorted(unique, reverse=True):
            if 0 <= index < len(self.turns):
                del self.turns[index]
                removed += 1
        if removed:
            self.save()
        return removed

    def _notify(self) -> None:
        if self.on_change is None:
            return
        try:
            self.on_change(self)
        except Exception:  # noqa: BLE001 - 落盘失败绝不能影响聊天
            logger.debug("会话变更回调失败", exc_info=True)

    def save(self) -> None:
        """外部改了 turns/summary 之后，主动落盘。"""
        self.last_active = time.monotonic()
        self._notify()

    def __len__(self) -> int:
        return len(self.turns)

    def to_dict(self, max_archived: int | None = None) -> dict:
        """序列化。

        `max_archived` 只裁「已归档」的旧轮（保留最近的），上下文轮次一个不动：
        会话文件有 256 KB 的落盘上限，超了整份都写不进去，那才是真丢记录。
        被裁掉的那些在 data\\memory\\archive\\ 里还有一份。
        """
        turns = list(self.turns)
        if max_archived is not None:
            archived_index = [i for i, turn in enumerate(turns) if turn.get("archived")]
            if len(archived_index) > max_archived:
                drop = set(archived_index[: len(archived_index) - max_archived])
                turns = [turn for i, turn in enumerate(turns) if i not in drop]
        return {
            "key": self.key,
            "updated_at": time.time(),
            "turns": turns,
            "summary": self.summary,
            "title": self.title,
            "mode": self.mode,
            "actions": list(self.actions),
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Conversation":
        conv = cls(key=str(data.get("key", "")), summary=str(data.get("summary") or ""))
        conv.title = str(data.get("title") or "")[:40]
        # 老会话文件没有 mode 字段：按 work 处理，免得升级后老会话突然不能干活
        mode = str(data.get("mode") or "").strip().lower()
        conv.mode = mode if mode in {"chat", "work"} else "work"
        for item in data.get("turns") or []:
            if not isinstance(item, dict):
                continue
            role = item.get("role")
            content = item.get("content")
            if role in {"user", "assistant"} and isinstance(content, str):
                turn = {"role": role, "content": content}
                # 旧记录没有发送时间，不能用会话更新时间或归档时间代替。
                at = item.get("at")
                if isinstance(at, int) and at > 0:
                    turn["at"] = at
                if item.get("display_only"):
                    turn["display_only"] = True
                # 归档标记必须跟着落盘/读回：丢了它，旧轮会重新进上下文，
                # 摘要刚压掉的东西又原样发一遍（钱白花）。
                if item.get("archived"):
                    turn["archived"] = True
                    try:
                        turn["archived_at"] = float(item.get("archived_at") or 0)
                    except (TypeError, ValueError):
                        turn["archived_at"] = 0.0
                media = item.get("images")
                if isinstance(media, list):
                    refs = [
                        ref
                        for ref in media
                        if isinstance(ref, dict) and isinstance(ref.get("id"), str)
                    ]
                    if refs:
                        turn["images"] = refs
                steps = item.get("steps")
                if isinstance(steps, list):
                    clean = [step for step in steps if isinstance(step, dict)]
                    if clean:
                        turn["steps"] = clean[:80]
                        try:
                            turn["elapsed"] = float(item.get("elapsed") or 0)
                        except (TypeError, ValueError):
                            turn["elapsed"] = 0.0
                conv.turns.append(turn)
        for item in data.get("actions") or []:
            if isinstance(item, dict) and item.get("tool"):
                try:
                    at = float(item.get("at") or 0)
                except (TypeError, ValueError):
                    at = 0.0
                conv.actions.append(
                    {
                        "tool": str(item.get("tool") or ""),
                        "summary": str(item.get("summary") or "")[:80],
                        # 老文件没有 at：当成"很久以前"，actions_note() 会把它滤掉
                        "at": at,
                    }
                )
        return conv

    def build_messages(
        self,
        system_prompt: str,
        *,
        max_turns: int = 10,
        char_budget: int = 4000,
        drop_last_user: bool = False,
    ) -> list[dict[str, str]]:
        """拼出可直接发给模型的 messages 列表。

        ``drop_last_user``：宿主为了防丢消息，会在 turn 前先把这句 add_user 落盘
        （``echo_pending``）；这时渲染历史要把它剔掉，再在 agent 里带上本轮完整内容
        追加一次，否则模型会看到两遍同样的话（2026-12-06「叫两遍」）。
        """
        if max_turns <= 0:
            history: list[dict[str, str]] = []
        else:
            # 只显示 / 已归档的记录在这里一起剔掉：
            # 前者是桌面任务补的，后者是已经压进摘要的旧轮（记录留着，模型看不见）。
            real = self.live_turns
            if drop_last_user and real and real[-1].get("role") == "user":
                real = real[:-1]
            history = real[-max_turns * 2 :]

        picked: list[dict[str, str]] = []
        used = 0
        for item in reversed(history):
            cost = len(item.get("content", ""))
            # char_budget <= 0 表示不按字数截断，完全交给 token 归档来管
            if char_budget > 0 and picked and used + cost > char_budget:
                break
            picked.append(item)
            used += cost
        picked.reverse()

        while picked and picked[0]["role"] != "user":
            picked.pop(0)

        messages: list[dict[str, str]] = []
        system_text = system_prompt
        if self.summary:
            block = f"【你记得的事（摘要）】\n{self.summary}"
            system_text = f"{system_prompt}\n\n{block}" if system_prompt else block
        if system_text:
            messages.append({"role": "system", "content": system_text})
        # 只把 role/content 交给模型；images 是页面用的历史缓存字段，
        # 留在 turn 里但不能混进 messages，否则 OpenAI 兼容接口会报未知字段。
        messages.extend(
            {"role": item["role"], "content": item.get("content", "")}
            for item in picked
        )
        return messages


class SessionStore:
    """会话仓库。

    persist_dir 给了就把会话落盘，没给就纯内存（测试和临时运行用）。
    ttl_seconds 决定磁盘上的会话多久后作废，默认 24 小时。
    """

    def __init__(
        self,
        *,
        idle_timeout: float = 3600.0,
        max_sessions: int = 2000,
        persist_dir: str | os.PathLike[str] | None = None,
        ttl_seconds: float = 24 * 3600,
        max_turns: int = 0,
    ) -> None:
        self._items: dict[str, Conversation] = {}
        self._idle_timeout = idle_timeout
        self._max_sessions = max_sessions
        self._ttl_seconds = ttl_seconds
        self._max_turns = max_turns
        self._persist_dir = Path(persist_dir) if persist_dir else None
        self._last_purge = 0.0
        self._saved_once = False
        if self._persist_dir is not None:
            try:
                self._persist_dir.mkdir(parents=True, exist_ok=True)
                logger.info("会话目录：%s", self._persist_dir.resolve())
            except OSError as exc:
                logger.warning("会话目录创建失败，退化为纯内存：%s", exc)
                self._persist_dir = None
        else:
            logger.info("会话持久化：关闭（只在内存里）")

    # —— 文件路径 ——
    def _path_for(self, key: str) -> Path:
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:16]
        return self._persist_dir / f"{digest}.json"  # type: ignore[union-attr]

    # —— 读写 ——
    def _load(self, key: str) -> Conversation | None:
        if self._persist_dir is None:
            return None
        path = self._path_for(key)
        if not path.is_file():
            return None
        try:
            raw = path.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, ValueError) as exc:
            logger.warning("会话文件损坏，忽略：%s（%s）", path.name, exc)
            return None

        updated_at = float(data.get("updated_at") or 0)
        if self._ttl_seconds > 0 and time.time() - updated_at > self._ttl_seconds:
            logger.info("会话已过期，丢弃：%s", key)
            self._delete_file(path)
            return None

        conv = Conversation.from_dict(data)
        conv.key = key
        if not conv.turns:
            return None
        logger.debug("恢复会话 %s（%d 条）", key, len(conv.turns))
        return conv

    def _save(self, conv: Conversation) -> None:
        if self._persist_dir is None:
            logger.debug("会话持久化未启用，跳过 %s", conv.key)
            return
        path = self._path_for(conv.key)
        try:
            payload = json.dumps(
                conv.to_dict(max_archived=ARCHIVE_KEEP_TURNS), ensure_ascii=False
            )
            if len(payload.encode("utf-8")) > MAX_FILE_BYTES:
                logger.warning("会话过大，跳过落盘：%s", conv.key)
                return
            tmp = path.with_suffix(".tmp")
            tmp.write_text(payload, encoding="utf-8")
            os.replace(tmp, path)  # 原子替换，避免写一半断电
            if not self._saved_once:
                self._saved_once = True
                logger.info("会话首次写入成功：%s", path.resolve())
        except OSError as exc:
            logger.warning("会话落盘失败（不影响聊天）：%s", exc)

    def _delete_file(self, path: Path) -> None:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            pass

    # —— 对外接口 ——
    def set_max_turns(self, value: int) -> None:
        """运行中调整每会话保留的轮数（界面改「上下文上限」时用）。

        用 list() 快照：HTTP 线程改的同时，agent 线程可能在 get() 里新增会话，
        直接遍历活字典会抛 "dictionary changed size during iteration"。
        """
        self._max_turns = int(value)
        for conv in list(self._items.values()):
            conv.max_turns = self._max_turns

    def get(self, key: str) -> Conversation:
        conv = self._items.get(key)
        if conv is not None:
            return conv

        conv = self._load(key) or Conversation(key=key)
        conv.on_change = self._save
        conv.max_turns = self._max_turns
        self._items[key] = conv
        return conv

    def reset(self, key: str) -> None:
        """彻底忘掉这个人：内存里的对话、摘要，以及磁盘上的文件。"""
        conv = self._items.get(key)
        if conv is not None:
            conv.clear()
        if self._persist_dir is not None:
            self._delete_file(self._path_for(key))

    def clear_all(self) -> int:
        """清空所有会话（内存 + 磁盘），返回删掉的会话文件数。

        设置页的「删除文字缓存」用；人设、长期笔记、导入记忆不在这个目录，
        不会被碰。
        """
        for conv in list(self._items.values()):
            conv.clear()
        self._items.clear()
        removed = 0
        if self._persist_dir is not None:
            for path in self._persist_dir.glob("*.json"):
                if path.is_file():
                    self._delete_file(path)
                    removed += 1
        return removed

    def drop(self, key: str) -> None:
        self._items.pop(key, None)
        if self._persist_dir is not None:
            self._delete_file(self._path_for(key))

    def prune(self, now: float | None = None) -> int:
        now = time.monotonic() if now is None else now
        stale = [
            key
            for key, conv in self._items.items()
            if now - conv.last_active > self._idle_timeout
        ]
        for key in stale:
            # 只从内存里移除，磁盘上留着，回来还能接上
            self._items.pop(key, None)

        if len(self._items) > self._max_sessions:
            ordered: Iterable[tuple[str, Conversation]] = sorted(
                self._items.items(), key=lambda kv: kv[1].last_active
            )
            overflow = len(self._items) - self._max_sessions
            for key, _ in list(ordered)[:overflow]:
                self._items.pop(key, None)

        self._purge_files()
        return len(stale)

    def _purge_files(self) -> None:
        """每 10 分钟最多扫一次目录，删掉过期文件。"""
        if self._persist_dir is None or self._ttl_seconds <= 0:
            return
        wall = time.time()
        if wall - self._last_purge < 600:
            return
        self._last_purge = wall
        try:
            for path in self._persist_dir.glob("*.json"):
                if wall - path.stat().st_mtime > self._ttl_seconds:
                    self._delete_file(path)
        except OSError as exc:
            logger.debug("清理过期会话失败：%s", exc)

    def __len__(self) -> int:
        return len(self._items)

    def items(self) -> list[tuple[str, Conversation]]:
        """给主动消息这类后台功能用：列出当前内存里的会话。"""
        return list(self._items.items())

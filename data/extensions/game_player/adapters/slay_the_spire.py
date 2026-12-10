"""《杀戮尖塔》CommunicationMod 适配器。

严格遵守 CommunicationMod 指令索引约定：
- PLAY <card_index> [target_index]：card_index 为 1-based，target_index 为 0-based
- POTION USE <slot> [target_index]：slot 与 target_index 均为 0-based
- CHOOSE <idx>：0-based，对应 choice_list 下标
- 所有候选动作以 available_commands 为硬边界，绝不生成非法指令
"""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from ..protocol import ActionSpec, GameAdapter, GameObservation

_NODE_SYMBOL_LABEL: dict[str, str] = {
    "M": "普通怪",
    "E": "精英",
    "$": "商店",
    "R": "篝火",
    "?": "问号事件",
    "T": "宝箱",
    "B": "Boss",
}

_DAMAGE_NUM_RE = re.compile(r"deal\s+(\d+)\s+damage|造成\s*(\d+)\s*点伤害", re.IGNORECASE)


def _card_label(card: dict[str, Any]) -> str:
    name = str(card.get("name") or card.get("id") or "Unknown")
    cost = card.get("cost")
    cost_txt = f"{cost}费" if cost is not None else ""
    ctype = str(card.get("type") or "").upper()
    parts = [p for p in (cost_txt, ctype) if p]
    suffix = f" ({', '.join(parts)})" if parts else ""
    return f"{name}{suffix}"


def _rough_card_damage(card: dict[str, Any]) -> int:
    if str(card.get("type") or "").upper() != "ATTACK":
        return 0
    if isinstance(card.get("damage"), (int, float)):
        return max(0, int(card["damage"]))
    desc = str(card.get("description") or "")
    m = _DAMAGE_NUM_RE.search(desc)
    if m:
        return int(m.group(1) or m.group(2) or 0)
    # 粗略兜底：基础打击类牌按 6 算
    return 6


class SlayTheSpireAdapter(GameAdapter):
    """《杀戮尖塔》CommunicationMod 状态解析与指令映射适配器。"""

    game_id = "slay_the_spire"

    def __init__(self) -> None:
        self._visited_shop_floor: int = -1

    def parse_state(self, raw: dict[str, Any]) -> GameObservation:
        game_state = raw.get("game_state") if isinstance(raw.get("game_state"), dict) else raw
        if not isinstance(game_state, dict):
            game_state = {}

        avail = {
            str(c).strip().lower()
            for c in (raw.get("available_commands") or game_state.get("available_commands") or [])
            if str(c).strip()
        }
        choice_list = [str(x) for x in (game_state.get("choice_list") or [])]
        screen_state = (
            game_state.get("screen_state")
            if isinstance(game_state.get("screen_state"), dict)
            else {}
        )
        combat = (
            game_state.get("combat_state")
            if isinstance(game_state.get("combat_state"), dict)
            else {}
        )

        raw_screen = str(game_state.get("screen_type") or "NONE").upper()
        if raw_screen == "NONE" and combat:
            screen_type = "COMBAT"
        else:
            screen_type = raw_screen

        cur_hp = int(game_state.get("current_hp", 0) or 0)
        max_hp = int(game_state.get("max_hp", 0) or 0)
        floor = int(game_state.get("floor", 0) or 0)
        gold = int(game_state.get("gold", 0) or 0)
        act = int(game_state.get("act", 1) or 1)
        room_type = str(game_state.get("room_type") or "")

        facts: dict[str, Any] = {
            "act": act,
            "floor": floor,
            "hp": f"{cur_hp}/{max_hp}" if max_hp else str(cur_hp),
            "gold": gold,
            "room_type": room_type,
        }
        legal: dict[str, ActionSpec] = {}
        milestone = ""

        if screen_type == "COMBAT":
            combat_facts, legal, combat_milestone = self._parse_combat(
                game_state, combat, avail, cur_hp, max_hp, room_type
            )
            facts["combat"] = combat_facts
            milestone = combat_milestone
        else:
            if screen_type == "SHOP_SCREEN":
                self._visited_shop_floor = floor
            screen_facts, legal = self._parse_non_combat(
                screen_type, screen_state, choice_list, avail, gold, floor=floor
            )
            if screen_facts:
                facts["screen"] = screen_facts
            if screen_type == "BOSS_REWARD":
                milestone = "boss_relic"
            elif screen_type == "GAME_OVER":
                milestone = "game_over"

        if not milestone and max_hp > 0 and cur_hp > 0 and (cur_hp / max_hp) <= 0.30:
            milestone = "low_hp"

        digest = self._make_digest(screen_type, floor, facts, choice_list, avail)
        return GameObservation(
            game_id=self.game_id,
            screen_type=screen_type,
            facts=facts,
            legal_actions=legal,
            state_digest=digest,
            milestone=milestone,
        )

    def _parse_combat(
        self,
        game_state: dict[str, Any],
        combat: dict[str, Any],
        avail: set[str],
        cur_hp: int,
        max_hp: int,
        room_type: str,
    ) -> tuple[dict[str, Any], dict[str, ActionSpec], str]:
        player = combat.get("player") if isinstance(combat.get("player"), dict) else {}
        monsters = combat.get("monsters") if isinstance(combat.get("monsters"), list) else []
        hand = combat.get("hand") if isinstance(combat.get("hand"), list) else []
        potions = game_state.get("potions") if isinstance(game_state.get("potions"), list) else []

        turn = int(combat.get("turn", 1) or 1)
        block = int(player.get("block", 0) or 0)
        energy = int(player.get("energy", 0) or 0)
        p_hp = int(player.get("current_hp", cur_hp) or cur_hp)
        p_max = int(player.get("max_hp", max_hp) or max_hp)

        alive_monsters: list[tuple[int, dict[str, Any]]] = []
        monster_facts: list[dict[str, Any]] = []
        incoming_damage = 0
        total_monster_hp = 0

        for idx, m in enumerate(monsters):
            if not isinstance(m, dict):
                continue
            m_hp = int(m.get("current_hp", 0) or 0)
            if m.get("is_gone") or m.get("half_dead") or m_hp <= 0:
                continue
            alive_monsters.append((idx, m))
            m_max = int(m.get("max_hp", m_hp) or m_hp)
            m_block = int(m.get("block", 0) or 0)
            intent = str(m.get("intent") or "UNKNOWN").upper()
            adj_dmg = int(m.get("move_adjusted_damage", 0) or 0)
            hits = max(1, int(m.get("move_hits", 1) or 1))
            if adj_dmg > 0 and ("ATTACK" in intent or m.get("move_adjusted_damage") is not None):
                incoming_damage += adj_dmg * hits
            total_monster_hp += m_hp + m_block
            intent_str = (
                f"{intent} {adj_dmg}x{hits}" if adj_dmg > 0 and hits > 1
                else (f"{intent} {adj_dmg}" if adj_dmg > 0 else intent)
            )
            monster_facts.append(
                {
                    "idx": idx,
                    "name": str(m.get("name") or m.get("id") or f"Monster#{idx}"),
                    "hp": f"{m_hp}/{m_max}",
                    "block": m_block,
                    "intent": intent_str,
                }
            )

        net_unblocked = max(0, incoming_damage - block)

        # 粗略斩杀提示：按当前能量内可打出攻击牌的伤害总和估算
        playable_attacks: list[tuple[int, int]] = []
        for card in hand:
            if not isinstance(card, dict) or not card.get("is_playable"):
                continue
            dmg = _rough_card_damage(card)
            if dmg > 0:
                cost = max(0, int(card.get("cost", 0) or 0))
                playable_attacks.append((cost, dmg))
        playable_attacks.sort(key=lambda pair: (pair[0], -pair[1]))
        rem_energy = energy
        est_dmg = 0
        for cost, dmg in playable_attacks:
            if cost <= rem_energy:
                rem_energy -= cost
                est_dmg += dmg
        possible_lethal = bool(alive_monsters) and est_dmg >= total_monster_hp

        legal: dict[str, ActionSpec] = {}
        seq = 0

        # 1. 出牌：card_index 为 1-based，target_index 为 0-based
        if "play" in avail:
            for card_idx, card in enumerate(hand, start=1):
                if not isinstance(card, dict) or not card.get("is_playable"):
                    continue
                label = _card_label(card)
                if card.get("has_target"):
                    for m_idx, m in alive_monsters:
                        m_name = str(m.get("name") or m.get("id") or f"Monster#{m_idx}")
                        m_hp = int(m.get("current_hp", 0) or 0)
                        aid = f"a{seq}"
                        seq += 1
                        legal[aid] = ActionSpec(
                            id=aid,
                            description=f"PLAY {label} -> [{m_idx}] {m_name} (HP {m_hp})",
                            command=f"PLAY {card_idx} {m_idx}",
                            meta={"kind": "play", "card_index": card_idx, "target_index": m_idx},
                        )
                else:
                    aid = f"a{seq}"
                    seq += 1
                    legal[aid] = ActionSpec(
                        id=aid,
                        description=f"PLAY {label}",
                        command=f"PLAY {card_idx}",
                        meta={"kind": "play", "card_index": card_idx},
                    )

        # 2. 喝药：slot 与 target_index 均为 0-based
        if "potion" in avail:
            for slot, pot in enumerate(potions):
                if not isinstance(pot, dict):
                    continue
                if pot.get("id") == "Potion Slot" or not pot.get("can_use"):
                    continue
                pname = str(pot.get("name") or pot.get("id") or f"Potion#{slot}")
                if pot.get("requires_target"):
                    for m_idx, m in alive_monsters:
                        m_name = str(m.get("name") or m.get("id") or f"Monster#{m_idx}")
                        aid = f"p{slot}_{m_idx}"
                        legal[aid] = ActionSpec(
                            id=aid,
                            description=f"POTION USE {pname} -> [{m_idx}] {m_name}",
                            command=f"POTION USE {slot} {m_idx}",
                            meta={"kind": "potion", "slot": slot, "target_index": m_idx},
                        )
                else:
                    aid = f"p{slot}"
                    legal[aid] = ActionSpec(
                        id=aid,
                        description=f"POTION USE {pname}",
                        command=f"POTION USE {slot}",
                        meta={"kind": "potion", "slot": slot},
                    )

        # 3. 结束回合：能量归零或无牌可出时提供 END；还有能量且有可出牌时不提供 END，
        # 避免多张可出牌分摊概率后让 END 凭 0.18 低置信度胜出导致空过回合
        has_playable = any(spec.meta.get("kind") == "play" for spec in legal.values())
        if "end" in avail and (not has_playable or energy <= 0):
            legal["end"] = ActionSpec(
                id="end",
                description=(
                    f"END 结束本回合（剩余能量 {energy}，预计承受 {net_unblocked} 点未格挡伤害）"
                ),
                command="END",
                meta={"kind": "end"},
            )

        combat_facts: dict[str, Any] = {
            "turn": turn,
            "hp": f"{p_hp}/{p_max}" if p_max else str(p_hp),
            "block": block,
            "energy": energy,
            "incoming_damage": incoming_damage,
            "net_unblocked_damage": net_unblocked,
            "possible_lethal": possible_lethal,
            "monsters": monster_facts,
            "hand": [
                {
                    "idx": i,
                    "name": str(c.get("name") or c.get("id") or ""),
                    "cost": c.get("cost"),
                    "playable": bool(c.get("is_playable")),
                }
                for i, c in enumerate(hand, start=1)
                if isinstance(c, dict)
            ],
        }

        milestone = ""
        if turn == 1:
            milestone = "boss_encounter" if "boss" in room_type.lower() else "combat_start"
        return combat_facts, legal, milestone

    def _parse_non_combat(
        self,
        screen_type: str,
        screen_state: dict[str, Any],
        choice_list: list[str],
        avail: set[str],
        gold: int,
        *,
        floor: int = 0,
    ) -> tuple[dict[str, Any], dict[str, ActionSpec]]:
        facts: dict[str, Any] = {}
        legal: dict[str, ActionSpec] = {}

        # 同层已经逛完商店点过离开后，回到 SHOP_ROOM 直接前进不再重复点商人
        skip_reenter_shop = (
            screen_type == "SHOP_ROOM"
            and floor > 0
            and self._visited_shop_floor == floor
            and "proceed" in avail
        )
        if "choose" in avail and not skip_reenter_shop:
            labels = self._describe_choices(screen_type, screen_state, choice_list)
            for idx, desc in enumerate(labels):
                aid = f"c{idx}"
                legal[aid] = ActionSpec(
                    id=aid,
                    description=desc,
                    command=f"CHOOSE {idx}",
                    meta={"kind": "choose", "index": idx},
                )
            if screen_type == "SHOP_SCREEN":
                facts["gold"] = gold
            elif screen_type == "EVENT":
                facts["event_name"] = str(screen_state.get("event_name") or "")
            elif screen_type == "MAP":
                facts["next_nodes_count"] = len(labels)

        nav_cmds = (
            ("confirm", "CONFIRM 确认当前选择"),
            ("proceed", "PROCEED 继续前进"),
            ("skip", "SKIP 跳过当前奖励"),
            ("leave", "LEAVE 离开当前界面"),
            ("return", "RETURN 返回上一界面"),
            ("cancel", "CANCEL 取消当前选择"),
        )
        # 战斗奖励页还有未拿的金币/遗物时，先不给 PROCEED，避免白白扔掉宝箱遗物和金币
        has_free_loot = False
        if screen_type == "COMBAT_REWARD" and "choose" in avail:
            for rw in (screen_state.get("rewards") or []):
                if isinstance(rw, dict) and str(rw.get("reward_type") or "").upper() in (
                    "GOLD",
                    "STOLEN_GOLD",
                    "RELIC",
                    "SAPPHIRE_KEY",
                    "EMERALD_KEY",
                ):
                    has_free_loot = True
                    break

        for cmd_key, label in nav_cmds:
            # 地图已有可选节点时，不提供返回/取消，避免在地图与上一个房间之间反复横跳
            if screen_type == "MAP" and legal and cmd_key in ("return", "cancel"):
                continue
            # 选牌确认页（GRID / HAND_SELECT）已有 confirm 时不提供 cancel，避免选牌与取消无限来回
            if screen_type in ("GRID", "HAND_SELECT") and "confirm" in avail and cmd_key == "cancel":
                continue
            if has_free_loot and cmd_key == "proceed":
                continue
            if cmd_key in avail:
                legal[cmd_key] = ActionSpec(
                    id=cmd_key,
                    description=label,
                    command=cmd_key.upper(),
                    meta={"kind": cmd_key},
                )

        # 过场动画/对话等待（如开局涅奥对话出现选项前的短暂过渡）
        if not legal and "wait" in avail:
            legal["wait"] = ActionSpec(
                id="wait",
                description="WAIT 等待当前动画或对话结束",
                command="WAIT 30",
                meta={"kind": "wait"},
            )

        return facts, legal

    def _describe_choices(
        self,
        screen_type: str,
        screen_state: dict[str, Any],
        choice_list: list[str],
    ) -> list[str]:
        if screen_type == "MAP":
            nodes = screen_state.get("next_nodes") or []
            if nodes and len(nodes) == len(choice_list):
                out = []
                for idx, node in enumerate(nodes):
                    if isinstance(node, dict):
                        sym = str(node.get("symbol") or "?")
                        kind = _NODE_SYMBOL_LABEL.get(sym, sym)
                        out.append(
                            f"前往 [{idx}] {kind} (x={node.get('x')}, y={node.get('y')})"
                        )
                    else:
                        out.append(f"前往 [{idx}] {choice_list[idx]}")
                return out
        elif screen_type in ("CARD_REWARD", "GRID", "HAND_SELECT"):
            cards = screen_state.get("cards") or []
            if cards and len(cards) == len(choice_list):
                return [
                    f"选择 [{idx}] {_card_label(c)}"
                    if isinstance(c, dict)
                    else f"选择 [{idx}] {choice_list[idx]}"
                    for idx, c in enumerate(cards)
                ]
        elif screen_type == "COMBAT_REWARD":
            rewards = screen_state.get("rewards") or []
            if rewards and len(rewards) == len(choice_list):
                out = []
                for idx, rw in enumerate(rewards):
                    if isinstance(rw, dict):
                        rtype = str(rw.get("reward_type") or choice_list[idx])
                        extra = (
                            f" {rw['gold']}G"
                            if "gold" in rw
                            else (
                                f" {rw['relic'].get('name', '')}"
                                if isinstance(rw.get("relic"), dict)
                                else (
                                    f" {rw['potion'].get('name', '')}"
                                    if isinstance(rw.get("potion"), dict)
                                    else ""
                                )
                            )
                        )
                        out.append(f"领取 [{idx}] {rtype}{extra}")
                    else:
                        out.append(f"领取 [{idx}] {choice_list[idx]}")
                return out
        elif screen_type == "EVENT":
            options = [
                opt
                for opt in (screen_state.get("options") or [])
                if isinstance(opt, dict) and not opt.get("disabled")
            ]
            if options and len(options) == len(choice_list):
                return [
                    f"事件选项 [{idx}] {opt.get('text') or choice_list[idx]}"
                    for idx, opt in enumerate(options)
                ]
        elif screen_type == "REST":
            opts = screen_state.get("rest_options") or choice_list
            return [f"篝火选项 [{idx}] {opt}" for idx, opt in enumerate(opts)]
        elif screen_type == "SHOP_SCREEN":
            return [f"商店购买/操作 [{idx}] {item}" for idx, item in enumerate(choice_list)]

        return [f"选择 [{idx}] {item}" for idx, item in enumerate(choice_list)]

    def fallback_action(self, obs: GameObservation) -> ActionSpec | None:
        if not obs.legal_actions:
            return None
        if obs.screen_type == "COMBAT":
            # 优先出牌而不是空过回合；实在无牌可出时再 END
            for spec in obs.legal_actions.values():
                if spec.meta.get("kind") == "play":
                    return spec
            if "end" in obs.legal_actions:
                return obs.legal_actions["end"]
            return next(iter(obs.legal_actions.values()))
        if obs.screen_type in ("MAP", "EVENT", "REST"):
            for spec in obs.legal_actions.values():
                if spec.meta.get("kind") == "choose":
                    return spec
        for key in ("proceed", "confirm", "leave", "skip", "return", "cancel"):
            if key in obs.legal_actions:
                return obs.legal_actions[key]
        return next(iter(obs.legal_actions.values()))

    @staticmethod
    def _make_digest(
        screen_type: str,
        floor: int,
        facts: dict[str, Any],
        choice_list: list[str],
        avail: set[str],
    ) -> str:
        payload = {
            "screen_type": screen_type,
            "floor": floor,
            "facts": facts,
            "choice_list": choice_list,
            "avail": sorted(avail),
        }
        raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha1(raw).hexdigest()[:12]

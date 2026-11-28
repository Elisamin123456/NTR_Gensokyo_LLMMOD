"""Read off-screen activity already recorded by the original simulation."""
import re

from .model_prompt import SLOTS, room_label
from .role_context import HERO_NAMES


RIVAL_NOTE = re.compile(r"^(?P<day>\d+)日目(?P<time>[^：:]+)[：:](?P<text>.*)$")
NOTE_TIMES = {"早朝": "清晨", "早上": "上午", "午前": "上午", "白天": "中午", "晚上": "夜晚"}
RIVAL_ACTIONS = {
    "話す": ("与{other}交谈。", "与{other}交谈。"),
    "手伝う": ("帮了{other}的忙。", "得到了{other}的帮助。"),
    "褒める": ("称赞了{other}。", "得到了{other}的称赞。"),
    "謝る": ("向{other}道歉。", "收到了{other}的道歉。"),
}


def _rooms(state):
    actors = {key: state.get(key, {}) for key in ("pc", "rival")}
    actors.update({name: row for name, row in state.get("heroines", {}).items() if name in HERO_NAMES})
    return {name: row["room"] for name, row in actors.items() if row.get("room")}


def _company(rooms, actor, room):
    return {other for other, location in rooms.items() if location == room and other not in ("pc", actor)}


def _name(names, actor):
    return names.get(actor) or HERO_NAMES.get(actor, "对手")


def _shared_room(rooms, actor, peer):
    room = rooms.get(actor)
    return room if room and rooms.get(peer) == room else None


def _presence(before, after, names):
    if not after.get("pc"):
        return
    for actor, room in after.items():
        if actor == "pc" or room == after["pc"] or not (place := room_label(room)):
            continue
        previous = before.get(actor)
        current_company = _company(after, actor, room)
        previous_company = _company(before, actor, previous)
        parts = []
        if previous != room and (origin := room_label(previous)):
            parts.append(f"从{origin}来到{place}")
        if current_company and (previous != room or current_company != previous_company):
            parts.append("与" + "、".join(_name(names, peer) for peer in sorted(current_company)) + "同处")
        elif previous == room and previous_company and not current_company:
            parts.append("此时独处")
        if parts:
            yield actor, place, "，".join(parts) + "。"


def _new_notes(before, after):
    for overlap in range(min(len(before), len(after)), 0, -1):
        if before[-overlap:] == after[:overlap]:
            return after[overlap:]
    return after


def _rival_actions(before, after, rooms_before, rooms_after, names, catalog):
    aliases = {}
    for actor in HERO_NAMES:
        if actor in after.get("heroines", {}):
            for name in {HERO_NAMES[actor], names.get(actor), *catalog.get(actor, {}).get("aliases", ())} - {None, ""}:
                aliases.setdefault(name, set()).add(actor)
    if not aliases:
        return
    alternatives = "|".join(re.escape(name) for name in sorted(aliases, key=len, reverse=True))
    actions = "|".join(RIVAL_ACTIONS)
    pattern = re.compile(rf"(?P<name>{alternatives})(?P<direction>に|から)(?P<action>{actions})")
    for note in _new_notes(before.get("rival_log", []), after.get("rival_log", [])):
        if not (stamp := RIVAL_NOTE.fullmatch(note)):
            continue
        # The parenthesized suffix is the original stat feedback.
        match = pattern.fullmatch(stamp["text"].split("（", 1)[0].strip())
        if not match or len(aliases[match["name"]]) != 1:
            continue
        actor = next(iter(aliases[match["name"]]))
        day, time = int(stamp["day"]), NOTE_TIMES.get(stamp["time"], stamp["time"])
        current_room = _shared_room(rooms_after, actor, "rival")
        place = room_label(current_room) if current_room == _shared_room(rooms_before, actor, "rival") else ""
        sender, receiver = (actor, "rival") if match["direction"] == "から" else ("rival", actor)
        sent, received = RIVAL_ACTIONS[match["action"]]
        yield sender, day, time, place, sent.format(other=_name(names, receiver))
        yield receiver, day, time, place, received.format(other=_name(names, sender))


def _friend_chats(before, after, rooms_after, names):
    previous, current = before.get("heroines", {}), after.get("heroines", {})
    same_slot = (before.get("day"), before.get("slot")) == (after.get("day"), after.get("slot"))
    for actor, row in current.items():
        if actor not in HERO_NAMES:
            continue
        for peer in sorted(set(row.get("chat_with_slot", []))):
            if peer not in HERO_NAMES or actor >= peer or actor not in current.get(peer, {}).get("chat_with_slot", []):
                continue
            if same_slot and peer in previous.get(actor, {}).get("chat_with_slot", []):
                continue
            room = _shared_room(rooms_after, actor, peer)
            for participant, other in ((actor, peer), (peer, actor)):
                yield participant, room_label(room), f"与{_name(names, other)}交谈。"


def background_activity(record, names, catalog):
    before, after = record["state_before"], record["state_after"]
    rooms_before, rooms_after = _rooms(before), _rooms(after)
    yield from _rival_actions(before, after, rooms_before, rooms_after, names, catalog)
    if after.get("day") is not None:
        for actor, place, action in _presence(rooms_before, rooms_after, names):
            yield actor, after["day"], SLOTS.get(after.get("slot"), ""), place, action
        for actor, place, action in _friend_chats(before, after, rooms_after, names):
            yield actor, after["day"], SLOTS.get(after.get("slot"), ""), place, action

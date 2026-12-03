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
        previous_company = _company(before, actor, previous) if previous != before.get("pc") else set()
        parts = []
        if previous != room and (origin := room_label(previous)):
            parts.append(f"从{origin}来到{place}")
        new_company = current_company and (previous != room or current_company != previous_company)
        if new_company:
            parts.append("与" + "、".join(_name(names, peer) for peer in sorted(current_company)) + "同处")
        elif previous == room and previous_company and not current_company:
            parts.append("此时独处")
        if parts:
            with_rival = bool(new_company and (actor == "rival" or "rival" in current_company))
            yield actor, room, place, "，".join(parts) + "。", with_rival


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
        yield day, time, place, {sender: sent.format(other=_name(names, receiver)),
                                 receiver: received.format(other=_name(names, sender))}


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
            yield room_label(room), {actor: f"与{_name(names, peer)}交谈。", peer: f"与{_name(names, actor)}交谈。"}


def _knowledge_updates(before, after, names):
    previous, current = before.get("heroines", {}), after.get("heroines", {})
    for actor, row in current.items():
        if actor not in HERO_NAMES or not isinstance(row, dict):
            continue
        old_items = previous.get(actor, {}).get("knowledge", []) if isinstance(previous.get(actor), dict) else []
        new_items = row.get("knowledge", [])
        if not isinstance(new_items, list) or len(new_items) <= len(old_items):
            continue
        for item in new_items[len(old_items):]:
            if not isinstance(item, dict):
                continue
            about = _name(names, item.get("about", "")) if item.get("about") else ""
            who = names.get("pc", "玩家") if item.get("actor") == "pc" else _name(names, item.get("actor", "")) if item.get("actor") else ""
            place = room_label(item.get("place", "")) or room_label(item.get("room", ""))
            source = "亲眼看到" if item.get("source") == "seen" else "听说"
            kind = str(item.get("kind", ""))
            if kind == "entered" and who and about:
                text = f"{source}{who}与{about}一起进入了{place or '房间'}。"
            elif who and about:
                text = f"{source}关于{who}与{about}的异常动向（{kind}）。"
            elif about:
                text = f"{source}关于{about}的动向（{kind}）。"
            else:
                continue
            yield room_label(item.get("room", "")) or place, {actor: text}


def _event(kind, important, day, time, place, per_actor, names):
    return {"kind": kind, "important": important, "actors": tuple(per_actor), "day": int(day), "time": time,
            "place": place, "summary": "".join(_name(names, actor) + action for actor, action in per_actor.items()),
            "per_actor": per_actor}


def background_events(record, names, catalog):
    before, after = record["state_before"], record["state_after"]
    rooms_before, rooms_after = _rooms(before), _rooms(after)
    events = [_event("rival_action", True, day, time, place, per_actor, names)
              for day, time, place, per_actor in _rival_actions(before, after, rooms_before, rooms_after, names, catalog)]
    if after.get("day") is None:
        return events
    day, time = after["day"], SLOTS.get(after.get("slot"), "")
    presence = {}
    for actor, room, place, action, important in _presence(rooms_before, rooms_after, names):
        presence.setdefault((important, room if important else actor, place), {})[actor] = action
    events.extend(_event("presence", important, day, time, place, per_actor, names)
                  for (important, _, place), per_actor in presence.items())
    events.extend(_event("friend_chat", True, day, time, place, per_actor, names)
                  for place, per_actor in _friend_chats(before, after, rooms_after, names))
    events.extend(_event("knowledge", True, day, time, place, per_actor, names)
                  for place, per_actor in _knowledge_updates(before, after, names))
    return events


def background_activity(record, names, catalog):
    for event in background_events(record, names, catalog):
        for actor, action in event["per_actor"].items():
            yield actor, event["day"], event["time"], event["place"], action

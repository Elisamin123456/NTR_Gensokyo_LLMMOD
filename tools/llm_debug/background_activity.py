"""Read off-screen activity already recorded by the original simulation."""
import re

from .i18n import normalize_locale, t
from .model_prompt import SLOTS, room_label
from .role_context import HERO_NAMES


RIVAL_NOTE = re.compile(r"^(?P<day>\d+)日目(?P<time>[^：:]+)[：:](?P<text>.*)$")
ZH_RIVAL_NOTE = re.compile(r"^第?(?P<day>\d+)天\s*(?P<time>[^：:]+)[：:](?P<text>.*)$")
EN_RIVAL_NOTE = re.compile(r"^Day\s+(?P<day>\d+)\s+(?P<time>[^:]+):\s*(?P<text>.*)$", re.I)
NOTE_TIMES = {"早朝": "清晨", "早上": "上午", "午前": "上午", "朝": "上午", "白天": "中午", "昼": "中午",
              "午後": "下午", "夕方": "傍晚", "夜": "夜晚", "晚上": "夜晚", "深夜": "深夜"}
RIVAL_ACTIONS = {
    "話す": ("与{other}交谈。", "与{other}交谈。"),
    "手伝う": ("帮了{other}的忙。", "得到了{other}的帮助。"),
    "褒める": ("称赞了{other}。", "得到了{other}的称赞。"),
    "謝る": ("向{other}道歉。", "收到了{other}的道歉。"),
}


RIVAL_ACTIONS_EN = {
    "話す": ("talked with {other}.", "talked with {other}."),
    "手伝う": ("helped {other}.", "received help from {other}."),
    "褒める": ("complimented {other}.", "received a compliment from {other}."),
    "謝る": ("apologized to {other}.", "received an apology from {other}."),
}
RIVAL_ACTION_NAMES = {
    "talk": "話す", "talked": "話す", "chat": "話す", "chatted": "話す", "交谈": "話す", "聊天": "話す",
    "help": "手伝う", "helped": "手伝う", "帮忙": "手伝う",
    "compliment": "褒める", "complimented": "褒める", "praise": "褒める", "praised": "褒める", "称赞": "褒める",
    "apologize": "謝る", "apologized": "謝る", "道歉": "謝る",
}


def _rooms(state):
    actors = {key: state.get(key, {}) for key in ("pc", "rival")}
    actors.update({name: row for name, row in state.get("heroines", {}).items() if name in HERO_NAMES})
    return {name: row["room"] for name, row in actors.items() if row.get("room")}


def _company(rooms, actor, room):
    return {other for other, location in rooms.items() if location == room and other not in ("pc", actor)}


def _name(names, actor, locale):
    return names.get(actor) or t(HERO_NAMES.get(actor, "对手"), locale)


def _shared_room(rooms, actor, peer):
    room = rooms.get(actor)
    return room if room and rooms.get(peer) == room else None


def _presence(before, after, names, locale):
    english = locale == "en"
    if not after.get("pc"):
        return
    for actor, room in after.items():
        if actor == "pc" or room == after["pc"] or not (place := room_label(room, locale)):
            continue
        previous = before.get(actor)
        current_company = _company(after, actor, room)
        previous_company = _company(before, actor, previous) if previous != before.get("pc") else set()
        parts = []
        if previous != room and (origin := room_label(previous, locale)):
            parts.append(f"moved from {origin} to {place}" if english else f"从{origin}来到{place}")
        new_company = current_company and (previous != room or current_company != previous_company)
        if new_company:
            company = (", " if english else "、").join(_name(names, peer, locale) for peer in sorted(current_company))
            parts.append(f"spent time with {company}" if english else f"与{company}同处")
        elif previous == room and previous_company and not current_company:
            parts.append("was alone" if english else "此时独处")
        if parts:
            with_rival = bool(new_company and (actor == "rival" or "rival" in current_company))
            yield actor, room, place, (" and ".join(parts) + "." if english else "，".join(parts) + "。"), with_rival


def _new_notes(before, after):
    for overlap in range(min(len(before), len(after)), 0, -1):
        if before[-overlap:] == after[:overlap]:
            return after[overlap:]
    return after


def _rival_actions(before, after, rooms_before, rooms_after, names, catalog, locale):
    aliases = {}
    for actor in HERO_NAMES:
        if actor in after.get("heroines", {}):
            for name in {HERO_NAMES[actor], names.get(actor), *catalog.get(actor, {}).get("aliases", ())} - {None, ""}:
                aliases.setdefault(name, set()).add(actor)
    if not aliases:
        return
    alternatives = "|".join(re.escape(name) for name in sorted(aliases, key=len, reverse=True))
    actions = "|".join((*RIVAL_ACTIONS, *RIVAL_ACTION_NAMES))
    native = re.compile(rf"(?P<name>{alternatives})(?P<direction>に|から)\s*(?P<action>{actions})")
    localized = (
        re.compile(rf"(?P<action>{actions})\s+(?:(?:to|with|from)\s+)?(?P<name>{alternatives})", re.I),
        re.compile(rf"(?P<name>{alternatives})\s+(?P<action>{actions})(?:\s+(?:the )?rival)?", re.I),
        re.compile(rf"(?P<direction>与|和|向|对|被|受到|得到)\s*(?P<name>{alternatives})(?:的)?\s*(?P<action>{actions})"),
    )
    english = locale == "en"
    case_aliases = {name.casefold(): actors for name, actors in aliases.items()}
    for note in _new_notes(before.get("rival_log", []), after.get("rival_log", [])):
        if not (stamp := RIVAL_NOTE.fullmatch(note) or ZH_RIVAL_NOTE.fullmatch(note) or EN_RIVAL_NOTE.fullmatch(note)):
            continue
        body = re.split(r"[（(]", stamp["text"], maxsplit=1)[0].strip().rstrip(".。")
        match = native.fullmatch(body)
        incoming = bool(match and match["direction"] == "から")
        if not match:
            for index, pattern in enumerate(localized):
                if match := pattern.fullmatch(body):
                    incoming = (index == 1 or (index == 0 and " from " in body.lower())
                                or (index == 2 and match["direction"] in ("被", "受到", "得到")))
                    break
        if not match or len(ids := case_aliases.get(match["name"].casefold(), ())) != 1:
            continue
        actor = next(iter(ids))
        raw_time = stamp["time"].strip()
        time = t(NOTE_TIMES.get(raw_time, raw_time), locale)
        time = next((t(label, locale) for label in SLOTS.values()
                     if t(label, "en").casefold() == raw_time.casefold()), time)
        day = int(stamp["day"])
        current_room = _shared_room(rooms_after, actor, "rival")
        place = room_label(current_room, locale) if current_room == _shared_room(rooms_before, actor, "rival") else ""
        sender, receiver = (actor, "rival") if incoming else ("rival", actor)
        action = RIVAL_ACTION_NAMES.get(match["action"].lower(), match["action"])
        sent, received = (RIVAL_ACTIONS_EN if english else RIVAL_ACTIONS)[action]
        yield day, time, place, {sender: sent.format(other=_name(names, receiver, locale)),
                                 receiver: received.format(other=_name(names, sender, locale))}


def _friend_chats(before, after, rooms_after, names, locale):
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
            template = RIVAL_ACTIONS_EN["話す"][0] if locale == "en" else RIVAL_ACTIONS["話す"][0]
            yield room_label(room, locale), {who: template.format(other=_name(names, other, locale))
                                             for who, other in ((actor, peer), (peer, actor))}


def _knowledge_updates(before, after, names, locale):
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
            about = _name(names, item.get("about", ""), locale) if item.get("about") else ""
            who = names.get("pc") or t("玩家", locale) if item.get("actor") == "pc" else _name(names, item.get("actor", ""), locale) if item.get("actor") else ""
            place = room_label(item.get("place", ""), locale) or room_label(item.get("room", ""), locale)
            source = "亲眼看到" if item.get("source") == "seen" else "听说"
            kind = str(item.get("kind", ""))
            if locale == "en" and about:
                witnessed = item.get("source") == "seen"
                if kind == "entered" and who:
                    text = (f"saw {who} and {about} enter {place or 'a room'} together." if witnessed else
                            f"heard that {who} and {about} entered {place or 'a room'} together.")
                else:
                    subject = f"{who} and {about}" if who else about
                    text = f"noticed unusual activity involving {subject}." if witnessed else f"heard about unusual activity involving {subject}."
            elif kind == "entered" and who and about:
                text = f"{source}{who}与{about}一起进入了{place or '房间'}。"
            elif who and about:
                text = f"{source}关于{who}与{about}的异常动向（{kind}）。"
            elif about:
                text = f"{source}关于{about}的动向（{kind}）。"
            else:
                continue
            yield room_label(item.get("room", ""), locale) or place, {actor: text}


def _event(kind, important, day, time, place, per_actor, names, locale):
    english = locale == "en"
    separator = " " if english else ""
    summary = separator.join(_name(names, actor, locale) + separator + action for actor, action in per_actor.items())
    if english:
        per_actor = {actor: "You " + action for actor, action in per_actor.items()}
    return {"kind": kind, "important": important, "actors": tuple(per_actor), "day": int(day), "time": time,
            "place": place, "summary": summary,
            "per_actor": per_actor}


def background_events(record, names, catalog, locale="zh_CN"):
    locale = normalize_locale(locale)
    before, after = record["state_before"], record["state_after"]
    rooms_before, rooms_after = _rooms(before), _rooms(after)
    events = [_event("rival_action", True, day, time, place, per_actor, names, locale)
              for day, time, place, per_actor in _rival_actions(before, after, rooms_before, rooms_after, names, catalog, locale)]
    if after.get("day") is None:
        return events
    day, time = after["day"], t(SLOTS.get(after.get("slot"), ""), locale)
    presence = {}
    for actor, room, place, action, important in _presence(rooms_before, rooms_after, names, locale):
        presence.setdefault((important, room if important else actor, place), {})[actor] = action
    events.extend(_event("presence", important, day, time, place, per_actor, names, locale)
                  for (important, _, place), per_actor in presence.items())
    events.extend(_event("friend_chat", True, day, time, place, per_actor, names, locale)
                  for place, per_actor in _friend_chats(before, after, rooms_after, names, locale))
    events.extend(_event("knowledge", True, day, time, place, per_actor, names, locale)
                  for place, per_actor in _knowledge_updates(before, after, names, locale))
    return events


def background_activity(record, names, catalog, locale="zh_CN"):
    for event in background_events(record, names, catalog, locale):
        for actor, action in event["per_actor"].items():
            yield actor, event["day"], event["time"], event["place"], action

"""Debug adapter for existing captures and on-disk character labels."""
from functools import lru_cache
import json
from pathlib import Path

from .i18n import has_cjk, normalize_locale, t

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
HEROINE_NAMES_EN = {"reimu": "Reimu Hakurei", "marisa": "Marisa Kirisame",
                    "sanae": "Sanae Kochiya", "sakuya": "Sakuya Izayoi"}
ACTION_LABELS = {"talk": "交谈", "g_talk": "交谈", "mix": "混入药物", "move": "移动", "next": "推进时间"}


@lru_cache(maxsize=4)
def load_labels(data_dir=DATA_DIR, locale="zh_CN"):
    path = Path(data_dir) / "i18n" / f"{locale}.json"
    return json.loads(path.read_text(encoding="utf-8-sig"), strict=False) if path.is_file() else {}


@lru_cache(maxsize=8)
def _english_labels(data_dir):
    data_dir = Path(data_dir)
    labels = dict(load_labels(data_dir, "en"))
    for source, value in load_labels(data_dir).items():
        if isinstance(value, str) and source in labels:
            labels.setdefault(value, labels[source])
    for name in ("traits", "rival"):
        paths = [data_dir / "i18n" / lang / f"{name}.json" for lang in ("en", "zh_CN")]
        if not paths[0].is_file():
            continue
        english = json.loads(paths[0].read_text(encoding="utf-8-sig"), strict=False)
        labels.update({key: value for key, value in english.items() if not key.startswith("_")})
        if paths[1].is_file():
            chinese = json.loads(paths[1].read_text(encoding="utf-8-sig"), strict=False)
            for key, value in chinese.items():
                if isinstance(value, str) and key in english and not key.startswith("_"):
                    labels.setdefault(value, english[key])
    return labels


def game_label(value, locale="zh_CN", data_dir=DATA_DIR):
    if normalize_locale(locale) == "en":
        translated = _english_labels(data_dir).get(value, value)
        return t(translated, "en")
    return load_labels(data_dir).get(value, value)


def action_label(evidence, locale="zh_CN"):
    option = game_label(evidence.get("option", ""), locale)
    if option and not (normalize_locale(locale) == "en" and has_cjk(option)):
        return option
    return t(ACTION_LABELS.get(evidence.get("action"), ACTION_LABELS.get(evidence.get("kind"), "当前操作")), locale)


@lru_cache(maxsize=2)
def reaction_labels(locale="zh_CN"):
    path = DATA_DIR / "expressions.json"
    faces = json.loads(path.read_text(encoding="utf-8-sig"), strict=False)["faces"]
    return {face["id"]: game_label(face["label"], locale) for face in faces}


@lru_cache(maxsize=4)
def load_character_catalog(data_dir=DATA_DIR, locale="zh_CN"):
    data_dir = Path(data_dir)
    locale = normalize_locale(locale)
    labels = load_labels(data_dir, locale)
    other = load_labels(data_dir, "zh_CN" if locale == "en" else "en")
    catalog = {}
    for path in sorted((data_dir / "characters").glob("*.json")):
        definition = json.loads(path.read_text(encoding="utf-8-sig"), strict=False)
        names = [definition[key] for key in ("name", "short") if isinstance(definition.get(key), str)]
        actor = definition.get("id", path.stem)
        name = definition.get("name", "")
        fallback = HEROINE_NAMES_EN.get(actor, name) if locale == "en" else name
        display = labels.get(name, fallback)
        aliases = tuple(dict.fromkeys((*names, display, *(labels.get(name, name) for name in names),
                                       *(other.get(name, name) for name in names))))
        catalog[actor] = {"aliases": aliases, "profile": {"name": display}}
    return catalog


@lru_cache(maxsize=1)
def _room_names():
    path = DATA_DIR / "rooms.json"
    rooms = json.loads(path.read_text(encoding="utf-8-sig"), strict=False).get("rooms", [])
    if isinstance(rooms, dict):
        rooms = [{"id": key, **value} for key, value in rooms.items() if isinstance(value, dict)]
    return {room["id"]: room.get("name", "") for room in rooms if "id" in room}


def room_label(room, locale="zh_CN"):
    name = game_label(_room_names().get(room, ""), locale)
    return "" if normalize_locale(locale) == "en" and has_cjk(name) else name

"""Debug adapter for existing captures and on-disk character labels."""
from functools import lru_cache
import json
from pathlib import Path

DATA_DIR = Path(__file__).resolve().parents[2] / "data"
ACTION_LABELS = {"talk": "交谈", "g_talk": "交谈", "mix": "混入药物", "move": "移动", "next": "推进时间"}


@lru_cache(maxsize=4)
def load_labels(data_dir=DATA_DIR, locale="zh_CN"):
    path = Path(data_dir) / "i18n" / f"{locale}.json"
    return json.loads(path.read_text(encoding="utf-8-sig"), strict=False) if path.is_file() else {}


def action_label(evidence):
    option = evidence.get("option", "")
    return load_labels().get(option, option) or ACTION_LABELS.get(
        evidence.get("action"), ACTION_LABELS.get(evidence.get("kind"), "当前操作"))


@lru_cache(maxsize=1)
def reaction_labels():
    path = DATA_DIR / "expressions.json"
    faces = json.loads(path.read_text(encoding="utf-8-sig"), strict=False)["faces"]
    translations = load_labels()
    return {face["id"]: translations.get(face["label"], face["label"]) for face in faces}


@lru_cache(maxsize=4)
def load_character_catalog(data_dir=DATA_DIR, locale="zh_CN"):
    data_dir = Path(data_dir)
    labels = load_labels(data_dir, locale)
    catalog = {}
    for path in sorted((data_dir / "characters").glob("*.json")):
        definition = json.loads(path.read_text(encoding="utf-8-sig"), strict=False)
        names = [definition[key] for key in ("name", "short") if isinstance(definition.get(key), str)]
        aliases = tuple(dict.fromkeys((*names, *(labels.get(name, name) for name in names))))
        name = definition.get("name", "")
        profile = {"name": labels.get(name, name)}
        catalog[definition.get("id", path.stem)] = {"aliases": aliases, "profile": profile}
    return catalog

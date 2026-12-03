"""Community-friendly Godot 4 .pck (GDPC v2) mod packager.

Packs ONLY the Mod's own GDScript hooks (and optional override.cfg) into a
standard Godot 4 .pck file — no original game assets, no .exe required.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
import struct

from .setup_runtime import HOOK_SCRIPTS, OVERRIDE_CONFIG


PCK_MAGIC = b"GDPC"
PCK_FORMAT_VERSION = 2
GODOT_MAJOR = 4
GODOT_MINOR = 7
GODOT_PATCH = 2
ALIGN_BYTES = 16


def _pad(length: int, align: int) -> int:
    remainder = length % align
    return 0 if remainder == 0 else align - remainder


def write_pck(entries: list[tuple[str, bytes]], destination: Path) -> dict:
    """Write a Godot 4 GDPC v2 .pck file from (res_path, raw_bytes) pairs."""
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)

    normalized = []
    for res_path, data in entries:
        clean = res_path.lstrip("/")
        if not clean.startswith("res://"):
            clean = "res://" + clean
        raw_path = clean.encode("utf-8")
        padded_path = raw_path + b"\x00" * _pad(len(raw_path), 4)
        md5 = hashlib.md5(data).digest()
        normalized.append((clean, padded_path, data, md5))

    # Header: magic(4) + version(4) + major(4) + minor(4) + patch(4) + flags(4)
    #         + file_base(8) + reserved(64) + file_count(4) = 100 bytes
    header_size = 4 + 4 * 5 + 8 + 64 + 4
    dir_size = sum(4 + len(p) + 8 + 8 + 16 + 4 for _, p, _, _ in normalized)
    raw_base = header_size + dir_size
    file_base = raw_base + _pad(raw_base, ALIGN_BYTES)

    offsets = []
    cursor = 0
    for _, _, data, _ in normalized:
        offsets.append(cursor)
        cursor += len(data) + _pad(len(data), ALIGN_BYTES)

    with destination.open("wb") as stream:
        stream.write(PCK_MAGIC)
        stream.write(struct.pack("<5I", PCK_FORMAT_VERSION, GODOT_MAJOR, GODOT_MINOR, GODOT_PATCH, 0))
        stream.write(struct.pack("<Q", file_base))
        stream.write(b"\x00" * 64)
        stream.write(struct.pack("<I", len(normalized)))

        for (_, padded_path, data, md5), rel_offset in zip(normalized, offsets):
            stream.write(struct.pack("<I", len(padded_path)))
            stream.write(padded_path)
            stream.write(struct.pack("<QQ", rel_offset, len(data)))
            stream.write(md5)
            stream.write(struct.pack("<I", 0))

        pad_to_base = file_base - stream.tell()
        if pad_to_base > 0:
            stream.write(b"\x00" * pad_to_base)

        for _, _, data, _ in normalized:
            stream.write(data)
            tail = _pad(len(data), ALIGN_BYTES)
            if tail:
                stream.write(b"\x00" * tail)

    with destination.open("rb") as stream:
        sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    return {
        "path": str(destination),
        "format": "GDPC_v2",
        "files": [name for name, _, _, _ in normalized],
        "file_count": len(normalized),
        "bytes": destination.stat().st_size,
        "sha256": sha256,
    }


def build_mod_pck(destination: Path, *, include_override: bool = True) -> dict:
    """Build a standalone community .pck containing only Mod hook scripts."""
    support_dir = Path(__file__).resolve().parent / "runtime_support"
    entries: list[tuple[str, bytes]] = []
    for name in HOOK_SCRIPTS:
        script_path = support_dir / name
        entries.append((f"llm_debug/{name}", script_path.read_bytes()))
    proneback = support_dir / "proneback_view.gd"
    if proneback.is_file():
        entries.append(("scripts/proto/proneback_view.gd", proneback.read_bytes()))
    if include_override:
        entries.append(("override.cfg", OVERRIDE_CONFIG.encode("utf-8")))
    return write_pck(entries, destination)

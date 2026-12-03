"""Tests for community Godot 4 .pck mod packager."""
import hashlib
from pathlib import Path
import struct
import tempfile
import unittest

from tools.llm_debug.pck_builder import PCK_FORMAT_VERSION, PCK_MAGIC, build_mod_pck


class PckBuilderTests(unittest.TestCase):
    def test_build_mod_pck_writes_valid_godot4_gdpc_v2_header_and_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "ntr_gensokyo_llm_mod.pck"
            report = build_mod_pck(out)
            self.assertEqual(report["format"], "GDPC_v2")
            self.assertGreaterEqual(report["file_count"], 5)
            self.assertTrue(out.is_file())

            raw = out.read_bytes()
            self.assertEqual(raw[:4], PCK_MAGIC)
            ver, major, minor, patch, flags = struct.unpack_from("<5I", raw, 4)
            self.assertEqual((ver, major, minor, patch, flags), (PCK_FORMAT_VERSION, 4, 7, 2, 0))
            (file_base,) = struct.unpack_from("<Q", raw, 24)
            self.assertEqual(file_base % 16, 0)
            (count,) = struct.unpack_from("<I", raw, 96)
            self.assertEqual(count, report["file_count"])

            cursor = 100
            names = []
            for _ in range(count):
                (plen,) = struct.unpack_from("<I", raw, cursor)
                cursor += 4
                path_str = raw[cursor:cursor + plen].rstrip(b"\x00").decode("utf-8")
                cursor += plen
                rel_ofs, size = struct.unpack_from("<QQ", raw, cursor)
                cursor += 16
                md5 = raw[cursor:cursor + 16]
                cursor += 16
                (f_flags,) = struct.unpack_from("<I", raw, cursor)
                cursor += 4
                self.assertEqual(f_flags, 0)
                payload = raw[file_base + rel_ofs:file_base + rel_ofs + size]
                self.assertEqual(hashlib.md5(payload).digest(), md5)
                names.append(path_str)

            self.assertIn("res://llm_debug/event_observer.gd", names)
            self.assertIn("res://llm_debug/log_view_hook.gd", names)
            self.assertIn("res://override.cfg", names)


if __name__ == "__main__":
    unittest.main()

"""Check that setup copies resources without editing or including developer data."""
from pathlib import Path
import tempfile
import unittest
import zipfile

from .setup_runtime import build_pack


class RuntimeSetupTests(unittest.TestCase):
    def test_pack_preserves_source_bytes_and_excludes_debug_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "source"
            root.mkdir()
            originals = {"project.binary": b"configuration", "scripts/game_state.gdc": b"original-token-stream",
                         "data/example.json": b'{"value":3}'}
            for name, data in originals.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
            excluded = root / "tools" / "llm_debug" / ".local" / "private.sqlite3"
            excluded.parent.mkdir(parents=True)
            excluded.write_bytes(b"debug history")
            report = build_pack(root, Path(directory) / "game.zip")
            with zipfile.ZipFile(report["path"]) as pack:
                for name, data in originals.items():
                    self.assertEqual(pack.read(name), data)
                    self.assertEqual((root / name).read_bytes(), data)
                self.assertNotIn(excluded.relative_to(root).as_posix(), pack.namelist())
                self.assertIn("scripts/proto/proneback_view.gd", pack.namelist())
            self.assertEqual(report["original_files"], 3)
            self.assertEqual(report["compatibility_files"], 1)


if __name__ == "__main__":
    unittest.main()

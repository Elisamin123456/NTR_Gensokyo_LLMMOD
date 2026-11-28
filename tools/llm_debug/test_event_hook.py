"""Event inspection and pack contracts, independent of LLM and desktop automation."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
import zipfile

from .event_hook import EventHookReader, describe_event, numeric_changes, split_event
from .setup_runtime import build_pack


class EventHookTests(unittest.TestCase):
    def test_numeric_changes_include_nested_values_and_exclude_booleans(self):
        before = {"ap": 5, "hero": {"affection": 10}, "array": [1, 2], "flag": False, "rng_state": "1"}
        after = {"ap": 4, "hero": {"affection": 12}, "array": [1, 5], "flag": True, "rng_state": "2"}
        changes = {tuple(x["path"]): x["delta"] for x in numeric_changes(before, after)}
        self.assertEqual(changes, {("ap",): -1, ("hero", "affection"): 2, ("array", 1): 3})

    def test_description_does_not_mutate_record_or_coerce_rng_strings(self):
        record = {"state_before": {"ap": 1, "rng_seed": "9876543210123456789", "rng_state": "123"},
                  "state_after": {"ap": 0, "rng_seed": "9876543210123456789", "rng_state": "124"}}
        saved = copy.deepcopy(record)
        result = describe_event(record)
        self.assertEqual(record, saved)
        self.assertEqual(result["rng_before"]["rng_seed"], "9876543210123456789")
        self.assertEqual(result["numeric_changes"][0]["delta"], -1)

    def test_reader_returns_recent_events_without_rewriting_original_records(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            records = [{"event_id": str(i), "state_before": {"ap": i + 1}, "state_after": {"ap": i}} for i in range(3)]
            content = "\n".join(json.dumps(r) for r in records) + "\n"
            (root / "events.jsonl").write_text(content, encoding="utf-8")
            (root / "latest_event.json").write_text(json.dumps(records[-1]), encoding="utf-8")
            reader = EventHookReader(root)
            self.assertEqual([r["event_id"] for r in reader.events(2)], ["1", "2"])
            self.assertEqual(reader.latest()["event_id"], "2")
            self.assertEqual((root / "events.jsonl").read_text(encoding="utf-8"), content)

    def test_snapshot_request_is_explicit_and_does_not_contain_game_actions(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            reader = EventHookReader(root)
            request_id = reader.request_snapshot()
            self.assertEqual(json.loads((root / "snapshot_request.json").read_text()), {"request_id": request_id})
            self.assertFalse((root / "cmd.json").exists())
            self.assertIsNone(reader.snapshot_response())

    def test_observer_pack_keeps_all_original_bytes_and_adds_only_observer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "source"
            root.mkdir()
            original = b"unchanged-project-config"
            (root / "project.binary").write_bytes(original)
            report = build_pack(root, Path(directory) / "test.zip", event_hook=True)
            with zipfile.ZipFile(report["path"]) as pack:
                self.assertEqual(pack.read("project.binary"), original)
                self.assertIn("llm_debug/event_observer.gd", pack.namelist())
                self.assertIn("llm_debug/log_view_hook.gd", pack.namelist())
                self.assertIn("llm_debug/save_hook.gd", pack.namelist())
                self.assertNotIn("override.cfg", pack.namelist())
            self.assertEqual(report["instrumentation_files"], 4)
            self.assertEqual((root / "project.binary").read_bytes(), original)

    def test_missing_numbers_do_not_invent_a_zero_baseline(self):
        self.assertEqual(numeric_changes({}, {"new_stat": 12}), [])
        self.assertEqual(numeric_changes({"old_stat": 12}, {}), [])

    def test_live_reader_waits_for_incomplete_line_without_losing_it(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "events.jsonl"
            path.write_bytes(b'{"event_id":"1"}\n{"event_id"')
            reader = EventHookReader(path.parent)
            first, offset = reader.read_records()
            self.assertEqual(first, [{"event_id": "1"}])
            self.assertEqual(reader.read_records(offset), ([], offset))
            with path.open("ab") as stream:
                stream.write(b':"2"}\n')
            self.assertEqual(reader.read_records(offset)[0], [{"event_id": "2"}])

    def test_event_and_numeric_stats_are_separate(self):
        record = {"event_id": "1", "event": {"kind": "command", "id": "talk", "entity_id": "npc"},
                  "action_parameters": {}, "log_segments": [{"source_log_id": "1:0", "text": "原句"}],
                  "state_before": {"ap": 5, "slot": "early", "note": "internal"},
                  "state_after": {"ap": 4, "slot": "early", "note": "internal"}}
        parts = split_event(record)
        self.assertNotIn("state_after", parts["event"])
        self.assertEqual(parts["stats"]["after"], {"ap": 4})


if __name__ == "__main__":
    unittest.main()

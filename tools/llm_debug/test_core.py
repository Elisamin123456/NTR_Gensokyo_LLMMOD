"""Behavioral checks for the write boundary, scope isolation and LLM protocol."""
import copy
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
import urllib.error

from .core import (ContextLLMOrchestrator, InputProcessor, MemorySaveManager, OutputInterpreter,
                   ProtocolError, Schedule, Scope, clean_snapshot, json_text,
                   mock_response, parse_json, request_api)
from .examples.manipulator import register


def load_fixture(name):
    path = Path(__file__).parent / "fixtures" / name
    return parse_json(path.read_text(encoding="utf-8-sig"))


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.memory = MemorySaveManager(Path(self.directory.name) / "memory.sqlite3")
        self.pipeline = ContextLLMOrchestrator(self.memory)
        self.snapshot = load_fixture("snapshot.json")
        self.profile = load_fixture("profile.json")

    def prepare(self, **kwargs):
        return self.pipeline.prepare("  测试输入  ", self.snapshot, self.profile, **kwargs)

    def finish(self, turn=None):
        turn = turn or self.prepare()
        self.memory.start(turn)
        return self.pipeline.finish(turn, mock_response(turn), active_generation=turn.generation)

    def test_preview_does_not_save_or_network(self):
        with patch("urllib.request.urlopen") as network:
            turn = self.prepare()
            self.assertEqual(self.memory.view(turn.scope)["turns"], [])
            network.assert_not_called()

    def test_entire_offline_pipeline_preserves_source_snapshot_and_profile(self):
        before = copy.deepcopy((self.snapshot, self.profile))
        with patch("urllib.request.urlopen") as network:
            result = self.finish()
            network.assert_not_called()
        self.assertEqual((self.snapshot, self.profile), before)
        self.assertIn("log_output", result)
        self.assertEqual(result["mod_state_changes"][0]["key"], "mod.last_input_chars")

    def test_cleaning_drops_non_whitelisted_data_and_returns_detached_values(self):
        self.snapshot["api_key"] = "not-for-model"
        self.snapshot["entity"]["hidden"] = "private"
        self.snapshot["entity"]["stats"]["secret_score"] = 123
        turn = self.prepare()
        self.assertNotIn("not-for-model", json_text(turn.payload))
        self.assertEqual(turn.diagnostics["dropped_fields"], ["api_key", "entity.hidden", "entity.stats.secret_score"])
        turn.snapshot["entity"]["stats"]["mood"] = 99
        self.assertEqual(self.snapshot["entity"]["stats"]["mood"], 50)

    def test_input_pipeline_preserves_raw_and_records_order(self):
        self.profile["steps"] = [{"op": "strip"}, {"op": "replace", "old": "测试", "new": "本轮"},
            {"op": "prefix", "text": "前："}, {"op": "suffix", "text": "。"},
            {"op": "template", "template": "{entity_id}: {input}"}]
        turn = self.prepare()
        self.assertEqual(turn.envelope["raw_input"], "  测试输入  ")
        self.assertEqual(turn.envelope["processed_input"], "reimu: 前：本轮输入。")
        self.assertEqual(len(turn.envelope["manipulations"]), 5)

    def test_custom_transform_receives_detached_context(self):
        def custom(context):
            context["snapshot"]["entity"]["stats"]["mood"] = 999
            context["memory"]["mod_state"]["mod.bad"] = "not-persisted"
            return {"processed_input": context["processed_input"] + "!", "metadata": {"custom": True}}
        self.pipeline.processor.register("custom", custom)
        self.profile["steps"] = [{"op": "custom", "name": "custom"}]
        turn = self.prepare()
        self.assertTrue(turn.envelope["processed_input"].endswith("!"))
        self.assertEqual(turn.snapshot["entity"]["stats"]["mood"], 50)
        self.assertEqual(self.memory.view(turn.scope)["mod_state"], {})

    def test_history_notes_and_mod_state_are_isolated_across_all_scope_dimensions(self):
        turn = self.prepare()
        self.finish(turn)
        self.assertEqual(len(self.memory.view(turn.scope)["notebook_entries"]), 1)
        for key in ["save_id", "branch_id", "entity_id"]:
            other = Scope(**{**vars(turn.scope), key: "other"})
            view = self.memory.view(other)
            self.assertEqual(view["turns"], [])
            self.assertEqual(view["notebook_entries"], [])
            self.assertEqual(view["mod_state"], {})

    def test_completed_history_is_added_once_before_current_input(self):
        self.finish()
        next_turn = self.prepare()
        self.assertEqual(next_turn.diagnostics["history_turns"], 1)
        self.assertEqual(len(next_turn.payload["messages"]), 5)
        self.assertEqual(parse_json(next_turn.payload["messages"][-1]["content"])["kind"], "current_input")

    def test_history_and_notebook_budgets_can_disable_both(self):
        self.finish()
        turn = self.prepare(schedule=Schedule(history_chars=0, notebook_chars=0))
        self.assertEqual(turn.diagnostics["history_turns"], 0)
        self.assertEqual(turn.diagnostics["notebook_entries"], 0)

    def test_total_budget_failure_does_not_save(self):
        with self.assertRaises(ProtocolError):
            self.prepare(schedule=Schedule(request_chars=10))
        self.assertEqual(self.memory.view(Scope("debug-save-A", "main", "reimu"))["turns"], [])

    def test_failed_inputs_are_preserved_but_not_used_as_history(self):
        turn = self.prepare()
        self.memory.start(turn)
        self.memory.fail(turn.request_id)
        self.assertEqual(self.memory.view(turn.scope)["turns"][0]["envelope"]["raw_input"], "  测试输入  ")
        self.assertEqual(self.prepare().diagnostics["history_turns"], 0)

    def test_game_state_write_field_rejects_entire_response(self):
        turn = self.prepare()
        self.memory.start(turn)
        response = parse_json(mock_response(turn))
        response["game_state_changes"] = [{"key": "affection", "value": 100}]
        with self.assertRaises(ProtocolError):
            self.pipeline.finish(turn, json_text(response), active_generation=0)
        view = self.memory.view(turn.scope)
        self.assertEqual(view["mod_state"], {})
        self.assertEqual(view["notebook_entries"], [])
        self.assertEqual(view["turns"][0]["status"], "failed")

    def test_invalid_late_component_cannot_partially_apply_earlier_changes(self):
        turn = self.prepare()
        self.memory.start(turn)
        response = parse_json(mock_response(turn))
        response["notebook_entries"][0]["body"] = 42
        with self.assertRaises(ProtocolError):
            self.pipeline.finish(turn, json_text(response), active_generation=0)
        self.assertEqual(self.memory.view(turn.scope)["mod_state"], {})

    def test_sqlite_failure_rolls_back_both_notes_and_mod_parameters(self):
        turn = self.prepare()
        self.memory.start(turn)
        with self.memory.connection() as db:
            db.execute("CREATE TRIGGER deny_notes BEFORE INSERT ON notes BEGIN SELECT RAISE(ABORT, 'test failure'); END")
        with self.assertRaises(sqlite3.IntegrityError):
            self.pipeline.finish(turn, mock_response(turn), active_generation=0)
        view = self.memory.view(turn.scope)
        self.assertEqual(view["mod_state"], {})
        self.assertEqual(view["notebook_entries"], [])
        self.assertEqual(view["turns"][0]["status"], "failed")

    def test_duplicate_response_does_not_duplicate_notes(self):
        turn = self.prepare()
        self.finish(turn)
        with self.assertRaises(ProtocolError):
            self.pipeline.finish(turn, mock_response(turn), active_generation=0)
        view = self.memory.view(turn.scope)
        self.assertEqual(len(view["notebook_entries"]), 1)
        self.assertEqual(view["turns"][0]["status"], "completed")

    def test_stale_generation_cannot_write_or_display(self):
        turn = self.prepare(generation=4)
        self.memory.start(turn)
        with self.assertRaises(ProtocolError):
            self.pipeline.finish(turn, mock_response(turn), active_generation=5)
        view = self.memory.view(turn.scope)
        self.assertEqual(view["turns"][0]["status"], "stale")
        self.assertEqual(view["mod_state"], {})
        self.assertEqual(view["notebook_entries"], [])

    def test_response_wrong_request_or_entity_is_rejected(self):
        turn = self.prepare()
        for field in ["request", "entity"]:
            response = parse_json(mock_response(turn))
            if field == "request":
                response["request_id"] = "other"
            else:
                response["reply"]["entity_id"] = "other"
            with self.assertRaises(ProtocolError):
                OutputInterpreter().interpret(json_text(response), turn.request_id, turn.scope.entity_id)

    def test_unknown_game_parameter_namespace_is_rejected(self):
        turn = self.prepare()
        response = parse_json(mock_response(turn))
        response["mod_state_changes"][0]["key"] = "game.affection"
        with self.assertRaises(ProtocolError):
            OutputInterpreter().interpret(json_text(response), turn.request_id, turn.scope.entity_id)

    def test_ambiguous_json_and_boolean_schema_version_are_rejected(self):
        for raw in ['{"a":1,"a":2}', '{"a":NaN}', '{"a":Infinity}']:
            with self.assertRaises(ProtocolError):
                parse_json(raw)
        turn = self.prepare()
        response = parse_json(mock_response(turn))
        response["schema_version"] = True
        with self.assertRaises(ProtocolError):
            OutputInterpreter().interpret(json_text(response), turn.request_id, turn.scope.entity_id)

    def test_json_fence_is_accepted_but_text_markup_is_not_executed(self):
        turn = self.prepare()
        raw = mock_response(turn)
        parsed = OutputInterpreter().interpret("```json\n" + raw + "\n```", turn.request_id, turn.scope.entity_id)
        self.assertEqual(parsed["request_id"], turn.request_id)

    def test_api_transport_builds_json_without_saving_secret(self):
        turn = self.prepare()
        raw = mock_response(turn)
        body = io.BytesIO(json_text({"choices": [{"message": {"content": raw}}]}).encode())
        with patch("urllib.request.urlopen", return_value=body) as network:
            self.assertEqual(request_api(turn, {"endpoint": "http://localhost/v1/chat/completions", "model": "test", "json_mode": True}, "test-secret"), raw)
            req = network.call_args.args[0]
            self.assertEqual(req.get_header("Authorization"), "Bearer test-secret")
            self.assertEqual(parse_json(req.data.decode())["response_format"], {"type": "json_object"})
        self.assertNotIn("test-secret", json_text(turn.as_dict()))

    def test_api_error_does_not_expose_provider_body_or_key(self):
        turn = self.prepare()
        error = urllib.error.HTTPError("https://example.invalid", 401, "test-secret", {}, io.BytesIO(b"test-secret"))
        with patch("urllib.request.urlopen", side_effect=error):
            with self.assertRaises(ProtocolError) as result:
                request_api(turn, {"endpoint": "https://example.invalid/v1/chat/completions", "model": "test"}, "test-secret")
            self.assertNotIn("test-secret", str(result.exception))

    def test_invalid_snapshot_numbers_are_not_silently_coerced(self):
        for value in [True, "50", float("inf")]:
            self.snapshot["entity"]["stats"]["mood"] = value
            with self.assertRaises(ProtocolError):
                clean_snapshot(self.snapshot)

    def test_local_developer_hook_registers_explicitly(self):
        processor = InputProcessor()
        register(processor)
        self.pipeline = ContextLLMOrchestrator(self.memory, processor)
        self.profile["steps"] = [{"op": "custom", "name": "annotate"}]
        self.assertEqual(self.prepare().envelope["metadata"]["context_entity"], "reimu")


if __name__ == "__main__":
    unittest.main()

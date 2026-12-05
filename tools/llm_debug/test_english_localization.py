"""End-to-end English coverage using the same adapters as the game and Debugger."""
from copy import deepcopy
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import tkinter as tk
import unittest
from unittest.mock import patch

from .api_client import APIClient, APIError, APISettings, write_json
from .app import Debugger
from .background_activity import background_events
from .event_hook import EventHookReader, split_event
from .i18n import has_cjk, normalize_locale, t
from .json_protocol import ProtocolError
from .live_prompt import SavePromptScheduler
from .model_prompt import room_label as model_room_label
from .persona_store import DEFAULT_CONFIG_EN, infer_preset
from .prompt_debug import action_label, load_character_catalog, reaction_labels, room_label
from .prompt_interpreter import interpret_hook, interpret_response, log_slots
from .prompt_scheduler import MODULE_ORDER
from .setup_runtime import LOCAL, OVERRIDE_CONFIG, PROJECT_ROOT, build_pack, prompt_data_files


SLUT_TRAITS = {"chastity": "loose", "initiative": "aggressive", "libido": "insatiable"}
SOURCE = Path(__file__).parent


def english_talk(target="reimu", day=2):
    names = {"reimu": "Reimu", "marisa": "Marisa"}
    state = {
        "day": day, "slot": "morning", "ap": 5,
        "pc": {"name": "Yuuto", "room": "living"},
        "heroines": {
            "reimu": {"room": "living", "traits": SLUT_TRAITS,
                      "pc": {"relation": "friend", "affection": 42, "mood": 58}},
            "marisa": {"room": "living", "pc": {"relation": "stranger"}},
            "sakuya": {"room": "living", "self": {"asleep": True}},
            "sanae": {"room": "kitchen"},
        },
        "rival": {"room": "engawa", "name": "Takumi"},
    }
    before = deepcopy(state)
    before["heroines"]["reimu"]["pc"]["affection"] = 40
    record = {
        "language": "en-US", "sequence": 1, "event_id": "en:1", "session_id": "english",
        "event": {"kind": "command", "id": "talk", "entity_id": target},
        "action_parameters": {"target": target, "command": {"label": "話す"}},
        "state_before": before, "state_after": state,
        "log_segments": [{"source_log_id": "en:1:0", "text": f'{names[target]}: "Come and sit down."'}],
        "character_context": {"reimu": {"当前性格预设": "专一", "性格类型": "一途专情", "当前位置": "客厅",
                                        "当前特殊状态": "催眠中（言听计从，无法违抗）；当前衣着：只穿内衣"}},
    }
    return record


def widget_texts(widget):
    result = []
    for child in widget.winfo_children():
        if "text" in child.keys() and child.cget("text"):
            result.append(str(child.cget("text")))
        result.extend(widget_texts(child))
    return result


class EnglishLocalizationTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)

    def test_locale_and_official_english_resource_labels(self):
        for alias in ("en", "en_US", "en-US"):
            self.assertEqual(normalize_locale(alias), "en")
        self.assertEqual(normalize_locale("ko"), "zh_CN")
        self.assertEqual(t("默认", "en"), "Default")
        for traits, expected in ((SLUT_TRAITS, "Slut"),
                                 ({"chastity": "moody", "fickleness": "easy", "loneliness": "needy"}, "Easily swayed"),
                                 ({"chastity": "cautious", "fickleness": "devoted", "jealousy": "jealous"}, "Devoted"),
                                 ({}, "")):
            self.assertEqual(infer_preset(traits, "en"), expected)
        self.assertEqual(set(DEFAULT_CONFIG_EN["characters"]["rival"]["personality_presets"]),
                         {"Passive", "Sickly", "Gentle", "Pushy"})
        self.assertEqual(action_label({"option": "話す"}, "en"), "Talk")
        self.assertEqual(room_label("living", "en"), "Living room")
        self.assertEqual(model_room_label("living"), room_label("living"))
        self.assertTrue(all(not has_cjk(label) for label in reaction_labels("en").values()))
        self.assertIn(PROJECT_ROOT / "data/i18n/en.json", prompt_data_files(PROJECT_ROOT))

    def test_ten_english_blocks_slut_preset_and_locale_specific_custom_values(self):
        scheduler = SavePromptScheduler(self.root, "english")
        scheduler.save_custom({"actor": "reimu", "bio": "我的中文配置", "prefix": "中文前置词"})
        record = english_talk()
        client = APIClient(APISettings("http://unused", model="test"))
        with patch.object(client, "_request", return_value={"choices": [{"message": {"content":
                          '{"log_output":[{"dialogue":"Sure.","action":"She waves."}]}'}}]}) as request:
            turn = scheduler.capture(record, enabled=True, raw_input="Can we talk?", api_client=client)
        self.assertEqual(scheduler.locale, "en")
        payload = json.loads(turn.payload)
        self.assertEqual(tuple(payload), MODULE_ORDER)
        self.assertFalse(has_cjk(turn.payload), turn.payload)
        self.assertIn("Active Preset: Slut", payload["character"])
        self.assertIn("without jealousy or possessiveness", payload["character"])
        self.assertIn("Special Status: Hypnotized", payload["character"])
        self.assertNotIn("Aloof shrine maiden with a loyal streak", payload["character"])
        self.assertIn('Reimu Hakurei "Come and sit down."', payload["event"])
        self.assertIn("Friend", payload["state"])
        self.assertIn("Morning", payload["state"])
        self.assertIn("affection by 2 points", payload["output_format"])
        self.assertIn('Reimu "Your dialogue to Yuuto" Your action', payload["output_format"])
        self.assertEqual(turn.result["log_output"]["segments"][0]["text"], 'Reimu "Sure." She waves.')
        self.assertFalse(has_cjk(json.dumps(request.call_args.args[1], ensure_ascii=False)))
        custom = scheduler.custom_values("reimu")
        self.assertEqual(custom["active_preset"], "Slut")
        self.assertEqual(custom["prefix"], "")
        self.assertTrue(custom["archetype"].startswith("Slut"))
        scheduler.save_custom({"actor": "reimu", "bio": "My English profile", "prefix": "English wrapper"})
        scheduler.set_locale("zh_CN")
        self.assertEqual(scheduler.custom_values("reimu")["bio"], "我的中文配置")
        self.assertEqual(scheduler.custom_values("reimu")["prefix"], "中文前置词")
        self.assertEqual(scheduler.active_preset("reimu"), "碧池")
        scheduler.set_locale("en")
        self.assertEqual(scheduler.custom_values("reimu")["bio"], "My English profile")
        self.assertEqual(scheduler.custom_values("reimu")["prefix"], "English wrapper")

    def test_english_dialogue_and_narration_quotes_are_distinct(self):
        record = english_talk()
        texts = ['Reimu "Hello." She waves.', 'Reimu: "Take a seat."', 'Reimu「How are you?」',
                 'The notebook says Reimu "excellent", in red ink.', 'Reimu reads the word "hello".']
        record["log_segments"] = [{"source_log_id": str(index), "text": line}
                                  for index, line in enumerate(texts)]
        event = interpret_hook(split_event(record), load_character_catalog(locale="en"), replace_log=True, locale="en")
        self.assertEqual([slot.source_log_id for slot in log_slots(event)], ["0", "1", "2"])
        self.assertTrue(all(row["kind"] != "dialogue" for msg in event.messages[3:] for row in msg.evidence))
        with self.assertRaisesRegex(ProtocolError, "Invalid JSON"):
            interpret_response(event, "broken", "en")

    def test_english_three_tier_memory_edits_and_awake_witnesses(self):
        scheduler = SavePromptScheduler(self.root, "english", locale="en")
        scheduler.capture(english_talk())
        self.assertFalse(scheduler.character_memory.get("sakuya")["entries"])
        self.assertFalse(scheduler.character_memory.get("sanae")["entries"])
        scheduler.save_memory_tiers("marisa", "Reimu trusts me.", "Day 1:\nWe unpacked the boxes.", None)
        follow = english_talk("marisa")
        follow.update(event_id="en:2", sequence=2)
        follow["log_segments"][0]["source_log_id"] = "en:2:0"
        payload = json.loads(scheduler.capture(follow).payload)
        memory = payload["memory"]
        self.assertIn("[Long-Term Memory]\nReimu trusts me.", memory)
        self.assertIn("[Daily Summaries]\n\nDay 1:\nWe unpacked the boxes.", memory)
        self.assertIn("Day 2:", memory)
        self.assertIn("In the morning at Living room, you witnessed Yuuto interact with Reimu", memory)
        self.assertIn('Reimu Hakurei said, "Come and sit down."', memory)
        self.assertFalse(has_cjk(memory), memory)
        self.assertEqual(scheduler.memory_tiers("marisa")["summaries"], "Day 1:\nWe unpacked the boxes.")
        with self.assertRaisesRegex(ValueError, "outside the current save"):
            scheduler.save_memory_tiers("marisa", None, "Day 2:\nUnfinished", None)

    def test_english_background_evidence_parses_native_japanese_and_english_notes(self):
        record = english_talk()
        record["state_after"]["rival"].update(room="living")
        record["state_after"]["rival_log"] = ["Day 2 Morning: Talked with Reimu", "2日目午前：魔理沙に褒める"]
        record["state_after"]["heroines"]["reimu"]["knowledge"] = [
            {"source": "seen", "kind": "entered", "actor": "rival", "about": "marisa", "place": "living"}]
        for actor, peer in (("reimu", "marisa"), ("marisa", "reimu")):
            record["state_after"]["heroines"][actor]["chat_with_slot"] = [peer]
        names = {"reimu": "Reimu", "marisa": "Marisa", "rival": "Takumi"}
        events = background_events(record, names, load_character_catalog(locale="en"), "en")
        self.assertEqual([event["kind"] for event in events].count("rival_action"), 2)
        self.assertIn("Takumi talked with Reimu.", events[0]["summary"])
        self.assertIn("Marisa received a compliment from Takumi.", events[1]["summary"])
        self.assertTrue(any("You saw Takumi and Marisa enter Living room together." in event["per_actor"].values()
                            for event in events))
        self.assertTrue(any(event["kind"] == "friend_chat" for event in events))
        self.assertFalse(has_cjk(json.dumps(events, ensure_ascii=False)))

    def test_secondary_model_prompts_and_output_aliases_are_english(self):
        scheduler = SavePromptScheduler(self.root, "english", locale="en")
        scheduler.capture(english_talk(day=1))
        scheduler.closed_through = 1
        client = APIClient(APISettings("http://primary", model="test"), locale="en")
        content = [
            '{"reimu":"I spoke with Yuuto.","marisa":"I heard Reimu and Yuuto."}',
            "Long-Term Memory: Reimu remembers the conversation.",
            "[Long-Term Memory]\nMarisa remembers hearing the conversation.",
            '{"rival":"I talked with Reimu.","reimu":"I talked with Takumi."}',
            "Biography: He watches before speaking.\nSpeech Style: Soft-spoken.\nRelationship Guide: Keep an eye on Reimu.",
        ]
        def model_reply(_resource, _body):
            return {"choices": [{"message": {"content": content.pop(0)}}]}
        with patch.object(APIClient, "_request", side_effect=model_reply) as transport:
            self.assertEqual(scheduler.summarize_days(client), "")
            activity = {"day": 1, "time": "Morning", "place": "Living room", "actors": ("rival", "reimu"),
                        "summary": "Takumi talked with Reimu.", "kind": "rival_action", "important": True,
                        "character_context": {"rival": {"性格": "温柔", "强度": "强"}}}
            self.assertEqual(scheduler.enrich_background_batch([activity], client), "")
            persona = client.generate_rival_persona({"性格": "温柔"}, "en")
        self.assertEqual(persona["speech_style"], "Soft-spoken.")
        self.assertIn("remembers the conversation", scheduler.character_memory.get_long_term("reimu"))
        self.assertIn("remembers hearing", scheduler.character_memory.get_long_term("marisa"))
        bodies = [call.args[1]["messages"][0]["content"] for call in transport.call_args_list]
        self.assertEqual(len(bodies), 5)
        self.assertTrue(all(not has_cjk(body) for body in bodies), bodies)
        self.assertIn("Day 1", bodies[0])
        self.assertIn("[Existing Long-Term Memory]", bodies[1])
        self.assertIn("Off-screen interaction", bodies[3])
        self.assertIn("Gentle", bodies[4])
        unconfigured = APIClient(APISettings())
        with self.assertRaisesRegex(APIError, "Connect to an endpoint and select a model"):
            unconfigured.generate_rival_persona({"Personality": "Gentle"}, "en")

    def test_debugger_language_picker_autofollow_and_open_settings_update_in_place(self):
        try:
            root = tk.Tk()
        except tk.TclError:
            # Some Windows hosts can initialize the installed Tcl only through relative library paths.
            tcl = Path(sys.base_prefix) / "tcl"
            if os.name != "nt" or not (tcl / "tcl8.6/init.tcl").is_file() or os.environ.get("TCL_LIBRARY") == "tcl8.6":
                raise
            env = dict(os.environ, TCL_LIBRARY="tcl8.6", TK_LIBRARY="tk8.6", PYTHONPATH=str(PROJECT_ROOT))
            result = subprocess.run([sys.executable, "-m", "unittest", "-q", self.id()], cwd=tcl, env=env,
                                    capture_output=True, encoding="utf-8", errors="replace", timeout=15)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            return
        root.withdraw()
        path = self.root / "api_settings.json"
        debugger = Debugger(root, None, "english", save_root=self.root / "saves", api_path=path)
        self.addCleanup(debugger.close)
        self.assertEqual(debugger.locale, "zh_CN")
        self.assertEqual(debugger.language_picker.current(), 0)
        debugger._open_api_settings()
        dialog = debugger._settings_dialogs[0]
        self.assertEqual(dialog.title(), "LLM API 设置")
        debugger.language_picker.current(2)
        debugger.language_picker.event_generate("<<ComboboxSelected>>")
        root.update()
        self.assertEqual(APISettings.load(path).ui_language, "en")
        self.assertEqual(root.title(), "Log Mod Debugger")
        self.assertEqual(dialog.title(), "LLM API Settings")
        self.assertIn("Endpoint", widget_texts(dialog))
        self.assertIn("Connect and Load Models", widget_texts(dialog))
        self.assertEqual(debugger.launch_button.cget("text"), "Start Test Game")
        self.assertEqual(debugger.tabs.tab(debugger.debug_workspace, "text"), "Debug Workspace")
        self.assertIn("Generate Rival Persona with AI", widget_texts(debugger.debug_workspace))
        self.assertEqual(debugger.debug_workspace.active_preset_label.get(), "Active Preset: Default")
        self.assertEqual(debugger.token_label_var.get(),
                         "Last action: -- tokens  |  Total: 0 tokens (Primary: 0 / Secondary: 0)")
        debugger.set_ui_language("zh_CN")
        self.assertEqual(dialog.title(), "LLM API 设置")
        debugger.set_ui_language("auto")
        debugger.hook = EventHookReader(self.root)
        def unlink_hook():
            debugger.hook = None
        self.addCleanup(unlink_hook)
        english = english_talk()
        write_json(self.root / "latest_state.json", {"state": english["state_after"], "language": "en"})
        debugger.scheduler.sync_active_presets(debugger.hook)
        debugger._read_game_locale()
        debugger._refresh_workspace_locale()
        self.assertEqual(APISettings.load(path).ui_language, "auto")
        self.assertEqual(debugger.locale, "en")
        self.assertEqual(debugger.debug_workspace.active_preset_label.get(), "Active Preset: Slut")

    def test_godot_472_headless_native_english_api_and_log_ui(self):
        bundled = sorted(LOCAL.glob("runtime/godot-4.7.2/*_console.exe"))
        executable = bundled[-1] if bundled else os.environ.get("GODOT_BIN") or shutil.which("godot4") or shutil.which("godot")
        if not executable:
            self.skipTest("Godot executable is unavailable")
        pack = self.root / "game.zip"
        build_pack(PROJECT_ROOT, pack, event_hook=True)
        (self.root / "override.cfg").write_text(OVERRIDE_CONFIG, encoding="utf-8")
        env = dict(os.environ, LLM_MOD_BRIDGE_DIR=str(self.root / "bridge"))
        env.update({key: str(self.root) for key in ("APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "XDG_DATA_HOME")})
        fixture = SOURCE / "fixtures" / "native_english_probe.gd"
        run = subprocess.run([str(executable), "--headless", "--main-pack", str(pack), "--script", str(fixture),
                              "--log-file", str(self.root / "godot.log"), "--", "--lang=en"], env=env,
                             capture_output=True, encoding="utf-8", errors="replace", timeout=22)
        output = run.stdout + run.stderr
        self.assertEqual(run.returncode, 0, output)
        self.assertIn("Godot Engine v4.7.2", output)
        self.assertIn("LLM_ENGLISH_UI_PASSED", output)
        self.assertNotIn("SCRIPT ERROR", output)
        reader = EventHookReader(self.root / "bridge/events")
        record = next(row for row in reader.read_records()[0] if row["event"]["id"] == "talk")
        self.assertEqual(record["language"], "en")
        scheduler = SavePromptScheduler(self.root, "native-english")
        payload = scheduler.capture(record).payload
        self.assertFalse(has_cjk(payload), payload)
        self.assertIn("Active Preset: Slut", payload)

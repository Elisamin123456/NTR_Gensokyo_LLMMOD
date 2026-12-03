"""Authored role templates and character journal boundaries."""
import tempfile
import unittest
import json
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

from .api_client import APIError, write_json
from .background_activity import background_activity, background_events
from .character_memory import CharacterMemory, stage
from .event_hook import EventHookReader, split_event
from .live_prompt import SavePromptScheduler
from .persona_store import DEFAULT_CONFIG
from .prompt_interpreter import interpret_hook, sample_response
from .prompt_scheduler import compact_json
from .role_context import role_blocks
from .test_prompt_pipeline import recorded_event


def observed(actor, name, *, day=1):
    record = recorded_event()
    record["event"]["entity_id"] = actor
    record["action_parameters"]["target"] = actor
    record["log_segments"][0]["text"] = f"{name}「原作对白」"
    record["state_after"]["day"] = day
    record["state_after"]["rival"] = {"name": name} if actor == "rival" else {}
    catalog = {actor: {"aliases": (name,), "profile": {"name": name}}}
    return record, interpret_hook(split_event(record), catalog, replace_log=True)


class RoleMemoryTests(unittest.TestCase):
    def test_native_mushroom_invitation_keeps_the_character_as_speaker(self):
        with tempfile.TemporaryDirectory() as root:
            name = "雾雨魔理沙"
            catalog = {"marisa": {"aliases": [name, "魔理沙"], "profile": {"name": name}}}
            scheduler = SavePromptScheduler(root, "game", catalog=catalog)
            notice, _ = observed("marisa", name, day=3)
            notice["state_before"]["day"] = 3
            notice["state_after"]["pc"]["name"] = "悠斗"
            notice["event"] = {"kind": "notice", "id": "", "entity_id": ""}
            notice["action_parameters"] = {}
            notice["character_context"] = {"marisa": {"当前位置": "悠斗的房间"}}
            notice["log_segments"] = [
                {"source_log_id": "run:1:0", "text": name + "「哦，在这儿」"},
                {"source_log_id": "run:1:1", "text": name + "「喂，闲着吧？庭院的角落里长了种奇怪的蘑菇。去看看呗」"
                 + name + "已经拉起了你的胳膊。"},
                {"source_log_id": "run:1:2", "text": "你说：「这句不属于魔理沙」"},
            ]
            original = scheduler.capture(notice)
            self.assertEqual(json.loads(original.payload)["input"], "")
            self.assertEqual(scheduler.character_memory.get("marisa")["entries"][0]["input"], "")

            talk, _ = observed("marisa", name, day=3)
            talk.update(event_id="run:2", sequence=2)
            talk["state_after"]["pc"]["name"] = "悠斗"
            talk["log_segments"][0]["source_log_id"] = "run:2:0"
            player_input = "欸，你怎么一大早带我去找蘑菇了？"
            turn = scheduler.capture(talk, enabled=True, raw_input=player_input)
            prompt = json.loads(turn.payload)
            self.assertEqual(prompt["input"], player_input)
            self.assertIn(f"{name}说：哦，在这儿", prompt["memory"])
            self.assertIn(f"{name}说：喂，闲着吧？", prompt["memory"])
            self.assertIn("已经拉起了你的胳膊。", prompt["memory"])
            self.assertNotIn("你说：", prompt["memory"])
            self.assertNotIn("玩家悠斗输入", prompt["memory"])
            self.assertNotIn("这句不属于魔理沙", prompt["memory"])

    def test_old_edited_snapshot_renders_exact_native_paragraphs_with_speaker_names(self):
        with tempfile.TemporaryDirectory() as root:
            name = "雾雨魔理沙"
            catalog = {"marisa": {"aliases": [name], "profile": {"name": name}}}
            first = SavePromptScheduler(root, "game", catalog=catalog)
            native = {"day": 3, "time": "清晨", "place": "房间", "user": "悠斗", "event": "", "input": "",
                      "replies": [{"source": "run:1:0", "action": "", "dialogue": "来看看蘑菇"}]}
            first.character_memory.put("marisa", {"entries": [native], "summaries": [],
                "edits": {"3": {"text": "在清晨房间，你说：来看看蘑菇\n\n手动写下的备注", "count": 1}}})
            key = "a" * 64
            first.checkpoint(key)
            restored = SavePromptScheduler(root, "game", catalog=catalog)
            restored.restore(key, {"day": 3})
            memory = restored.custom_values("marisa")["memory"]
            self.assertIn(f"{name}说：来看看蘑菇", memory)
            self.assertIn("手动写下的备注", memory)
            self.assertNotIn("你说：", memory)

    def test_background_memory_tracks_movement_company_and_confirmed_actions_per_actor(self):
        with tempfile.TemporaryDirectory() as root:
            names = {"marisa": "雾雨魔理沙", "reimu": "博丽灵梦", "sanae": "东风谷早苗", "sakuya": "十六夜咲夜"}
            catalog = {actor: {"aliases": [name], "profile": {"name": name}} for actor, name in names.items()}
            scheduler = SavePromptScheduler(root, "game", catalog=catalog)
            record = recorded_event("next")
            record.update(log_segments=[], event={"kind": "next", "id": "early", "entity_id": ""}, action_parameters={})
            before = {"day": 3, "slot": "evening", "pc": {"room": "room_pc", "name": "悠斗"},
                      "rival": {"room": "kitchen", "name": "诚"},
                      "heroines": {"marisa": {"room": "engawa"}, "reimu": {"room": "garden"},
                                   "sakuya": {"room": "garden"}, "sanae": {"room": "kitchen"}},
                      "rival_log": ["3日目傍晚：早苗を狙って台所へ"]}
            after = deepcopy(before)
            after.update(day=4, slot="early")
            after["heroines"]["marisa"].update(room="garden", chat_with_slot=["reimu"])
            after["heroines"]["reimu"]["chat_with_slot"] = ["marisa"]
            after["rival_log"] += ["3日目傍晚：早苗に手伝う（好感度++）", "3日目傍晚：早苗から謝る"]
            record.update(state_before=before, state_after=after)
            turn = scheduler.capture(record)
            self.assertIsNone(turn.response)
            self.assertEqual(json.loads(turn.payload)["input"], "")
            journals = scheduler.character_memory.snapshot()
            self.assertTrue(all(not entry["input"] for journal in journals.values() for entry in journal["entries"]))
            memory = scheduler.custom_values("marisa")["memory"]
            self.assertIn("来到庭院", memory)
            self.assertIn("博丽灵梦、十六夜咲夜同处", memory)
            self.assertIn("与博丽灵梦交谈", memory)
            self.assertIn("与雾雨魔理沙交谈", scheduler.custom_values("reimu")["memory"])
            self.assertNotIn("交谈", scheduler.custom_values("sakuya")["memory"])
            sanae = scheduler.character_memory.current("sanae", names["sanae"], 3)
            self.assertIn("得到了诚的帮助", sanae)
            self.assertIn("向诚道歉", sanae)
            self.assertIn("收到了东风谷早苗的道歉", scheduler.character_memory.current("rival", "诚", 3))
            self.assertIn("第3天", sanae)
            self.assertNotIn("好感度", sanae)
            scheduler.capture({**record, "event_id": "run:2", "sequence": 2, "state_before": after})
            self.assertEqual(scheduler.character_memory.snapshot(), journals)
            hook = EventHookReader(Path(root))
            scheduler.bind(hook)
            key = "b" * 64
            tail = deepcopy(after)
            tail["heroines"]["marisa"]["room"] = "kitchen"
            timeline = (record, {"record_type": "checkpoint", "key": key},
                        {**record, "event_id": "run:3", "sequence": 3, "state_before": after, "state_after": tail})
            (hook.directory / "events.jsonl").write_text(
                "".join(compact_json(row) + "\n" for row in timeline), encoding="utf-8")
            restored = SavePromptScheduler(root, "game", catalog=catalog)
            restored.restore(key, {"day": 4})
            self.assertEqual(restored.character_memory.snapshot(), journals)

    def test_heroine_and_rival_have_their_authored_templates_and_native_fields(self):
        for actor in ("reimu", "marisa", "sanae", "sakuya"):
            with self.subTest(actor=actor):
                record, event = observed(actor, "测试角色")
                record["character_context"] = {actor: {"好感度": "不太在意", "修罗场反应": "发怒"}}
                blocks = role_blocks(event, record)
                self.assertEqual(blocks["system"], DEFAULT_CONFIG["system_prompts"]["heroine"].replace("{char}", "测试角色"))
                self.assertTrue(blocks["character"].startswith("请你扮演以下角色：测试角色\n"))
                for key in ("archetype", "bio", "speech_style", "relationship_guide"):
                    self.assertIn(DEFAULT_CONFIG["characters"][actor][key], blocks["character"])
                self.assertIn("好感度：不太在意\n修罗场反应：发怒", blocks["character"])
        record, event = observed("rival", "对手姓名")
        native = {"真命": "雾雨魔理沙", "目标": "博丽灵梦", "所托之事": "无",
                  "性欲": 3, "强度": "普通", "性格": "温柔"}
        record["character_context"] = {"rival": native}
        blocks = role_blocks(event, record)
        self.assertEqual(blocks["system"], DEFAULT_CONFIG["system_prompts"]["rival"].replace("{char}", "对手姓名"))
        rival = DEFAULT_CONFIG["characters"]["rival"]
        for field in ("bio", "speech_style", "relationship_guide"):
            self.assertIn(rival[field], blocks["character"])
        self.assertIn(rival["personality_presets"]["温柔"], blocks["character"])
        self.assertNotIn(rival["personality_presets"]["强势"], blocks["character"])
        for label, value in native.items():
            self.assertIn(f"{label}：{value}", blocks["character"])

    def test_role_config_hot_reloads_between_captures_and_on_regenerate(self):
        record, _ = observed("rival", "诚")
        record.update(character_context={"rival": {"性格": "旁观"}}, player_input="早上好", replace_requested=True)
        catalog = {"rival": {"aliases": ["诚"], "profile": {"name": "诚"}}}
        with tempfile.TemporaryDirectory() as root:
            scheduler = SavePromptScheduler(root, "game", catalog=catalog, allow_mock=True)
            first = scheduler.capture(record, enabled=True, raw_input=record["player_input"])
            self.assertIn(DEFAULT_CONFIG["characters"]["rival"]["bio"], json.loads(first.payload)["character"])
            write_json(scheduler.persona_store.path, {
                "system_prompts": {"rival": "新的系统提示：{char}"},
                "characters": {"rival": {"bio": "负责值班", "capabilities": "善于记账",
                                         "personality_presets": {"旁观": "先听再回答"}}},
            })
            retry = scheduler.regenerate(record, first, {"event_id": "run:1", "attempt": 1})
            later = scheduler.capture(record)
            for turn in (retry, later):
                blocks = json.loads(turn.payload)
                self.assertEqual(blocks["system"], "新的系统提示：诚")
                for text in ("负责值班", "善于记账", "先听再回答", "性格：旁观", "原作对白"):
                    self.assertIn(text, blocks["character"] + blocks["event"])

    def test_old_journal_and_independent_tier_edits_round_trip(self):
        with tempfile.TemporaryDirectory() as root:
            journal = CharacterMemory(Path(root) / "memory")
            _, event = observed("sakuya", "咲夜", day=3)
            legacy = {"entries": [stage(event)["sakuya"]], "summaries": [], "edits": {}}
            write_json(journal.directory / "sakuya.json", legacy)
            self.assertEqual(journal.get_long_term("sakuya"), "")
            journal.set_long_term("sakuya", "答应帮玩家整理书籍。")
            journal.save_tiers("sakuya", "咲夜", 3, journal.get_long_term("sakuya"),
                               "第1天：\n我收拾了厨房。\n\n第2天：\n我去过庭院。", "我在桌边等候。")
            tiers = journal.get_tiers("sakuya", "咲夜", 3)
            self.assertEqual(tiers["today"], "我在桌边等候。")
            self.assertEqual(tiers["long_term"], "答应帮玩家整理书籍。")
            self.assertIn("第2天：\n我去过庭院。", tiers["summaries"])
            self.assertEqual(journal.get("sakuya")["entries"], legacy["entries"])
            prompt = journal.prompt(event)
            self.assertLess(prompt.index("【长期记忆】"), prompt.index("第1天"))
            self.assertLess(prompt.index("第2天"), prompt.index("第3天"))
            archive = (journal.directory / "sakuya.md").read_text(encoding="utf-8")
            for text in ("【长期记忆】", "【往日摘要】", "## 原始记录", "原作对白"):
                self.assertIn(text, archive)
            journal.save_tiers("rival", "诚", 1, "先确认约定。", "手动录入的摘要。", "今天搬了书。")
            self.assertEqual(journal.get_tiers("rival", "诚", 1),
                             {"long_term": "先确认约定。", "summaries": "手动录入的摘要。", "today": "今天搬了书。"})

    def test_daily_summary_merges_long_term_and_keeps_old_text_on_failure(self):
        with tempfile.TemporaryDirectory() as root:
            journal = CharacterMemory(Path(root) / "memory")
            _, event = observed("sakuya", "咲夜", day=1)
            journal.append(stage(event), ("run:1:0",))
            journal.set_long_term("sakuya", "一项旧约定")
            names = {"sakuya": "咲夜"}
            summarize = Mock(return_value={"sakuya": "我守过约。"})

            def merge(actor, name, day, existing, summary, instruction):
                self.assertEqual(journal.get(actor)["summaries"][-1]["text"], summary)
                self.assertEqual((actor, name, day, existing, summary, instruction),
                                 ("sakuya", "咲夜", 1, "一项旧约定", "我守过约。", "合并"))
                return "一项旧约定；已履行。"

            journal.summarize_day(1, names, names, summarize, "摘要", merge, "合并")
            summarize.assert_called_once()
            self.assertEqual(summarize.call_args.args[2], "摘要")
            self.assertEqual(journal.get_long_term("sakuya"), "一项旧约定；已履行。")
            for day, response in ((2, Mock(side_effect=RuntimeError("请求中断"))), (3, Mock(return_value=" "))):
                _, event = observed("sakuya", "咲夜", day=day)
                journal.append(stage(event), ("run:1:0",))
                journal.summarize_day(day, names, names, summarize, merge_long_term=response)
                response.assert_called_once()
                self.assertEqual(journal.get_long_term("sakuya"), "一项旧约定；已履行。")
                self.assertEqual(journal.get("sakuya")["summaries"][-1]["start"], day)

    def test_background_queue_policy_template_first_and_enrichment_idempotency(self):
        record = recorded_event("next")
        names = {"pc": "玩家", "rival": "诚", "reimu": "灵梦", "marisa": "魔理沙", "sakuya": "咲夜"}
        catalog = {actor: {"aliases": [name], "profile": {"name": name}} for actor, name in names.items()}
        before = {"day": 3, "slot": "early", "pc": {"room": "room_pc"}, "rival": {"room": "kitchen", "name": "诚"},
                  "heroines": {"sakuya": {"room": "hall"}, "reimu": {"room": "engawa"}, "marisa": {"room": "garden"}}}
        after = deepcopy(before)
        after["heroines"]["sakuya"]["room"] = "kitchen"
        after["heroines"]["reimu"].update(room="garden", chat_with_slot=["marisa"])
        after["heroines"]["marisa"]["chat_with_slot"] = ["reimu"]
        after["rival_log"] = ["3日目早朝：咲夜に褒める"]
        record.update(state_before=before, state_after=after, action_parameters={}, log_segments=[],
                      event={"kind": "next", "id": "early", "entity_id": ""},
                      character_context={"rival": {"性格": "病弱"}})
        events = background_events(record, names, catalog)
        self.assertEqual([(event["kind"], event["important"]) for event in events],
                         [("rival_action", True), ("presence", True), ("presence", False),
                          ("presence", False), ("friend_chat", True)])
        self.assertEqual(set(events[1]["actors"]), {"sakuya", "rival"})
        self.assertEqual(list(background_activity(record, names, catalog)), [
            (actor, event["day"], event["time"], event["place"], action)
            for event in events for actor, action in event["per_actor"].items()
        ])
        with tempfile.TemporaryDirectory() as root:
            scheduler = SavePromptScheduler(root, "game", catalog=catalog)
            scheduler.character_memory.set_long_term("rival", "先听其他人的意见。")
            for index, (mode, count) in enumerate((("template_only", 0), ("important_only", 3), ("all", 5)), 1):
                write_json(scheduler.persona_store.path, {"background_api_mode": mode, "system_prompts": {"background": "幕后"}})
                turn = scheduler.capture({**record, "event_id": f"run:{index}"})
                self.assertIsNone(turn.response)
                batch = scheduler.drain_background_queue()
                self.assertEqual(len(batch), count)
                self.assertEqual(scheduler.drain_background_queue(), [])
                self.assertIn("得到了诚的称赞", scheduler.memory_tiers("sakuya")["today"])

            def generate(_description, actors_context, instruction):
                self.assertEqual(instruction, "幕后")
                rival = actors_context.get("rival")
                if rival:
                    self.assertEqual(rival["long_term"], "先听其他人的意见。")
                    self.assertEqual(rival["persona"]["personality_guide"],
                                     DEFAULT_CONFIG["characters"]["rival"]["personality_presets"]["病弱"])
                return {actor: f"我记得发生了这件事（{actor}）。" for actor in actors_context}

            api = Mock(enrich_background=Mock(side_effect=generate))
            self.assertEqual(scheduler.enrich_background_batch(batch, api), "")
            self.assertEqual(api.enrich_background.call_count, 5)
            self.assertIn("我记得发生了这件事（rival）", scheduler.memory_tiers("rival")["today"])
            self.assertNotIn("（rival）", scheduler.memory_tiers("reimu")["today"])
            journals = scheduler.character_memory.snapshot()
            scheduler.enrich_background_batch(batch, api)
            self.assertEqual(scheduler.character_memory.snapshot(), journals)
            api.enrich_background.side_effect = APIError("后台请求中断")
            self.assertIn("后台请求中断", scheduler.enrich_background_batch(batch[:1], api))
            self.assertEqual(scheduler.character_memory.snapshot(), journals)

            def restore_during_request(_description, actors_context, _instruction):
                scheduler.restore("", {"day": 3})
                return {actor: "旧存档的回答" for actor in actors_context}

            api.enrich_background.side_effect = restore_during_request
            self.assertEqual(scheduler.enrich_background_batch(batch, api), "")
            self.assertEqual(scheduler.character_memory.snapshot(), {})

    def test_enrichment_added_during_or_after_summary_stays_visible_on_the_next_day(self):
        with tempfile.TemporaryDirectory() as root:
            journal = CharacterMemory(Path(root) / "memory")
            _, event = observed("rival", "诚")
            native = stage(event)
            journal.append(native, ("run:1:0",))

            def append_note(source, text):
                entry = {**native["rival"], "background_enrichment_id": source,
                         "replies": [{"source": source, "action": text, "dialogue": ""}]}
                journal.append({"rival": entry}, (source,))

            def summarize(_day, notes, _instruction):
                self.assertIn("原作对白", notes["rival"])
                append_note("a", "我帮忙搬了书。")
                return {"rival": "我与玩家交谈。"}

            journal.summarize_day(1, ["rival"], {"rival": "诚"}, summarize)
            append_note("b", "我随后收好了钥匙。")
            append_note("b", "我随后收好了钥匙。")
            tomorrow = journal.current("rival", "诚", 2)
            self.assertIn("第1天：\n我与玩家交谈。", tomorrow)
            self.assertEqual(tomorrow.count("我帮忙搬了书。"), 1)
            self.assertEqual(tomorrow.count("我随后收好了钥匙。"), 1)

    def test_prompt_uses_that_day_and_summaries_while_archive_keeps_originals(self):
        with tempfile.TemporaryDirectory() as root:
            journal = CharacterMemory(Path(root) / "memory")
            for day in (1, 2, 3):
                _, event = observed("sakuya", "咲夜", day=day)
                staged = stage(event, f"第{day}轮", sample_response(event))
                journal.append(staged, ["run:1:0"])
            _, reimu = observed("reimu", "灵梦")
            journal.append(stage(reimu, "只对灵梦说", sample_response(reimu)), ["run:1:0"])
            self.assertEqual(set(journal.snapshot()), {"sakuya", "reimu"})
            text = journal.prompt(event)
            self.assertIn("第3轮", text)
            self.assertNotIn("第1轮", text)
            self.assertNotIn("只对灵梦说", text)
            self.assertEqual(journal.due(2, set()), {1: ["reimu", "sakuya"], 2: ["sakuya"]})
            summarize = Mock(return_value={"sakuya": "我和玩家聊过。", "reimu": "我听到了玩家的话。"})
            journal.summarize_day(1, ("sakuya", "reimu"), {"sakuya": "咲夜", "reimu": "灵梦"}, summarize)
            day, notes, instruction = summarize.call_args.args
            self.assertEqual(day, 1)
            self.assertIn("第1轮", notes["sakuya"])
            self.assertNotIn("第2轮", notes["sakuya"])
            self.assertIn("第一人称", instruction)
            after = journal.prompt(event)
            self.assertIn("第1天：\n我和玩家聊过。", after)
            self.assertIn("第3轮", after)
            self.assertNotIn("第1轮", after)
            self.assertIn("第1轮", (journal.directory / "sakuya.md").read_text(encoding="utf-8"))
            self.assertEqual(journal.due(2, set()), {2: ["sakuya"]})

    def test_known_passthrough_memory_day_summary_and_custom_edits(self):
        with tempfile.TemporaryDirectory() as root:
            record, _ = observed("sakuya", "咲夜")
            catalog = {"sakuya": {"aliases": ["咲夜"], "profile": {"name": "咲夜"}}}
            scheduler = SavePromptScheduler(root, "game", catalog=catalog)
            record["event"]["kind"] = "notice"
            record["log_segments"] += [{"source_log_id": "run:1:2", "text": "咲夜把杯子放回桌上。"},
                                       {"source_log_id": "run:1:3", "text": "屋外有一个身份不明的人。"}]
            original = scheduler.capture(record)
            self.assertIsNone(original.response)
            view = scheduler.custom_values("sakuya")
            self.assertIn("原作对白", view["memory"])
            self.assertIn("把杯子放回桌上", view["memory"])
            self.assertNotIn("身份不明", view["memory"])
            settings = {"actor": "global", "prefix": "全局前", "suffix": "全局后"}
            scheduler.save_custom(settings)
            scheduler.save_custom({**view, "memory": view["memory"] + "\n\n手动备注", "prefix": "角色前", "suffix": "角色后"})
            scheduler.checkpoint("1" * 64)
            next_day = deepcopy(record)
            next_day["state_after"]["day"] = 2
            next_day["event"] = {"kind": "next", "id": "early", "entity_id": ""}
            next_day["log_segments"] = []
            api = Mock()
            api.summarize_day.return_value = {"sakuya": "我放好了杯子。"}
            api.merge_long_term.return_value = "我负责收拾茶具。"
            write_json(scheduler.persona_store.path, {"system_prompts": {"daily_summary": "自定摘要", "long_term_merge": "自定合并"}})
            self.assertTrue(scheduler.summary_due(next_day))
            self.assertIsNone(scheduler.capture(next_day, api_client=api).response)
            api.summarize_day.assert_called_once()
            self.assertIn("手动备注", api.summarize_day.call_args.args[1]["sakuya"])
            self.assertEqual(api.summarize_day.call_args.args[2], "自定摘要")
            api.merge_long_term.assert_called_once_with("咲夜", 1, "", "我放好了杯子。", "自定合并")
            api.reply.assert_not_called()
            scheduler.capture(next_day, api_client=api)
            api.summarize_day.assert_called_once()
            talk, _ = observed("sakuya", "咲夜", day=2)
            prompt = json.loads(scheduler.capture(talk, enabled=True, raw_input="今天好").payload)
            self.assertIn("我放好了杯子", prompt["memory"])
            self.assertIn("【长期记忆】\n我负责收拾茶具。", prompt["memory"])
            self.assertNotIn("原作对白", prompt["memory"])
            self.assertEqual(prompt["pre_input"], "全局前\n\n角色前")
            self.assertEqual(prompt["post_input"], "角色后\n\n全局后")
            scheduler.restore("1" * 64, {"day": 1})
            self.assertIn("手动备注", scheduler.custom_values("sakuya")["memory"])

    def test_regeneration_removes_only_the_selected_reply_and_recovers_at_save_boundary(self):
        with tempfile.TemporaryDirectory() as root:
            root = Path(root)
            catalog = {"sakuya": {"aliases": ["咲夜"], "profile": {"name": "咲夜"}}}
            scheduler = SavePromptScheduler(root, "game", catalog=catalog)
            scheduler.bind(EventHookReader(root))
            name = "sakuya"
            timeline = []
            for index, reply in enumerate(("保留我", "被替换的那条"), 1):
                record, _ = observed(name, "咲夜")
                record.update(event_id=f"run:{index}", sequence=index, player_input="同样的输入", replace_requested=True)
                for row_index, row in enumerate(record["log_segments"]):
                    row["source_log_id"] = f"run:{index}:{row_index}"
                api = Mock(reply=Mock(return_value=compact_json(
                    {"log_output": [{"dialogue": reply, "action": "点头"}], "system_dispatch": {}})))
                turn = scheduler.capture(record, enabled=True, raw_input=record["player_input"], api_client=api)
                ack = {"record_type": "reply_applied", "event_id": record["event_id"], "sources": [f"run:{index}:0"]}
                scheduler.control(ack)
                timeline.extend((record, ack))

            def model(_event, payload, _recent):
                memory = scheduler.custom_values(name)["memory"]
                self.assertNotIn("被替换的那条", memory)
                self.assertIn("保留我", memory)
                self.assertEqual(payload, turn.payload)
                return compact_json({"log_output": [{"dialogue": "替代文本", "action": "抬头"}], "system_dispatch": {}})

            request = {"record_type": "regenerate", "event_id": "run:2", "sequence": 2, "attempt": 1,
                       "sources": ["run:2:0"]}
            scheduler.regenerate(record, turn, request, api_client=Mock(reply=model))
            scheduler.control(ack)
            self.assertEqual(scheduler.history_events, ["run:1"])
            ack = {**ack, "attempt": 1}
            scheduler.control(ack)
            timeline.extend((request, ack))
            self.assertEqual(scheduler.history_events, ["run:1", "run:2"])
            self.assertIn("替代文本", scheduler.custom_values(name)["memory"])
            self.assertNotIn("被替换的那条", scheduler.custom_values(name)["memory"])
            archive = (scheduler.character_memory.directory / "sakuya.md").read_text(encoding="utf-8")
            self.assertNotIn("被替换的那条", archive)

            key = "2" * 64
            timeline.append({"record_type": "checkpoint", "key": key})
            (root / "events.jsonl").write_text("".join(compact_json(row) + "\n" for row in timeline), encoding="utf-8")
            restored = SavePromptScheduler(root, "game", catalog=catalog)
            restored.restore(key, {"day": 1})
            self.assertEqual(restored.history, scheduler.history)
            self.assertEqual(restored.custom_values(name)["memory"], scheduler.custom_values(name)["memory"])

    def test_failed_turn_retries_keep_one_memory_and_recover_from_timeline(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            catalog = {"sakuya": {"aliases": ["咲夜"], "profile": {"name": "咲夜"}}}
            scheduler = SavePromptScheduler(root, "game", catalog=catalog)
            scheduler.bind(EventHookReader(root))
            record, _ = observed("sakuya", "咲夜")
            record.update(event_id="run:1", sequence=1, player_input="本轮玩家输入", replace_requested=True)
            source = record["log_segments"][0]["source_log_id"]
            unavailable = Mock(reply=Mock(side_effect=ValueError("连接失败")))
            first = scheduler.capture(record, enabled=True, raw_input=record["player_input"], api_client=unavailable)
            ack = {"record_type": "reply_applied", "event_id": "run:1", "attempt": 0, "sources": []}
            scheduler.control(ack)
            baseline = scheduler.character_memory.get("sakuya")["entries"]
            fallback = [entry for entry in baseline if entry.get("fallback_event_id") == "run:1"]
            self.assertEqual(len(fallback), 1)
            self.assertEqual(fallback[0]["replies"][0]["dialogue"], "原作对白")

            request = {"record_type": "regenerate", "event_id": "run:1", "sequence": 1, "attempt": 1}
            failed_again = scheduler.regenerate(record, first, request, api_client=unavailable)
            second_ack = {**ack, "attempt": 1}
            scheduler.control(second_ack)
            self.assertEqual(scheduler.character_memory.get("sakuya")["entries"], baseline)
            self.assertEqual(failed_again.payload, first.payload)

            retry = {**request, "attempt": 2}
            reply = Mock(reply=Mock(return_value=compact_json(
                {"log_output": [{"dialogue": "已恢复的回复", "action": "点头"}], "system_dispatch": {}})))
            recovered = scheduler.regenerate(record, failed_again, retry, api_client=reply)
            self.assertEqual(recovered.payload, first.payload)
            applied = {**ack, "attempt": 2, "sources": [source]}
            scheduler.control(applied)
            journal = scheduler.character_memory.get("sakuya")
            self.assertEqual([entry["input"] for entry in journal["entries"] if entry["input"]], ["本轮玩家输入"])
            self.assertIn("已恢复的回复", scheduler.custom_values("sakuya")["memory"])
            self.assertNotIn("原作对白", scheduler.custom_values("sakuya")["memory"])

            key = "4" * 64
            timeline = [record, ack, request, second_ack, retry, applied, {"record_type": "checkpoint", "key": key}]
            (root / "events.jsonl").write_text("".join(compact_json(row) + "\n" for row in timeline), encoding="utf-8")
            restored = SavePromptScheduler(root, "game", catalog=catalog)
            restored.restore(key, {"day": 1})
            self.assertEqual(restored.history, scheduler.history)
            self.assertEqual(restored.character_memory.get("sakuya"), journal)

"""Check the requested wire format and the dialogue-and-action log template."""
from io import BytesIO
import json
import unittest
from unittest.mock import Mock, patch

from .api_client import APIClient, APIError, APISettings
from .event_hook import split_event
from .model_prompt import build_model_prompt
from .prompt_interpreter import interpret_hook, interpret_response, sample_response
from .prompt_scheduler import MODULE_ORDER, compact_json, hook_blocks


SPEECH = "[color=#07aa99]Ada[/color]「原始正文。」"
FEEDBACK = "（Ada　好感：微增）"
CATALOG = {"ada": {"aliases": ["Ada"], "profile": {"name": "Ada"}}}


def recorded_event(kind="command"):
    return {
        "event_id": "run:1", "sequence": 1,
        "event": {"kind": kind, "id": "talk", "entity_id": "ada"},
        "action_parameters": {"target": "ada", "command": {"id": "talk", "effect": {"mood": 99}}},
        "cues": [{"kind": "param", "arg": "mood_up", "who": "ada"}],
        "log_segments": [{"source_log_id": "run:1:0", "text": SPEECH},
                         {"source_log_id": "run:1:1", "text": FEEDBACK}],
        "state_before": {"day": 1, "slot": "early", "ap": 5, "pc": {"room": "hall"},
                         "heroines": {"ada": {"pc": {"mood": 40, "relation": "friend"}}}},
        "state_after": {
            "day": 1, "slot": "early", "ap": 4, "pc": {"room": "hall"}, "rng_seed": "private",
            "heroines": {"ada": {"pc": {"mood": 43, "affection_carry": 90, "relation": "friend"}},
                         "other": {"pc": {"mood": 55}}},
        },
    }


class PromptPipelineTests(unittest.TestCase):
    def test_prompt_has_ordered_blocks_with_blank_lines(self):
        record = recorded_event()
        record["state_after"]["pc"]["name"] = "悠斗"
        event = interpret_hook(split_event(record), CATALOG, replace_log=True)
        wire = build_model_prompt(event, hook_blocks(event, "  接着说  "))
        prompt = json.loads(wire)
        self.assertEqual(tuple(prompt), MODULE_ORDER)
        self.assertEqual(wire.count("\n\n"), len(MODULE_ORDER) - 1)
        self.assertEqual([prompt[key] for key in ("system", "character", "memory", "injected_prompt_mod")],
                         ["", "", "", ""])
        self.assertEqual(prompt["event"].splitlines(), [
            "当前事件：悠斗对Ada进行交谈", "原作本轮语气/意图参考：Ada「原始正文。」",
        ])
        self.assertEqual(prompt["input"], "接着说")
        self.assertIn("Ada的心情值：43", prompt["state"].splitlines())
        self.assertTrue(all("：" in line for line in prompt["state"].splitlines()))
        self.assertEqual(prompt["output_format"],
                         "你因为悠斗的交谈，对他增加了心情3点。\n请你以:'Ada「你对悠斗的对话」你的动作'的格式进行输出")
        for private in ("source_log_id", "event_id", "rng_seed", "affection_carry", "effect",
                        "log_output", "system_dispatch"):
            self.assertNotIn(private, wire)

    def test_dialogue_replaces_original_body_and_keeps_separate_feedback(self):
        record = recorded_event()
        event = interpret_hook(split_event(record), CATALOG, replace_log=True)
        response = sample_response(event)
        self.assertEqual(response, {
            "log_output": [{"dialogue": "对话内容", "action": "角色动作"}],
            "system_dispatch": {},
        })
        result = interpret_response(event, compact_json(response))
        self.assertEqual(result["rendered_log"], [
            {"source_log_id": "run:1:0", "text": "Ada「'对话内容'」角色动作"},
            record["log_segments"][1],
        ])

    def test_narration_uses_dialogue_and_action_with_the_original_target_name(self):
        record = recorded_event()
        record["event"]["id"] = "mix"
        record["log_segments"][0]["text"] = "没有回话。"
        event = interpret_hook(split_event(record), CATALOG, replace_log=True)
        response = sample_response(event)
        self.assertEqual(response["log_output"], [{"dialogue": "对话内容", "action": "角色动作"}])
        self.assertEqual(interpret_response(event, compact_json(response))["rendered_log"][0]["text"],
                         "Ada「'对话内容'」角色动作")

    def test_two_speakers_in_one_message_keep_their_order(self):
        record = recorded_event()
        record["log_segments"][0]["text"] = "Ada「第一句」Bo「第二句」"
        event = interpret_hook(split_event(record), {**CATALOG, "bo": {"aliases": ["Bo"]}}, replace_log=True)
        prompt = json.loads(build_model_prompt(event, hook_blocks(event, "你好")))
        self.assertEqual(prompt["output_format"],
                         "Ada：你因为玩家的交谈，对他增加了心情3点。\n"
                         "请你以:'Ada「你对玩家的对话」你的动作\nBo「你对玩家的对话」你的动作'的格式进行输出")
        response = sample_response(event)
        response["log_output"] = [{"dialogue": "甲", "action": "起身"}, {"dialogue": "乙", "action": "点头"}]
        result = interpret_response(event, compact_json(response))
        self.assertEqual(result["rendered_log"][0]["text"], "Ada「'甲'」起身\nBo「'乙'」点头")
        self.assertEqual(result["rendered_log"][1]["text"], FEEDBACK)

    def test_attitude_uses_native_reaction_and_settled_changes_for_the_speaker(self):
        record = recorded_event()
        before = record["state_before"]["heroines"]["ada"]
        after = record["state_after"]["heroines"]["ada"]
        before["pc"].update(affection=20, affection_carry=819)
        after["pc"].update(affection=21, affection_carry=638)
        before["self"] = {"lust": 5, "loneliness": 10}
        after["self"] = {"lust": 8, "loneliness": 4}
        record["original_reactions"] = {"ada": "smile", "other": "angry"}
        record["emitted_cues"] = [{"kind": "reaction", "arg": "smile", "who": "ada"}]
        event = interpret_hook(split_event(record), CATALOG, replace_log=True)
        text = hook_blocks(event, "你好")["output_format"]["text"]
        self.assertEqual(text.splitlines()[:3], [
            "你对这次交谈的反应是微笑。",
            "你因为玩家的交谈，对他增加了好感度0.819点、性欲3点、心情3点。",
            "你因为玩家的交谈，对他减少了寂寞6点。",
        ])
        self.assertNotIn("愤怒", text)

    def test_talk_without_native_dialogue_uses_dialogue_only_for_active_input(self):
        record = recorded_event()
        record["log_segments"][0]["text"] = "在大家面前和Ada聊了几句。"
        for action in ("talk", "g_talk", "talk_all"):
            record["event"]["id"] = action
            for room in ("dining", "living"):
                with self.subTest(action=action, room=room):
                    record["state_before"]["pc"]["room"] = room
                    record["state_after"]["pc"]["room"] = room
                    event = interpret_hook(split_event(record), CATALOG, replace_log=True)
                    response = sample_response(event)
                    row = response["log_output"][0]
                    self.assertIn("dialogue", row)
                    text = hook_blocks(event, "你好")["output_format"]["text"]
                    self.assertIn("「你对玩家的对话」", text)
                    rendered = interpret_response(event, compact_json(response))["rendered_log"]
                    expected = "Ada「'对话内容'」角色动作"
                    self.assertEqual(rendered[0]["text"], expected)
                    self.assertEqual(rendered[1]["text"], FEEDBACK)
        record["state_before"]["pc"]["room"] = "dining"
        record["state_after"]["pc"]["room"] = "dining"
        original = interpret_hook(split_event(record), CATALOG)
        self.assertEqual(hook_blocks(original)["output_format"]["text"], "保持原作输出。")

    def test_response_requires_the_event_fields_and_number_of_lines(self):
        event = interpret_hook(split_event(recorded_event()), CATALOG, replace_log=True)
        for rows in ([], [{"action": "角色动作"}], [{"dialogue": "正文", "action": 1}],
                     [{"dialogue": " ", "action": ""}],
                     [{"dialogue": "正文", "action": "[color=red]动作[/color]"}]):
            with self.subTest(rows=rows), self.assertRaises(ValueError):
                interpret_response(event, compact_json({"log_output": rows, "system_dispatch": {}}))

    def test_response_allows_dialogue_only_and_action_only(self):
        event = interpret_hook(split_event(recorded_event()), CATALOG, replace_log=True)
        for dialogue, action, rendered in (("早上好", "", "Ada「'早上好'」"), ("", "点头。", "Ada「''」点头。")):
            with self.subTest(dialogue=dialogue, action=action):
                reply = compact_json({"log_output": [{"dialogue": dialogue, "action": action}], "system_dispatch": {}})
                self.assertEqual(interpret_response(event, reply)["rendered_log"][0]["text"], rendered)


class APIParsingTests(unittest.TestCase):
    def setUp(self):
        record = recorded_event()
        record["log_segments"][0]["text"] = 'Ada「早上好」\nBea「你好」'
        catalog = {**CATALOG, "bea": {"aliases": ["Bea"], "profile": {"name": "Bea"}}}
        self.event = interpret_hook(split_event(record), catalog, replace_log=True)
        self.client = APIClient(APISettings("http://localhost:1234/v1", model="local"))

    def test_reply_aligns_every_supported_shape_and_renders_the_original_sources(self):
        cases = (
            ('<think>思考过程</think>\n```json\n{"log_output":[{"dialogue":"先走吧"}]}\n```\n<think>未完',
             [("先走吧", ""), ("先走吧", "")]),
            ('[{"dialogue":"第一句","action":""},{"action":"挥手"},{"dialogue":"多出来的一句"}]',
             [("第一句", ""), ("多出来的一句", "挥手")]),
            ('{"dialogue":"一句补足两槽","action":null}', [("一句补足两槽", "")] * 2),
            ('Ada「先坐下」抬头。\nBea：“我去倒水。”\n『等一下』', [
                ("先坐下", "抬头。"), ("我去倒水。\n等一下", ""),
            ]),
            ('Ada「请坐」抬头。Bea『稍等』拿出杯子。', [("请坐", "抬头。"), ("稍等", "拿出杯子。")]),
            ('Ada："今天还好。\n可以慢慢来。"\n动作：微笑。\nBea：回头再聊。\n我得去帮忙。', [
                ("今天还好。 可以慢慢来。", "微笑。"), ("回头再聊。\n我得去帮忙。", ""),
            ]),
            ("我把杯子放在桌上，今天就谈到这里。", [("我把杯子放在桌上，今天就谈到这里。", "")] * 2),
            ("第一行\n第二行\n第三行", [("第一行", ""), ("第二行\n第三行", "")]),
        )
        for content, expected in cases:
            with self.subTest(content=content):
                self.client.chat = Mock(return_value=content)
                raw = self.client.reply(self.event, "prompt", ())
                self.assertEqual(json.loads(raw)["log_output"],
                                 [{"dialogue": dialogue, "action": action} for dialogue, action in expected])
                self.assertEqual(len(interpret_response(self.event, raw)["log_output"]["segments"]), 2)

    def test_any_structured_http_or_non_json_error_retries_without_response_format(self):
        for status in (400, 404, 422, 501):
            with self.subTest(status=status):
                self.client._request = Mock(side_effect=[
                    APIError("接口错误或非 JSON", status),
                    {"choices": [{"message": {"content": [{"text": "已恢复的对话"}]}}]},
                ])
                raw = self.client.reply(self.event, "prompt", ())
                first, second = [call.args[1] for call in self.client._request.call_args_list]
                self.assertIn("response_format", first)
                self.assertEqual({key: value for key, value in first.items() if key != "response_format"}, second)
                self.assertEqual(json.loads(raw)["log_output"][1]["dialogue"], "已恢复的对话")
        for status in (401, 429, 500, 503):
            with self.subTest(no_fallback=status), self.assertRaises(APIError):
                self.client._request = Mock(side_effect=APIError(f"HTTP {status}", status))
                self.client.reply(self.event, "prompt", ())

    def test_chat_usage_reports_server_counts_and_keeps_unknown_counts_unknown(self):
        on_usage = Mock()
        client = APIClient(self.client.settings, on_usage=on_usage)
        reply = {"choices": [{"message": {"content": "收到"}}]}
        client._request = Mock(side_effect=[
            {**reply, "usage": {"prompt_tokens": 2, "completion_tokens": 3, "total_tokens": 9}},
            {**reply, "usage": {"prompt_tokens": 0, "completion_tokens": 0}},
            {**reply, "usage": {"prompt_tokens": "2", "completion_tokens": True}},
            reply,
        ])
        for expected in ((2, 3, 9), (0, 0, 0), (None, None, None)):
            self.assertEqual(client.chat([]), "收到")
            usage = dict(zip(("prompt_tokens", "completion_tokens", "total_tokens"), expected))
            self.assertEqual(client.last_usage, {"role": "primary", "model": "local", **usage})
            self.assertEqual(on_usage.call_args.args[0], client.last_usage)
        self.assertEqual(client.chat([]), "收到")
        self.assertIsNone(client.last_usage)
        self.assertEqual(on_usage.call_count, 3)

    def test_json_error_and_multi_speaker_alignment_do_not_misattribute(self):
        self.client.chat = Mock(return_value='{"error": "server busy"}')
        with self.assertRaisesRegex(APIError, "server busy"):
            self.client.reply(self.event, "prompt", ())

        self.client.chat = Mock(return_value="Bea：「第二位先说」\nAda：「第一位后说」")
        raw = self.client.reply(self.event, "prompt", ())
        self.assertEqual(
            [row["dialogue"] for row in json.loads(raw)["log_output"]],
            ["第一位后说", "第二位先说"],
        )

        self.client.chat = Mock(return_value="Bea：「只有我说」")
        with self.assertRaisesRegex(APIError, "Ada"):
            self.client.reply(self.event, "prompt", ())

    def test_blank_or_failed_reply_reports_api_error(self):
        for content in ("<think>内部推理未结束", "```json\n```",
                        '{"log_output":[{"dialogue":"","action":" "}]}'):
            with self.subTest(content=content), self.assertRaisesRegex(APIError, "空回复"):
                self.client.chat = Mock(return_value=content)
                self.client.reply(self.event, "prompt", ())
        self.client.chat = Mock(side_effect=[APIError("HTTP 400", 400), APIError("超时")])
        with self.assertRaisesRegex(APIError, "超时"):
            self.client.reply(self.event, "prompt", ())

    def test_non_json_http_body_retries_through_the_real_request_decoder(self):
        result = compact_json({"choices": [{"message": {"content": "本地模型已回复。"}}]})
        opener = Mock()
        opener.open.side_effect = [BytesIO(b"<!doctype html>"), BytesIO(result.encode("utf-8"))]
        with patch("tools.llm_debug.api_client.build_opener", return_value=opener):
            reply = self.client.reply(self.event, "prompt", ())
        payloads = [json.loads(call.args[0].data) for call in opener.open.call_args_list]
        self.assertIn("response_format", payloads[0])
        self.assertNotIn("response_format", payloads[1])
        self.assertEqual(json.loads(reply)["log_output"][0]["dialogue"], "本地模型已回复。")

    def test_summary_merge_background_and_rival_accept_fences_and_labelled_text(self):
        cases = (
            (self.client.summarize_day, (2, {"reimu": "灵梦：\n我值班。", "rival": "诚：\n我搬了一箱书。"}, "摘要"),
             "<think>整理</think>\n```text\n**灵梦**：我结束了值班。\n诚：我搬了书。\n```",
             {"reimu": "我结束了值班。", "rival": "我搬了书。"}),
            (self.client.merge_long_term, ("灵梦", 2, "旧约定", "当天摘要", "合并"),
             '<think>检查</think>\n```json\n{"long_term":"旧约定和新约定"}\n```', "旧约定和新约定"),
            (self.client.enrich_background, ("收拾仓库", {"rival": {"name": "诚"}, "reimu": {"name": "灵梦"}}, "第一人称"),
             'rival：我递了一只箱子。\nreimu：我腾出书架。\n<think>未闭合',
             {"rival": "我递了一只箱子。", "reimu": "我腾出书架。"}),
            (self.client.generate_rival_persona, ({"性格": "温柔"},),
             '\n人物简介：他承包了早班。\n说话风格：语调轻缓。\n关系指引：逐步建立信任。',
             {"bio": "他承包了早班。", "speech_style": "语调轻缓。", "relationship_guide": "逐步建立信任。"}),
        )
        for method, args, reply, expected in cases:
            with self.subTest(method=method.__name__):
                self.client.chat = Mock(return_value=reply)
                self.assertEqual(method(*args), expected)

    def test_unattributed_group_summary_is_retried_with_each_actors_own_notes(self):
        self.client.chat = Mock(side_effect=["我记得这一天。", "我与玩家聊天。", "我正在值班。"])
        memory = {"reimu": "灵梦：\n只对灵梦说", "rival": "诚：\n私下值班"}
        summaries = self.client.summarize_day(1, memory, "总结")
        self.assertEqual(self.client.chat.call_count, 3)
        for call in self.client.chat.call_args_list[1:]:
            prompt = call.args[0][0]["content"]
            both = [actor for actor, notes in memory.items() if notes.splitlines()[-1] in prompt]
            self.assertEqual(len(both), 1)
            self.assertTrue(summaries[both[0]])

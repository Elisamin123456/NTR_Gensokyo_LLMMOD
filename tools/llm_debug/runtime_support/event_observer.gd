extends Node
## Observe settlement. Log replacements go to the existing display only.

const LogViewHook = preload("./log_view_hook.gd")
const SaveHook = preload("./save_hook.gd")
const APISettingsHook = preload("./api_settings_hook.gd")

var _gs: Node
var _directory := ""
var _session_id := ""
var _sequence := 0
var _previous: Dictionary = {}
var _seen_cues: Array
var _messages: Array = []
var _records: Array = []
var _scheduled := false
var _main: Node
var _view: LogViewHook
var _saves: SaveHook
var _state_object: Object
var _api_settings: APISettingsHook
var _native_commands: Array[Callable] = []
var _pending_command := {}
var _pending_target := ""
var _scene_ui: Control
var _pending_scene: Dictionary = {}
var _scene_action: Dictionary = {}
var _submitted_input := ""
var _executing := false
var _debug_hypno := false
var _language := ""
var _i18n: Script
var _rival_labels := {}

const CHARACTER_FIELDS_EN := {
	"性格类型": "Archetype", "当前性格预设": "Active Preset", "当前特殊状态": "Special Status",
	"社交": "Sociability", "贞操观念": "Chastity", "易动心程度": "Fickleness", "嫉妒心": "Jealousy",
	"积极性": "Assertiveness", "敏感度": "Sensitivity", "情绪起伏": "Mood swings", "怕寂寞": "Gets lonely",
	"性欲强度": "Libido", "修罗场反应": "Reaction to affairs", "当前时间": "Time", "当前位置": "Location",
	"好感度": "Affection", "心情": "Mood", "性欲": "Lust", "开发度": "Sensitivity training", "寂寞": "Loneliness",
	"周期": "Cycle", "真命": "Favorite", "目标": "Target", "所托之事": "Requests", "强度": "Strength", "性格": "Personality",
}
const PRESETS_EN := {"碧池": "Slut", "容易随波逐流": "Easily swayed", "专一": "Devoted", "": "Default"}

func _ready() -> void:
	print("LLM_EVENT_OBSERVER_READY")
	var setup_data := OS.get_environment("LLM_MOD_SETUP_DATA")
	if not setup_data.is_empty() and DisplayServer.get_name() == "headless":
		var setup: Script = load(get_script().resource_path.get_base_dir().path_join("native_setup.gd"))
		get_tree().quit(0 if setup.call("copy_prompt_data", setup_data) else 1)
		return
	var bridge := OS.get_environment("LLM_MOD_BRIDGE_DIR")
	for argument in OS.get_cmdline_user_args():
		if argument.begins_with("--autoplay="):
			bridge = argument.trim_prefix("--autoplay=")
			break
	if bridge.is_empty():
		return
	var save_mode := OS.get_environment("LLM_MOD_SAVE_MODE")
	var save_dir_override := OS.get_environment("LLM_MOD_SAVE_DIR")
	if not save_mode.is_empty() or not save_dir_override.is_empty():
		var setup: Script = load(get_script().resource_path.get_base_dir().path_join("native_setup.gd"))
		if not setup.call("configure_save_mode", save_mode, save_dir_override):
			get_tree().quit(1)
			return
	if ResourceLoader.exists("res://scripts/i18n.gd"):
		_i18n = load("res://scripts/i18n.gd")
	_language = _current_language()
	_directory = bridge.path_join("events")
	DirAccess.make_dir_recursive_absolute(_directory)
	_session_id = "%d-%d" % [Time.get_unix_time_from_system(), OS.get_process_id()]
	_gs = get_node("/root/GameState")
	_debug_hypno = OS.get_environment("LLM_MOD_DEBUG_HYPNO") == "1"
	_apply_debug_hypno()
	_view = LogViewHook.new(_gs, _directory, _language)
	_saves = SaveHook.new(_gs, _hint_loaded_slot, _capture_native_save)
	_api_settings = APISettingsHook.new(_directory, func(): return _describe_characters().get("rival", {}), _language)
	_state_object = _gs.get("state")
	process_priority = 100
	RenderingServer.frame_pre_draw.connect(_paint_log)
	_previous = _snapshot()
	_seen_cues = _gs.get("last_cues")
	_gs.connect("state_changed", _on_state_changed)
	_gs.connect("message_added", _on_message)
	_gs.connect("cue", _on_cue)
	_gs.connect("game_over", _on_game_over)
	get_tree().root.child_entered_tree.connect(_on_root_child)
	get_tree().node_added.connect(_on_scene_node_added)
	_attach_main.call_deferred()
	_publish_ready.call_deferred(_previous)
	var fixture := OS.get_environment("LLM_MOD_VERIFY_LOG")
	if not fixture.is_empty() and DisplayServer.get_name() == "headless":
		var script: Script = load(fixture)
		add_child(script.new())

func _current_language() -> String:
	for path in ["/root/I18n", "/root/Options"]:
		var node := get_node_or_null(path)
		if node == null:
			continue
		for property in ["language", "current_language", "locale", "lang"]:
			var value = node.call(property) if node.has_method(property) else node.get(property)
			if value is String and not value.strip_edges().is_empty():
				return _normalize_language(value)
	if _i18n != null and _i18n.has_method("language"):
		var value = _i18n.call("language")
		if value is String and not value.strip_edges().is_empty():
			return _normalize_language(value)
	if FileAccess.file_exists("user://options.json"):
		var saved = JSON.parse_string(FileAccess.get_file_as_string("user://options.json"))
		if saved is Dictionary:
			return _normalize_language(str(saved.get("language", "")))
	return "zh_CN"

func _normalize_language(value: String) -> String:
	return "en" if value.strip_edges().to_lower().replace("-", "_").get_slice("_", 0) == "en" else "zh_CN"

func _sync_language() -> void:
	var locale := _current_language()
	if locale == _language:
		return
	_language = locale
	_view.set_language(locale)
	_api_settings.set_language(locale)
	_write_json("latest_state.json", {"session_id": _session_id, "language": locale, "state": _snapshot()})
	var ready_path := _directory.path_join("observer_ready.json")
	if FileAccess.file_exists(ready_path):
		var ready_record = JSON.parse_string(FileAccess.get_file_as_string(ready_path))
		if ready_record is Dictionary and ready_record.get("session_id") == _session_id:
			ready_record["language"] = locale
			_write_json("observer_ready.json", ready_record)

func _publish_ready(opening: Dictionary) -> void:
	# The main scene applies language and options after the autoload enters.
	_sync_language()
	if _sequence == 0:
		_previous = _snapshot()
		opening = _previous
		_write_json("latest_state.json", {"session_id": _session_id, "language": _language, "state": opening})
	_write_json("observer_ready.json", {
		"schema_version": 2, "session_id": _session_id, "language": _current_language(),
		"mode": "observe_only", "log_view_hook": true, "capture_layer": "GameState_transaction_and_signals",
		"signals": ["state_changed", "message_added", "cue", "game_over"],
		"baseline": opening,
		"limitations": ["internal_unsignalled_subevents", "exact_dialogue_entry_and_tags"]
	})

func _snapshot() -> Dictionary:
	var state: Object = _gs.get("state")
	var snapshot: Dictionary = state.call("to_dict")
	return snapshot.duplicate(true)

func _paint_log() -> void:
	_view.paint()

func _process(_delta: float) -> void:
	if _directory.is_empty():
		return
	if not _records.is_empty():
		_flush()
	_sync_language()
	_api_settings.poll()
	_append_control(_saves.poll(false))
	_append_control(_view.tick(_before_reply))
	var path := _directory.path_join("snapshot_request.json")
	if FileAccess.file_exists(path):
		var request: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(path))
		DirAccess.remove_absolute(path)
		var scene := get_tree().current_scene
		var title := scene.get_node_or_null("Title") if scene != null else null
		_write_json("snapshot_response.json", {
			"session_id": _session_id, "request_id": request["request_id"],
			"state": _snapshot(), "original_log": _gs.get("log").duplicate(true),
			"log_view": _view.snapshot(),
			"title_visible": title is CanvasItem and title.is_visible_in_tree()
		})

func _on_root_child(_node: Node) -> void:
	_attach_main.call_deferred()

func _attach_main() -> void:
	var scene := get_tree().current_scene
	if scene == null or scene == _main:
		return
	_main = scene
	_saves.attach_menu(scene.get("save_menu"))
	_api_settings.attach(scene.get("options_menu"))
	var command_bar: Object = scene.get("command_bar")
	_native_commands.clear()
	_pending_command.clear()
	_pending_scene.clear()
	if command_bar != null:
		for connection in command_bar.get_signal_connection_list("command_pressed"):
			if connection.callable.get_object() == scene:
				_native_commands.append(connection.callable)
				command_bar.disconnect("command_pressed", connection.callable)
		command_bar.connect("command_pressed", _on_command_pressed)
		var overlay: Object = scene.get("log_overlay")
		if overlay != null:
			_view.attach(overlay, command_bar, _submit_command, _regenerate_reply)
			_scene_ui = scene.get("sex_scene")
			if is_instance_valid(_scene_ui):
				_view.attach_scene(_scene_ui)
				for button in _scene_ui.find_children("*", "Button", true, false):
					_wrap_scene_button(button)

func _on_scene_node_added(node: Node) -> void:
	if node is Button and is_instance_valid(_scene_ui) and _scene_ui.is_ancestor_of(node):
		_wrap_scene_button.call_deferred(node)

func _wrap_scene_button(button: Button) -> void:
	if not is_instance_valid(button) or not button.has_meta("id") or button.has_meta("llm_scene_button"):
		return
	var actions: Node = _scene_ui.get("_buttons")
	var prompts: Node = _scene_ui.get("_prompt_buttons")
	if not actions.is_ancestor_of(button) and not prompts.is_ancestor_of(button):
		return
	var callbacks: Array[Callable] = []
	for connection in button.get_signal_connection_list("pressed"):
		callbacks.append(connection.callable)
	if callbacks.is_empty():
		return
	for callback in callbacks:
		button.disconnect("pressed", callback)
	button.set_meta("llm_scene_button", true)
	button.pressed.connect(_on_scene_pressed.bind(button, callbacks))

func _on_scene_pressed(button: Button, callbacks: Array[Callable]) -> void:
	var state: Object = _gs.get("state")
	var scene: Dictionary = state.get("scene")
	var choice := {"id": str(button.get_meta("id")), "label": str(button.text), "target": str(scene.get("id", ""))}
	if _view.enabled and _view.scene_active():
		_pending_command.clear()
		_pending_scene = {"button": button, "callbacks": callbacks, "choice": choice}
		_view.arm()
	else:
		_execute_scene_action(choice, callbacks, "")

func _execute_scene_action(choice: Dictionary, callbacks: Array[Callable], text: String) -> void:
	_view.start_scene_action()
	_scene_action = choice
	_submitted_input = text
	_executing = true
	for callback in callbacks:
		callback.call()
	_executing = false
	if not _scene_action.is_empty() and not _submitted_input.is_empty():
		_queue_record(_scene_event(), [], _snapshot())
	_scene_action = {}

func _scene_event() -> Dictionary:
	return {"kind": "scene_act", "id": _scene_action.id, "entity_id": _scene_action.target}

func _regenerate_reply(request: Dictionary) -> void:
	if not _records.is_empty():
		_flush()
	_append_control([request])

func _on_command_pressed(command: Dictionary) -> void:
	_pending_scene.clear()
	var target := str(_main.get("target"))
	if _view.enabled and is_instance_valid(_view.entry):
		_pending_command = command.duplicate(true)
		_pending_target = target
		_view.arm()
	else:
		_execute_command(command, target, "")

func _submit_command(text: String) -> void:
	if not _pending_scene.is_empty():
		var chosen := _pending_scene
		_pending_scene = {}
		_view.disarm()
		var button = chosen.button
		var scene: Dictionary = _gs.get("state").get("scene")
		if (is_instance_valid(button) and button.is_visible_in_tree() and not button.disabled
				and _view.scene_active() and str(scene.get("id", "")) == chosen.choice.target):
			_execute_scene_action(chosen.choice, chosen.callbacks, text)
		return
	if _pending_command.is_empty():
		return
	var command := _pending_command
	_pending_command = {}
	_view.disarm()
	if str(_main.get("target")) == _pending_target:
		_execute_command(command, _pending_target, text)

func _execute_command(command: Dictionary, target: String, text: String) -> void:
	var action := str(command.get("id", ""))
	var previous_count := _records.size()
	_submitted_input = text
	_executing = true
	for callback in _native_commands:
		callback.call(command)
	_executing = false
	var record: Dictionary = _records[-1] if _records.size() > previous_count else {}
	var event: Dictionary = record.get("event", {})
	if not _submitted_input.is_empty():
		# Some rejected actions print only a notice, or have no native output at all.
		_queue_record({"kind": "command", "id": action, "entity_id": target}, [], _snapshot())
		record = _records[-1]
	elif event.get("kind") != "command" or event.get("id") != action:
		return
	record["action_parameters"] = {
		"command": command.duplicate(true), "target": target,
		"source": "CommandBar.command_pressed"
	}
	_view.paint()

func _on_message(text: String) -> void:
	var row := _view.track_message(text)
	if text.begins_with("[color=violet]（デバッグ）"):
		return
	_messages.append(row)
	_schedule_flush()

func _on_state_changed() -> void:
	var source_cues: Array = _gs.get("last_cues")
	var cues: Array = []
	if not is_same(source_cues, _seen_cues):
		cues = source_cues.duplicate(true)
		_seen_cues = source_cues
	var after := _snapshot()
	var current: Object = _gs.get("state")
	if current != _state_object:
		_state_object = current
		_apply_debug_hypno()
		after = _snapshot()
		_previous = after
		_messages = []
		_pending_command.clear()
		_pending_scene.clear()
		_view.disarm()
		_records.append({"record_type": "restore", "state": after,
			"candidates": _saves.candidates(after, _gs.get("log"))})
		_schedule_flush()
		return
	if after == _previous and cues.is_empty():
		return
	if not _executing and (not _pending_command.is_empty() or not _pending_scene.is_empty()):
		_pending_command.clear()
		_pending_scene.clear()
		_view.disarm()
	var event := {"kind": "state_changed", "id": "", "entity_id": ""}
	for kind in ["command", "scene_act", "move", "next", "prompt"]:
		for cue in cues:
			if str(cue.get("kind", "")) == kind:
				event = {"kind": kind, "id": str(cue.get("arg", "")), "entity_id": str(cue.get("who", ""))}
				break
		if event.kind != "state_changed":
			break
	if not _scene_action.is_empty():
		event = _scene_event()
	elif event.kind == "scene_act":
		_view.start_scene_action()
	_queue_record(event, cues, after)

func _new_scene_lines(before: Dictionary, after: Dictionary) -> Array:
	var previous: Array = before.get("scene", {}).get("texts", [])
	var current: Array = after.get("scene", {}).get("texts", [])
	for count in range(mini(previous.size(), current.size()), 0, -1):
		if previous.slice(-count) == current.slice(0, count):
			return current.slice(count)
	return current

func _queue_record(event: Dictionary, cues: Array, after: Dictionary) -> void:
	_sequence += 1
	var event_id := "%s:%d" % [_session_id, _sequence]
	var logs: Array = []
	var refused: Dictionary = _gs.get("refused_lines")
	for index in _messages.size():
		var row: Dictionary = _messages[index]
		var message: String = row.original
		var segment := {"source_log_id": "%s:%d" % [event_id, index], "text": message}
		row["source_log_id"] = segment.source_log_id
		if refused.has(message):
			segment["refused"] = true
		logs.append(segment)
	var in_scene: bool = event.kind == "scene_act" and not after.get("scene", {}).is_empty()
	if in_scene:
		var scene_lines := _new_scene_lines(_previous, after)
		if not scene_lines.is_empty():
			logs.clear()
			for message in scene_lines:
				if message is String:
					var segment := {"source_log_id": "%s:scene:%d" % [event_id, logs.size()], "text": message}
					if refused.has(message):
						segment["refused"] = true
					logs.append(segment)
	var record := {
		"schema_version": 2, "session_id": _session_id, "language": _current_language(), "event_id": event_id,
		"action_id": event_id, "parent_event_id": null,
		"sequence": _sequence, "captured_at_msec": Time.get_ticks_msec(),
		"capture_layer": "GameState_transaction_and_signals",
		"before_semantics": "previous_observed_boundary", "event": event,
		"action_parameters": {}, "log_segments": logs, "cues": cues,
		"emitted_cues": [], "state_before": _previous, "state_after": after,
		"original_reactions": _gs.get("reaction").duplicate(true),
		"original_ui_param_deltas": _gs.get("param_deltas").duplicate(true)
	}
	record["character_context"] = _describe_characters()
	if in_scene:
		record["log_surface"] = "scene"
	if event.kind == "scene_act" and not _scene_action.is_empty():
		record["action_parameters"] = {"command": _scene_action, "target": _scene_action.target, "source": "SexScene"}
		_scene_action = {}
	var input := _submitted_input
	if not input.is_empty() and _view.hold(record):
		record["player_input"] = input
		record["replace_requested"] = true
	_submitted_input = ""
	_records.append(record)
	_messages = []
	_previous = after
	_schedule_flush()

func _describe_characters() -> Dictionary:
	var state: Object = _gs.get("state")
	if not state.has_method("heroine_ids"):
		return {}
	var status: Script = load("res://scripts/status_text.gd")
	var traits: Script = load("res://scripts/traits.gd")
	var clock: Script = load("res://scripts/clock.gd")
	var rival: Script = load("res://scripts/rival.gd")
	var locale := _current_language()
	var english := locale == "en"
	var rival_labels := _rival_terms(locale)
	var time: String = clock.call("slot_label", state, state.get("slot"))
	var result := {}
	for id in state.call("heroine_ids"):
		var definition: Dictionary = state.call("def", id)
		var h_data: Dictionary = state.get("heroines").get(id, {}) if state.get("heroines") is Dictionary else {}
		var h_traits: Dictionary = h_data.get("traits", {}) if h_data is Dictionary else {}
		var h_self: Dictionary = h_data.get("self", {}) if h_data is Dictionary else {}
		var row := {"性格类型": definition.get("archetype", "")}
		var preset_name := _infer_trait_preset(h_traits)
		if english or not preset_name.is_empty():
			row["当前性格预设"] = PRESETS_EN[preset_name] if english else preset_name
		if english:
			row.erase("性格类型")
		for pair in [["社交", "sociability"], ["贞操观念", "chastity"], ["易动心程度", "fickleness"],
				["嫉妒心", "jealousy"], ["积极性", "initiative"], ["敏感度", "sensitivity"],
				["情绪起伏", "mood_swing"], ["怕寂寞", "loneliness"], ["性欲强度", "libido"],
				["修罗场反应", "drama"]]:
			row[pair[0]] = traits.call("label", state, id, pair[1])
		row["当前时间"] = time
		row["当前位置"] = state.call("room_name", state.call("room_of", id))
		for pair in [["好感度", "affection"], ["心情", "mood"], ["性欲", "lust"],
				["开发度", "pleasure"], ["寂寞", "loneliness"]]:
			var value: String = status.call("level_text", state, id, pair[1])
			if english:
				var opening := value.rfind("(")
				row[pair[0]] = value.substr(opening + 1).trim_suffix(")") if opening >= 0 else value
			else:
				row[pair[0]] = value.get_slice("（", 1).trim_suffix("）")
		row["周期"] = status.call("cycle_text", state, id)
		var live_flags: Array[String] = []
		if h_self.get("hypno", false):
			live_flags.append("Hypnotized (obedient and unable to resist)" if english else "催眠中（言听计从，无法违抗）")
		var suggestions = h_self.get("suggestions", [])
		if suggestions is Array and not suggestions.is_empty():
			var prefix := "Implanted suggestions: " if english else "已植入暗示："
			var separator := ", " if english else "、"
			live_flags.append(prefix + separator.join(suggestions.map(func(s): return str(s))))
		if int(h_self.get("drunk", 0)) > 0:
			live_flags.append("Drunk (more talkative and easily swayed)" if english else "醉酒中（口风变松、容易随波逐流）")
		var today := int(state.get("day"))
		if int(h_self.get("pushed_day", 0)) == today or int(h_self.get("shaken_day", 0)) == today:
			live_flags.append("Emotionally unsettled today (easily swayed)" if english else "今日情绪动摇（容易随波逐流）")
		var clothing := str(h_self.get("clothing", "normal"))
		if clothing == "underwear":
			live_flags.append("Wearing underwear only" if english else "当前衣着：只穿内衣")
		elif clothing == "nude":
			live_flags.append("Nude" if english else "当前衣着：赤身裸体")
		if not live_flags.is_empty():
			row["当前特殊状态"] = ("; " if english else "；").join(live_flags)
		result[id] = row
	var actor: Dictionary = state.get("rival")
	var requests: Array[String] = []
	for pair in [["steer", "接近"], ["hands_off", "远离"]]:
		var task: Dictionary = actor.get(pair[0], {})
		if task.get("days", 0) > 0 and not str(task.get("id", "")).is_empty():
			var request: String = ("Approach " if pair[0] == "steer" else "Stay away from ") if english else pair[1]
			requests.append(request + str(state.call("name_of", task.id)))
	var personality: String = rival.call("personality", state).get("label", "")
	var power: String = rival.call("power_def", state).get("label", "")
	result["rival"] = {"真命": _role_name(state, actor.get("favorite", ""), english),
		"目标": _role_name(state, actor.get("target", ""), english), "所托之事": (", " if english else "、").join(requests) if not requests.is_empty() else ("None" if english else "无"),
		"性欲": str(state.call("status_level", "lust", actor.get("lust", 0))),
		"强度": rival_labels.get(power, power), "性格": rival_labels.get(personality, personality)}
	if english:
		for id in result:
			var row: Dictionary = result[id]
			var translated := {}
			for key in row:
				translated[CHARACTER_FIELDS_EN.get(key, key)] = row[key]
			result[id] = translated
	return result

func _rival_terms(locale: String) -> Dictionary:
	if not _rival_labels.has(locale):
		var path := "res://data/i18n/%s/rival.json" % locale
		var loaded = JSON.parse_string(FileAccess.get_file_as_string(path)) if FileAccess.file_exists(path) else null
		if not loaded is Dictionary and locale == "en":
			loaded = _rival_terms("zh_CN")
		_rival_labels[locale] = loaded if loaded is Dictionary else {}
	return _rival_labels[locale]

func _role_name(state: Object, id: String, english: bool) -> String:
	return state.call("name_of", id) if not id.is_empty() else ("None" if english else "无")

func _apply_debug_hypno() -> void:
	if not _debug_hypno or _gs == null:
		return
	var state: Object = _gs.get("state")
	if state == null:
		return
	var flags = state.get("flags")
	if flags is Dictionary and not flags.get("hypno_unlocked", false):
		flags["hypno_unlocked"] = true

func _infer_trait_preset(h_traits: Dictionary) -> String:
	if h_traits.is_empty():
		return ""
	var chastity := str(h_traits.get("chastity", ""))
	var fickle := str(h_traits.get("fickleness", ""))
	var initiative := str(h_traits.get("initiative", ""))
	var jealousy := str(h_traits.get("jealousy", ""))
	var libido := str(h_traits.get("libido", ""))
	var loneliness := str(h_traits.get("loneliness", ""))
	if chastity == "loose" and (initiative == "aggressive" or libido == "insatiable" or jealousy == "indifferent"):
		return "碧池"
	if fickle in ["easy", "fickle"] and loneliness in ["lonely", "needy"] and chastity in ["moody", "loose"]:
		return "容易随波逐流"
	if fickle == "devoted" and chastity in ["lover_only", "cautious"] and jealousy in ["jealous", "possessive"]:
		return "专一"
	return ""

func _on_cue(kind: String, arg: String, who: String) -> void:
	if not _records.is_empty():
		_records[-1].emitted_cues.append({"kind": kind, "arg": arg, "who": who})

func _on_game_over() -> void:
	var state := _snapshot()
	_view.close_day(int(state.get("day", 0)))
	_queue_record({"kind": "game_over", "id": "", "entity_id": ""}, [], state)

func _schedule_flush() -> void:
	if not _scheduled:
		_scheduled = true
		_flush.call_deferred()

func _hint_loaded_slot(slot: String) -> void:
	for index in range(_records.size() - 1, -1, -1):
		if _records[index].get("record_type") == "restore":
			_records[index]["slot_hint"] = slot
			return

func _capture_native_save(slot: String) -> void:
	if not _records.is_empty():
		_flush(slot)
		return
	# A save-status message is not the next gameplay event for a typed draft.
	_messages.clear()
	_append_control(_saves.poll(true, slot))

func _before_reply() -> void:
	# Coarse save-file timestamps must not order a preceding quick/auto save after this reply.
	_append_control(_saves.poll(true, "", true))

func _append_control(records: Array) -> void:
	if records.is_empty():
		return
	var path := _directory.path_join("events.jsonl")
	var mode := FileAccess.READ_WRITE if FileAccess.file_exists(path) else FileAccess.WRITE_READ
	var file := FileAccess.open(path, mode)
	file.seek_end()
	for record in records:
		if not record.has("language"):
			record["language"] = _current_language()
		file.store_line(JSON.stringify(record))
	file.close()

func _flush(save_slot: String = "") -> void:
	if not _messages.is_empty() and save_slot.is_empty():
		_queue_record({"kind": "notice", "id": "", "entity_id": ""}, [], _snapshot())
	_scheduled = false
	_messages = []
	if _records.is_empty():
		return
	for record in _records:
		if record.get("record_type") == "restore":
			var candidates: Array = record.candidates
			if record.has("slot_hint"):
				candidates = candidates.filter(func(item): return item.slot == record.slot_hint)
			record["key"] = candidates[0].key if candidates.size() == 1 else ""
			record.erase("candidates")
	var latest: Dictionary = _records[-1]
	if latest.has("event_id"):
		_write_json("latest_event.json", latest)
		_write_json("latest_state.json", {"session_id": _session_id, "event_id": latest.event_id, "language": latest.language, "state": latest.state_after})
	else:
		_write_json("latest_event.json", {})
		_write_json("latest_state.json", {"session_id": _session_id, "language": _current_language(), "state": latest.state})
	_append_control(_records)
	_records = []
	_append_control(_saves.poll(true, save_slot))

func _write_json(name: String, value: Dictionary) -> void:
	var path := _directory.path_join(name)
	var file := FileAccess.open(path + ".tmp", FileAccess.WRITE)
	file.store_string(JSON.stringify(value))
	file.close()
	DirAccess.rename_absolute(path + ".tmp", path)

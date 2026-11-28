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
var _submitted_input := ""
var _executing := false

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
	if not save_mode.is_empty():
		var setup: Script = load(get_script().resource_path.get_base_dir().path_join("native_setup.gd"))
		if not setup.call("configure_save_mode", save_mode):
			get_tree().quit(1)
			return
	_directory = bridge.path_join("events")
	DirAccess.make_dir_recursive_absolute(_directory)
	_session_id = "%d-%d" % [Time.get_unix_time_from_system(), OS.get_process_id()]
	_gs = get_node("/root/GameState")
	_view = LogViewHook.new(_gs, _directory)
	_saves = SaveHook.new(_gs, _hint_loaded_slot, _capture_native_save)
	_api_settings = APISettingsHook.new(_directory)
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
	_attach_main.call_deferred()
	_publish_ready.call_deferred(_previous)
	var fixture := OS.get_environment("LLM_MOD_VERIFY_LOG")
	if not fixture.is_empty() and DisplayServer.get_name() == "headless":
		var script: Script = load(fixture)
		add_child(script.new())

func _publish_ready(opening: Dictionary) -> void:
	# The main scene applies language and options after the autoload enters.
	if _sequence == 0:
		_previous = _snapshot()
		opening = _previous
		_write_json("latest_state.json", {"session_id": _session_id, "state": opening})
	_write_json("observer_ready.json", {
		"schema_version": 2, "session_id": _session_id,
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
	if command_bar != null:
		for connection in command_bar.get_signal_connection_list("command_pressed"):
			if connection.callable.get_object() == scene:
				_native_commands.append(connection.callable)
				command_bar.disconnect("command_pressed", connection.callable)
		command_bar.connect("command_pressed", _on_command_pressed)
		var overlay: Object = scene.get("log_overlay")
		if overlay != null:
			_view.attach(overlay, command_bar, _submit_command, _regenerate_reply)

func _regenerate_reply(request: Dictionary) -> void:
	if not _records.is_empty():
		_flush()
	_append_control([request])

func _on_command_pressed(command: Dictionary) -> void:
	var target := str(_main.get("target"))
	if _view.enabled and is_instance_valid(_view.entry):
		_pending_command = command.duplicate(true)
		_pending_target = target
		_view.arm()
	else:
		_execute_command(command, target, "")

func _submit_command(text: String) -> void:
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
		_previous = after
		_messages = []
		_pending_command.clear()
		_view.disarm()
		_records.append({"record_type": "restore", "state": after,
			"candidates": _saves.candidates(after, _gs.get("log"))})
		_schedule_flush()
		return
	if after == _previous and cues.is_empty():
		return
	if not _executing and not _pending_command.is_empty():
		_pending_command.clear()
		_view.disarm()
	var event := {"kind": "state_changed", "id": "", "entity_id": ""}
	for kind in ["command", "scene_act", "move", "next", "prompt"]:
		for cue in cues:
			if str(cue.get("kind", "")) == kind:
				event = {"kind": kind, "id": str(cue.get("arg", "")), "entity_id": str(cue.get("who", ""))}
				break
		if event.kind != "state_changed":
			break
	_queue_record(event, cues, after)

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
	var record := {
		"schema_version": 2, "session_id": _session_id, "event_id": event_id,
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
	var rival_labels: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://data/i18n/zh_CN/rival.json"))
	var time: String = clock.call("slot_label", state, state.get("slot"))
	var result := {}
	for id in state.call("heroine_ids"):
		var definition: Dictionary = state.call("def", id)
		var row := {"性格类型": definition.get("archetype", "")}
		for pair in [["社交", "sociability"], ["贞操观念", "chastity"], ["易动心程度", "fickleness"],
				["嫉妒心", "jealousy"], ["积极性", "initiative"], ["怕寂寞", "loneliness"],
				["情绪起伏", "mood_swing"], ["修罗场反应", "drama"]]:
			row[pair[0]] = traits.call("label", state, id, pair[1])
		row["当前时间"] = time
		row["当前位置"] = state.call("room_name", state.call("room_of", id))
		for pair in [["好感度", "affection"], ["心情", "mood"], ["性欲", "lust"],
				["开发度", "pleasure"], ["寂寞", "loneliness"]]:
			var value: String = status.call("level_text", state, id, pair[1])
			row[pair[0]] = value.get_slice("（", 1).trim_suffix("）")
		row["周期"] = status.call("cycle_text", state, id)
		result[id] = row
	var actor: Dictionary = state.get("rival")
	var requests: Array[String] = []
	for pair in [["steer", "接近"], ["hands_off", "远离"]]:
		var task: Dictionary = actor.get(pair[0], {})
		if task.get("days", 0) > 0 and not str(task.get("id", "")).is_empty():
			requests.append(pair[1] + str(state.call("name_of", task.id)))
	var personality: String = rival.call("personality", state).get("label", "")
	var power: String = rival.call("power_def", state).get("label", "")
	result["rival"] = {"真命": _role_name(state, actor.get("favorite", "")),
		"目标": _role_name(state, actor.get("target", "")), "所托之事": "、".join(requests) if not requests.is_empty() else "无",
		"性欲": str(state.call("status_level", "lust", actor.get("lust", 0))),
		"强度": rival_labels.get(power, power), "性格": rival_labels.get(personality, personality)}
	return result

func _role_name(state: Object, id: String) -> String:
	return state.call("name_of", id) if not id.is_empty() else "无"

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
		file.store_line(JSON.stringify(record))
	file.close()

func _flush(save_slot: String = "") -> void:
	if _records.is_empty() and not _messages.is_empty() and save_slot.is_empty():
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
	_append_control(_records)
	var latest: Dictionary = _records[-1]
	_records = []
	if latest.has("event_id"):
		_write_json("latest_event.json", latest)
		_write_json("latest_state.json", {"session_id": _session_id, "event_id": latest.event_id, "state": latest.state_after})
	else:
		_write_json("latest_event.json", {})
		_write_json("latest_state.json", {"session_id": _session_id, "state": latest.state})
	_append_control(_saves.poll(true, save_slot))

func _write_json(name: String, value: Dictionary) -> void:
	var path := _directory.path_join(name)
	var file := FileAccess.open(path + ".tmp", FileAccess.WRITE)
	file.store_string(JSON.stringify(value))
	file.close()
	DirAccess.rename_absolute(path + ".tmp", path)

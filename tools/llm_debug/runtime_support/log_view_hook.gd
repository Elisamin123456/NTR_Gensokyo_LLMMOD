extends RefCounted
## Project held/replaced messages onto the existing LogOverlay label.

const WAIT_MSEC := 5000
const API_WAIT_MSEC := 90000
const EMPTY_TOKEN_TEXT := "本次行动：-- | 累计总消耗：0 tokens"

const ENGLISH := {
	"重新生成": "Regenerate",
	"重新生成最近一次对话的回复": "Regenerate the latest reply",
	"先点击指令，再输入对话": "Choose an action before entering dialogue",
	"输入对话，按回车或点击 exe 发送": "Enter dialogue, then press Enter or click Send",
	"LLM 回复失败：": "LLM reply failed: ",
	"回复格式无效": "Invalid reply format",
	"等待回复超时": "Timed out waiting for the reply",
	"回复无法应用到当前日志": "The reply could not be applied to the current log",
	"exe": "Send"
}

var _language := "zh_CN"
var _error_message := ""
var enabled := false
var _call_api := false
var entry: TextEdit
var send_button: Button
var input_row: HBoxContainer
var regenerate_button: Button
var _reply_error: Label
var _submit: Callable
var _regenerate: Callable
var _gs: Node
var _directory: String
var _overlay: Control
var _label: RichTextLabel
var _command_bar: Control
var _token_bar: CenterContainer
var _token_label: Label
var _scene: Control
var _scene_commands: Control
var _scene_log: RichTextLabel
var _scene_reply: RichTextLabel
var _scene_log_color: Color
var _scene_layout := false
var _scene_generation := 0
var _name_style: Script
var _terms: Script
var _wrap: Script
var _refused_color: Color
var _collapsed_lines: int
var _source: Array
var _state: Object
var _rows: Array = []
var _front: Array = []
var _waiting: Dictionary = {}
var _latest_turn := {}
var _closed_day := 0
var _last_text := ""
var _painted := false
var _dirty := true
var _expanded := false

func _init(gs: Node, directory: String, language: String = "zh_CN") -> void:
	_language = language
	_gs = gs
	_directory = directory
	_sync_source()

func _tr(key: String) -> String:
	return ENGLISH.get(key, key) if _language == "en" else key

func set_language(language: String) -> void:
	if _language == language:
		return
	_language = language
	_refresh_labels()
	_update_token_bar()

func _refresh_labels() -> void:
	if is_instance_valid(regenerate_button):
		regenerate_button.text = _tr("重新生成")
		regenerate_button.tooltip_text = _tr("重新生成最近一次对话的回复")
	if is_instance_valid(send_button):
		send_button.text = _tr("exe")
	if is_instance_valid(entry):
		entry.placeholder_text = _tr("输入对话，按回车或点击 exe 发送" if entry.editable else "先点击指令，再输入对话")
	_show_reply_error(_error_message)

func _update_token_bar() -> void:
	if not is_instance_valid(_token_bar):
		var viewport := _gs.get_viewport()
		if viewport == null or not enabled:
			return
		var layer := CanvasLayer.new()
		layer.name = "LLMTokenLayer"
		layer.layer = 20
		viewport.add_child(layer)
		_token_bar = CenterContainer.new()
		_token_bar.name = "LLMTokenBar"
		_token_bar.mouse_filter = Control.MOUSE_FILTER_IGNORE
		layer.add_child(_token_bar)
		_token_bar.set_anchors_and_offsets_preset(Control.PRESET_BOTTOM_WIDE)
		_token_bar.offset_bottom = -4
		_token_bar.grow_vertical = Control.GROW_DIRECTION_BEGIN
		var panel := PanelContainer.new()
		panel.mouse_filter = Control.MOUSE_FILTER_IGNORE
		var style := StyleBoxFlat.new()
		style.bg_color = Color(0.06, 0.06, 0.08, 0.76)
		style.set_corner_radius_all(12)
		style.content_margin_left = 10
		style.content_margin_right = 10
		style.content_margin_top = 2
		style.content_margin_bottom = 2
		panel.add_theme_stylebox_override("panel", style)
		_token_bar.add_child(panel)
		_token_label = Label.new()
		_token_label.mouse_filter = Control.MOUSE_FILTER_IGNORE
		_token_label.horizontal_alignment = HORIZONTAL_ALIGNMENT_CENTER
		_token_label.add_theme_font_size_override("font_size", 14)
		_token_label.text = EMPTY_TOKEN_TEXT
		panel.add_child(_token_label)
	_token_bar.visible = enabled
	if not enabled:
		return
	var path := _directory.path_join("token_usage.json")
	var usage = JSON.parse_string(FileAccess.get_file_as_string(path)) if FileAccess.file_exists(path) else null
	if _language == "en":
		var tokens: Dictionary = usage if usage is Dictionary else {}
		var amount = tokens.get("last_action_tokens")
		var action := str(int(amount)) if amount is float or amount is int else "--"
		_token_label.text = "Last action: %s tokens  |  Total: %d tokens (Primary: %d / Secondary: %d)" % [
			action, int(tokens.get("total_tokens", 0)), int(tokens.get("primary_tokens", 0)), int(tokens.get("secondary_tokens", 0))]
		return
	_token_label.text = EMPTY_TOKEN_TEXT
	if usage is Dictionary and (usage.get("total_tokens") is float or usage.get("total_tokens") is int):
		var amount = usage.get("last_action_tokens")
		var action := "%d tokens" % int(amount) if amount is float or amount is int else "--"
		_token_label.text = "本次行动：%s | 累计总消耗：%d tokens" % [action, int(usage.total_tokens)]

func attach(overlay: Control, command_bar: Control, submit: Callable, regenerate: Callable) -> void:
	_overlay = overlay
	_command_bar = command_bar
	_label = overlay.get("_text")
	_name_style = load("res://scripts/ui/name_style.gd")
	_terms = load("res://scripts/ui/term_links.gd")
	_wrap = load("res://scripts/ui/ja_wrap.gd")
	_refused_color = load("res://scripts/ui/ui_theme.gd").get_script_constant_map()["REFUSED"]
	_collapsed_lines = overlay.get_script().get_script_constant_map()["COLLAPSED_LINES"]
	_submit = submit
	_regenerate = regenerate
	regenerate_button = Button.new()
	regenerate_button.name = "LLMRegenerate"
	regenerate_button.text = "重新生成"
	regenerate_button.tooltip_text = "重新生成最近一次对话的回复"
	regenerate_button.size_flags_horizontal = Control.SIZE_SHRINK_END
	regenerate_button.disabled = true
	regenerate_button.hide()
	regenerate_button.pressed.connect(_retry_reply)
	var log_column := _label.get_parent()
	log_column.add_child(regenerate_button)
	log_column.move_child(regenerate_button, _label.get_index() + 1)
	_reply_error = Label.new()
	_reply_error.name = "LLMReplyError"
	_reply_error.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	_reply_error.hide()
	log_column.add_child(_reply_error)
	log_column.move_child(_reply_error, regenerate_button.get_index() + 1)
	input_row = HBoxContainer.new()
	input_row.name = "LLMDialogueComposer"
	entry = TextEdit.new()
	entry.name = "LLMLogInput"
	entry.placeholder_text = _tr("先点击指令，再输入对话")
	entry.editable = false
	entry.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	entry.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	entry.add_theme_font_size_override("font_size", 15)
	entry.gui_input.connect(_input_key)
	entry.text_changed.connect(_fit_input.call_deferred)
	entry.resized.connect(_fit_input.call_deferred)
	input_row.add_child(entry)
	send_button = Button.new()
	send_button.name = "LLMSend"
	send_button.text = "exe"
	send_button.disabled = true
	send_button.size_flags_vertical = Control.SIZE_SHRINK_END
	send_button.pressed.connect(_send)
	input_row.add_child(send_button)
	input_row.hide()
	var parent := command_bar.get_parent()
	parent.add_child(input_row)
	parent.move_child(input_row, command_bar.get_index() + 1)
	_refresh_labels()
	_fit_input.call_deferred()
	_painted = false
	_dirty = true

func attach_scene(scene: Control) -> void:
	_scene = scene
	_scene_commands = scene.get("_buttons")
	_scene_log = scene.get("_text")
	_scene_reply = RichTextLabel.new()
	_scene_reply.name = "LLMSceneLog"
	_scene_reply.bbcode_enabled = true
	_scene_reply.mouse_filter = Control.MOUSE_FILTER_IGNORE
	_scene_reply.theme_type_variation = _scene_log.theme_type_variation
	_scene_reply.add_theme_font_size_override("normal_font_size", _scene_log.get_theme_font_size("normal_font_size"))
	_scene_reply.hide()
	_scene_log.get_parent().add_child(_scene_reply)
	_scene_layout = false

func scene_active() -> bool:
	return is_instance_valid(_scene) and _scene.is_visible_in_tree() and not _gs.get("state").get("scene").is_empty()

func start_scene_action() -> void:
	_scene_generation += 1
	_show_scene_log("")
	if _latest_turn.has("scene_generation"):
		_show_reply_error("")

func _show_scene_log(text: String) -> void:
	if not is_instance_valid(_scene_reply):
		return
	if text.is_empty():
		if _scene_reply.visible:
			_scene_log.modulate = _scene_log_color
		_scene_reply.hide()
	else:
		if not _scene_reply.visible:
			_scene_log_color = _scene_log.modulate
			_scene_log.modulate = Color(_scene_log_color, 0.0)
		_scene_reply.text = text
		_scene_reply.show()

func _place_after(node: Control, anchor: Control) -> void:
	var parent := anchor.get_parent()
	if node.get_parent() != parent:
		node.reparent(parent, false)
	parent.move_child(node, anchor.get_index() + 1)

func _sync_layout() -> void:
	var in_scene := scene_active()
	if in_scene == _scene_layout or not is_instance_valid(input_row):
		return
	disarm()
	_scene_layout = in_scene
	if not in_scene:
		start_scene_action()
	var anchor := _scene_log.get_parent() as Control if in_scene else _label
	_place_after(input_row, _scene_commands if in_scene else _command_bar)
	_place_after(regenerate_button, anchor)
	_place_after(_reply_error, regenerate_button)

func arm() -> void:
	_sync_layout()
	entry.editable = true
	send_button.disabled = false
	entry.placeholder_text = _tr("输入对话，按回车或点击 exe 发送")
	entry.grab_focus()

func disarm() -> void:
	if not is_instance_valid(entry):
		return
	entry.clear()
	entry.editable = false
	entry.placeholder_text = _tr("先点击指令，再输入对话")
	send_button.disabled = true
	entry.release_focus()
	_fit_input.call_deferred()

func _send() -> void:
	if enabled and is_instance_valid(entry) and entry.editable:
		_submit.call(entry.text.strip_edges())

func _input_key(event: InputEvent) -> void:
	if event is InputEventKey and event.pressed and not event.echo and not event.shift_pressed:
		if event.keycode in [KEY_ENTER, KEY_KP_ENTER]:
			entry.accept_event()
			_send()

func _fit_input() -> void:
	if not is_instance_valid(entry):
		return
	var rows := entry.get_line_count()
	for i in entry.get_line_count():
		rows += entry.get_line_wrap_count(i)
	entry.custom_minimum_size.y = entry.get_line_height() * clampi(rows, 1, 6) + 10

func _sync_source() -> void:
	var log: Array = _gs.get("log")
	var state: Object = _gs.get("state")
	if state != _state or not is_same(log, _source) or _rows.size() > log.size():
		_state = state
		_source = log
		_rows.clear()
		_rows.resize(log.size())
		_front.clear()
		_waiting.clear()
		_latest_turn = {}
		_closed_day = 0
		_dirty = true
		_show_reply_error("")
		start_scene_action()

func _show_reply_error(message: String) -> void:
	_error_message = message
	if is_instance_valid(_reply_error):
		_reply_error.text = "" if message.is_empty() else _tr("LLM 回复失败：") + _tr(message)
		_reply_error.visible = not message.is_empty()

func close_day(day: int) -> void:
	_closed_day = day

func _on_turn_surface(turn: Dictionary) -> bool:
	if turn.has("scene_generation"):
		return scene_active() and turn.scene_generation == _scene_generation
	return true

func _can_retry() -> bool:
	if not enabled or not _waiting.is_empty() or _latest_turn.is_empty():
		return false
	return _latest_turn.day > _closed_day and _latest_turn.day == int(_state.get("day"))

func _retry_reply() -> void:
	_sync_source()
	if not _can_retry():
		return
	var pending := _latest_turn
	_show_reply_error("")
	pending.attempt += 1
	_wait_for_reply(pending)
	regenerate_button.disabled = true
	_regenerate.call({"record_type": "regenerate", "event_id": pending.event_id,
		"sequence": pending.sequence, "attempt": pending.attempt})

func _wait_for_reply(pending: Dictionary) -> void:
	pending.deadline = Time.get_ticks_msec() + (API_WAIT_MSEC if _call_api else WAIT_MSEC)
	_waiting[pending.sequence] = pending
	if pending.has("scene_generation"):
		if _on_turn_surface(pending):
			_show_scene_log("…")
		return
	var first := true
	for row in pending.rows:
		if _rows.has(row) and (pending.sources.is_empty() or row.source_log_id in pending.sources):
			row["display"] = "…" if first else ""
			first = false
	if not pending.extras.has(pending.extra):
		pending.extras.append(pending.extra)
	if first or pending.extra.source_log_id in pending.sources:
		pending.extra["display"] = "…" if first else ""
	_dirty = true
	paint()

func track_message(text: String) -> Dictionary:
	_sync_source()
	var row := {"original": text}
	if not _source.is_empty() and _source[-1] == text:
		# The original append and any history trimming precede message_added.
		while _rows.size() >= _source.size():
			_rows.pop_front()
		_rows.append(row)
		_dirty = true
	else:
		# An unfamiliar writer must not receive replacements by textual match.
		_rows.clear()
		_rows.resize(_source.size())
	_dirty = true
	return row

func hold(record: Dictionary) -> bool:
	_sync_source()
	if not enabled or not is_instance_valid(_label):
		return false
	_show_reply_error("")
	var pending := {"event_id": record.event_id, "sequence": int(record.sequence),
		"day": int(record.state_after.get("day", 0)), "attempt": 0, "sources": []}
	if record.get("log_surface") == "scene" and scene_active():
		pending.merge({"scene_generation": _scene_generation, "scene_lines": record.log_segments})
	else:
		var ids: Dictionary = {}
		for segment in record.log_segments:
			ids[segment.source_log_id] = true
		var rows := _rows.filter(func(row): return row != null and ids.has(row.get("source_log_id", "")))
		# The interpreter can use this display-only slot when no original line is suitable.
		var anchor = null
		var extras := _front
		if not _source.is_empty():
			if _rows[-1] == null:
				_rows[-1] = {"original": _source[-1]}
			anchor = _rows[-1]
			if not anchor.has("extras"):
				anchor["extras"] = []
			extras = anchor.extras
		pending.merge({"rows": rows, "anchor": anchor, "extras": extras,
			"extra": {"source_log_id": record.event_id + ":fallback"}})
	_latest_turn = pending
	_wait_for_reply(pending)
	return true

func tick(before_reply: Callable) -> Array:
	_sync_source()
	_sync_layout()
	var applied: Array = []
	var path := _directory.path_join("log_mode.json")
	var mode = JSON.parse_string(FileAccess.get_file_as_string(path)) if FileAccess.file_exists(path) else {}
	var on: bool = mode is Dictionary and mode.get("enabled") == true
	_call_api = mode is Dictionary and mode.get("call_api") == true
	if on != enabled:
		enabled = on
		if not enabled:
			for sequence in _waiting.keys():
				var dropped: Dictionary = _waiting[sequence]
				_release(sequence, {})
				applied.append(_ack(dropped, []))
			disarm()
			_show_reply_error("")
			_latest_turn = {}
			_front.clear()
			_show_scene_log("")
			for row in _rows:
				if row != null:
					row.erase("display")
					row.erase("extras")
		_dirty = true
	if is_instance_valid(input_row):
		input_row.visible = enabled and (_scene_layout or _command_bar.is_visible_in_tree())
	_update_token_bar()
	for sequence in _waiting.keys():
		var pending: Dictionary = _waiting[sequence]
		var suffix := "" if pending.attempt == 0 else "-%d" % pending.attempt
		var reply_path := _directory.path_join("log_reply-%d%s.json" % [sequence, suffix])
		if FileAccess.file_exists(reply_path):
			var reply = JSON.parse_string(FileAccess.get_file_as_string(reply_path))
			DirAccess.remove_absolute(reply_path)
			if reply is Dictionary and reply.get("event_id") == pending.event_id and reply.get("lines") is Dictionary:
				before_reply.call()
				applied.append(_finish_reply(pending, reply.lines, str(reply.get("error", ""))))
			else:
				applied.append(_finish_reply(pending, {}, "回复格式无效"))
		if _waiting.has(sequence) and Time.get_ticks_msec() >= int(pending.deadline):
			applied.append(_finish_reply(pending, {}, "等待回复超时"))
	if is_instance_valid(regenerate_button):
		regenerate_button.visible = enabled
		regenerate_button.disabled = not _can_retry()
	paint()
	return applied

func _finish_reply(pending: Dictionary, lines: Dictionary, error: String) -> Dictionary:
	var sources := _release(pending.sequence, lines)
	if pending.sequence == _latest_turn.get("sequence"):
		pending.sources = sources
		if error.is_empty() and not lines.is_empty() and sources.is_empty():
			error = "回复无法应用到当前日志"
		_show_reply_error(error)
		if sources.is_empty() and error.is_empty():
			_latest_turn = {}
	return _ack(pending, sources)

func _ack(pending: Dictionary, sources: Array) -> Dictionary:
	return {"record_type": "reply_applied", "event_id": pending.event_id,
		"attempt": pending.attempt, "sources": sources}

func _release(sequence: int, replacement: Dictionary) -> Array:
	var pending: Dictionary = _waiting[sequence]
	if pending.has("scene_generation"):
		_waiting.erase(sequence)
		return _release_scene(pending, replacement)
	var sources: Array = []
	for row in pending.rows:
		var text = replacement.get(row.source_log_id)
		if text is String and _rows.has(row):
			row["display"] = text
			sources.append(row.source_log_id)
		else:
			row.erase("display")
	var extra: Dictionary = pending.extra
	var text = replacement.get(extra.source_log_id)
	if text is String and (pending.anchor == null or _rows.has(pending.anchor)):
		extra["display"] = text
		sources.append(extra.source_log_id)
	else:
		extra.erase("display")
		pending.extras.erase(extra)
	_waiting.erase(sequence)
	_dirty = true
	return sources

func _release_scene(pending: Dictionary, replacement: Dictionary) -> Array:
	var accepted := []
	if not scene_active() or pending.scene_generation != _scene_generation:
		return accepted
	var lines: Array = []
	for line in pending.scene_lines:
		var text = replacement.get(line.source_log_id)
		if text is String:
			lines.append(text)
			accepted.append(line.source_log_id)
		else:
			lines.append(line.text)
	var fallback: String = pending.event_id + ":fallback"
	if replacement.get(fallback) is String:
		lines.append(replacement[fallback])
		accepted.append(fallback)
	var text := ""
	if not accepted.is_empty():
		text = _name_style.call("dialogue_lines", _state, lines, {}, _refused_color)
		text = _wrap.call("apply", text, true)
	_show_scene_log(text)
	return accepted

func paint() -> void:
	if not is_instance_valid(_label):
		return
	var expanded: bool = _overlay.get("expanded")
	if not _dirty and expanded == _expanded and (not _painted or _label.text == _last_text):
		return
	_expanded = expanded
	_dirty = false
	var lines: Array = []
	var refused: Dictionary = _gs.get("refused_lines").duplicate()
	var changed := false
	if enabled:
		for extra in _front:
			if extra.has("display"):
				lines.append(extra.display)
				changed = true
	for index in _source.size():
		var row = _rows[index] if enabled and index < _rows.size() else null
		if row == null or _source[index] != row.original:
			lines.append(_source[index])
			continue
		lines.append(row.get("display", row.original))
		if row.has("display"):
			if refused.has(row.original):
				refused[row.display] = true
			changed = true
		for extra in row.get("extras", []):
			if extra.has("display"):
				lines.append(extra.display)
				changed = true
	if not changed:
		if _painted:
			_painted = false
			_overlay.call("refresh")
		return
	if not expanded:
		lines = lines.slice(-_collapsed_lines)
	var styled := lines.map(func(line): return _overlay.call("_style_line", line))
	var marked: String = _name_style.call("dialogue_lines", _state, styled, refused, _refused_color)
	var linked: String = _terms.call("fill_tips", _state, marked)
	_last_text = _wrap.call("apply", linked, true)
	if _label.text != _last_text:
		_label.text = _last_text
		_label.scroll_to_line(maxi(0, _label.get_line_count() - 1))
	_painted = true

func snapshot() -> Dictionary:
	var tokens := {"token_bar_text": _token_label.text if is_instance_valid(_token_label) else EMPTY_TOKEN_TEXT,
		"token_bar_visible": is_instance_valid(_token_bar) and _token_bar.is_visible_in_tree()}
	if not is_instance_valid(_label):
		return tokens
	tokens.merge({"text": _label.get_parsed_text(), "markup": _label.text, "pending": _waiting.size(),
		"scene_input": _scene_layout, "scene_text": _scene_reply.get_parsed_text() if is_instance_valid(_scene_reply) and _scene_reply.is_visible_in_tree() else "",
		"reply_error": _reply_error.text if _reply_error.is_visible_in_tree() else "",
		"input_visible": entry.is_visible_in_tree(), "input_path": str(entry.get_path()),
		"index_below_commands": input_row.get_index() == _command_bar.get_index() + 1,
		"input_height": entry.size.y, "input_armed": entry.editable, "exe_on_right": send_button.get_index() > entry.get_index(),
		"regenerate_available": not regenerate_button.disabled,
		"regenerate_below_log": regenerate_button.get_index() == _label.get_index() + 1})
	return tokens

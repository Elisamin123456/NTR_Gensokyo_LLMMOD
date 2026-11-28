extends Node
## Drive the actual CommandBar signal in an isolated, headless game.

func _ready() -> void:
	_run.call_deferred()

func _run() -> void:
	while get_tree().current_scene == null:
		await get_tree().process_frame
	await get_tree().process_frame
	var main := get_tree().current_scene
	var gs := get_tree().root.get_node("GameState")
	var save_mode := OS.get_environment("LLM_MOD_SAVE_MODE")
	if not save_mode.is_empty():
		var save_path: String = load("res://scripts/save_dir.gd").call("path", "save_1.json")
		var expected := "user://dev_runs/d41d8cd9/save_1.json" if save_mode == "debug" else "user://save_1.json"
		if save_path != expected:
			push_error("Native Mod launch did not reuse the previous save directory: " + save_path)
			get_tree().quit(1)
			return
	var bridge_root := OS.get_environment("LLM_MOD_BRIDGE_DIR")
	var title_start := true
	for argument in OS.get_cmdline_user_args():
		if argument.begins_with("--autoplay="):
			bridge_root = argument.trim_prefix("--autoplay=")
			title_start = false
			break
	var bridge := bridge_root.path_join("events")
	if title_start:
		if gs.call("args_stop_sound"):
			push_error("The play launch profile disabled native audio")
			get_tree().quit(1)
			return
		if not await _start_from_title(main):
			push_error("Could not start a native new game from the title screen")
			get_tree().quit(1)
			return
		print("LLM_NATIVE_TITLE_START_CONFIRMED")
	var command_bar: Control = main.get("command_bar")
	var composer: HBoxContainer = command_bar.get_parent().get_node("LLMDialogueComposer")
	var input: TextEdit = composer.get_node("LLMLogInput")
	var send: Button = composer.get_node("LLMSend")
	while not input.is_visible_in_tree():
		await get_tree().process_frame
	var target := ""
	for room in ["engawa", "kitchen", "living"]:
		gs.call("move_to", room)
		var state = gs.get("state")
		for id in state.heroines:
			if state.call("room_of", id) == state.pc.room:
				target = id
				break
		if not target.is_empty():
			break
	if target.is_empty():
		push_error("No target for isolated talk verification")
		get_tree().quit(1)
		return
	await get_tree().process_frame
	main.call("_select_target", target)
	var command: Dictionary = load("res://scripts/commands.gd").call("by_id", gs.get("state"), "talk")
	await get_tree().process_frame
	var ap: int = gs.get("state").ap
	var one_line_height := input.size.y
	command_bar.emit_signal("command_pressed", command)
	if gs.get("state").ap != ap or not input.editable or send.disabled:
		push_error("Selecting a command should arm input without spending AP")
		get_tree().quit(1)
		return
	if not _type_in_log(input, "log hook test"):
		get_tree().quit(1)
		return
	_enter(true)
	input.insert_text_at_caret("second line")
	await get_tree().process_frame
	await get_tree().process_frame
	if input.size.y <= one_line_height or input.text != "log hook test\nsecond line" or gs.get("state").ap != ap:
		push_error("Multiline input did not grow without executing the original command")
		get_tree().quit(1)
		return
	_enter()
	var observer := get_tree().root.get_node("LLMDebugEventObserver")
	var view = observer.get("_view")
	if view.snapshot().pending != 1 or not "…" in view.snapshot().text:
		push_error("Native log was not held synchronously")
		get_tree().quit(1)
		return
	print("LLM_NATIVE_HOLD_CONFIRMED")
	for trigger in ["probe_blank", "probe_timeout", "probe_timeout_retry", "probe_mix", "probe_next", "probe_silent", "probe_notice",
		"probe_dining", "probe_background", "probe_scene", "probe_no_api", "probe_no_api_retry"]:
		while not FileAccess.file_exists(bridge.path_join(trigger)):
			await get_tree().process_frame
		if trigger in ["probe_timeout_retry", "probe_no_api_retry"]:
			if not view.snapshot().regenerate_available:
				push_error("Failed turn is unavailable for retry: " + trigger)
				get_tree().quit(1)
				return
			view.regenerate_button.pressed.emit()
			continue
		if trigger == "probe_mix":
			var mix: Dictionary = load("res://scripts/commands.gd").call("by_id", gs.get("state"), "mix")
			command_bar.emit_signal("command_pressed", mix)
			input.text = "mix input"
			send.pressed.emit()
			continue
		if trigger == "probe_next":
			gs.call("next_slot")
			continue
		if trigger in ["probe_silent", "probe_no_api"]:
			observer.set("_submitted_input", "silent input")
			# Fixture-only: exercise the display path for a settlement without message_added.
			var id := "silent_fixture" if trigger == "probe_silent" else "no_api_fixture"
			observer.call("_queue_record", {"kind":"state_changed", "id":id, "entity_id":""},
				[], gs.get("state").call("to_dict"))
			continue
		if trigger == "probe_notice":
			var name: String = gs.get("state").call("name_of", target)
			observer.call("_queue_record", {"kind":"state_changed", "id":"before_native_notice", "entity_id":""},
				[], gs.get("state").call("to_dict"))
			gs.call("message", name + "「这是只记入原作角色记忆的对白。」" + name + "已经拉起了你的胳膊。")
			continue
		if trigger == "probe_background":
			if not _background_chat(gs):
				push_error("Could not observe an original off-screen NPC conversation")
				get_tree().quit(1)
				return
			continue
		if trigger == "probe_scene":
			if not await _probe_scene(main, gs, view, bridge, input, send):
				push_error("Native scene action, input, or log verification failed")
				get_tree().quit(1)
				return
			continue
		if trigger == "probe_dining":
			gs.call("choose", "go")
			await get_tree().process_frame
			var gathering = gs.get("state")
			var participants: Array = gathering.call("present_in", "dining", "pc")
			var diners := participants.filter(func(id): return gathering.heroines.has(id))
			if gathering.pc.room != "dining" or diners.is_empty():
				push_error("Could not join the native dining-room gathering")
				get_tree().quit(1)
				return
			main.call("_select_target", diners[0])
			var talk: Dictionary = load("res://scripts/commands.gd").call("by_id", gathering, "g_talk")
			command_bar.emit_signal("command_pressed", talk)
			input.text = "dining input"
			send.pressed.emit()
			continue
		command_bar.emit_signal("command_pressed", command)
		input.text = "timeout test" if trigger == "probe_timeout" else ""
		send.pressed.emit()
		if trigger == "probe_timeout":
			for pending in view.get("_waiting").values():
				pending.deadline = Time.get_ticks_msec() + 2500

func _scene_button(scene: Control) -> Button:
	var native_log: RichTextLabel = scene.get("_text")
	var actions: Control = scene.get("_acts")
	for frame in range(150):
		await get_tree().process_frame
		for button in actions.find_children("*", "Button", true, false):
			if button.get_meta("id", "") == "kiss" and button.is_visible_in_tree() and not button.disabled:
				return button
		var advance := InputEventMouseButton.new()
		advance.button_index = MOUSE_BUTTON_LEFT
		advance.pressed = true
		native_log.gui_input.emit(advance)
	return null

func _probe_scene(main: Node, gs: Node, view, bridge: String, input: TextEdit, send: Button) -> bool:
	var state = gs.get("state")
	var scene: Control = main.get("sex_scene")
	state.call("set_room", "marisa", state.call("room_of", "pc"))
	load("res://scripts/scene_sex.gd").call("start", state, "marisa", "pc", {})
	gs.emit_signal("state_changed")
	var button := await _scene_button(scene)
	if button == null or not view.snapshot().scene_input or not input.is_visible_in_tree():
		return false
	var before: int = state.scene.actions
	button.pressed.emit()
	if state.scene.actions != before or not input.editable or not _type_in_log(input, "scene input test"):
		return false
	_enter()
	if state.scene.actions != before + 1 or view.snapshot().scene_text != "…":
		return false
	while not FileAccess.file_exists(bridge.path_join("probe_scene_retry")):
		await get_tree().process_frame
	if not view.snapshot().regenerate_available or not "HTTP 503" in view.snapshot().reply_error:
		return false
	view.regenerate_button.pressed.emit()
	if view.snapshot().scene_text != "…" or state.scene.actions != before + 1:
		return false
	while not FileAccess.file_exists(bridge.path_join("probe_scene_regenerate")):
		await get_tree().process_frame
	if not view.snapshot().regenerate_available:
		return false
	view.regenerate_button.pressed.emit()
	if view.snapshot().scene_text != "…" or state.scene.actions != before + 1:
		return false
	while not FileAccess.file_exists(bridge.path_join("probe_scene_blank")):
		await get_tree().process_frame
	button = await _scene_button(scene)
	if button == null:
		return false
	button.pressed.emit()
	if state.scene.actions != before + 1 or not input.editable:
		return false
	send.pressed.emit()
	if not view.snapshot().scene_text.is_empty() or state.scene.actions != before + 2:
		return false
	while not FileAccess.file_exists(bridge.path_join("probe_scene_close")):
		await get_tree().process_frame
	state.scene = {}
	gs.emit_signal("state_changed")
	await get_tree().process_frame
	return not view.snapshot().scene_input

func _background_chat(gs: Node) -> bool:
	var state = gs.get("state")
	state.call("set_room", "pc", "room_pc")
	state.call("set_room", "marisa", "garden")
	state.call("set_room", "reimu", "garden")
	state.heroines.marisa.chat_with_slot.clear()
	state.heroines.reimu.chat_with_slot.clear()
	state.intimacy.marisa.reimu = 90
	state.intimacy.reimu.marisa = 90
	var behavior: Script = load("res://scripts/behavior.gd")
	for attempt in range(48):
		behavior.call("_friend_chat", state, "marisa")
		if state.heroines.marisa.chat_with_slot.has("reimu"):
			gs.emit_signal("state_changed")
			return true
	return false

func _start_from_title(main: Node) -> bool:
	var title: Control = main.get_node("Title")
	if not title.is_visible_in_tree():
		return false
	title.emit_signal("new_game_pressed")
	await get_tree().process_frame
	var new_game: Control = main.get_node("NewGame")
	if not new_game.is_visible_in_tree():
		return false
	var start: Button
	for button in new_game.find_children("*", "Button", true, false):
		if button.is_visible_in_tree() and button.text.strip_edges() == "この設定で開始":
			start = button
			break
	if start == null or start.disabled:
		return false
	start.pressed.emit()
	await get_tree().process_frame
	await get_tree().process_frame
	var intro: Control = main.get_node("Intro")
	if intro.is_visible_in_tree():
		intro.hide()
		intro.emit_signal("finished")
	await get_tree().process_frame
	await get_tree().process_frame
	return not title.is_visible_in_tree() and not new_game.is_visible_in_tree()

func _enter(shift := false) -> void:
	var key := InputEventKey.new()
	key.keycode = KEY_ENTER
	key.pressed = true
	key.shift_pressed = shift
	get_tree().root.push_input(key)

func _type_in_log(entry: TextEdit, text: String) -> bool:
	var rect := entry.get_global_rect()
	if not entry.is_visible_in_tree() or not get_tree().root.get_visible_rect().encloses(rect) or not rect.has_area():
		push_error("The log input is outside the playable viewport: %s" % rect)
		return false
	var parent := entry.get_parent_control()
	while parent != null:
		if parent.clip_contents and not parent.get_global_rect().encloses(rect):
			push_error("The log input is clipped by %s" % parent.name)
			return false
		parent = parent.get_parent_control()
	entry.grab_focus()
	for character in text:
		var key := InputEventKey.new()
		key.pressed = true
		key.unicode = character.unicode_at(0)
		get_tree().root.push_input(key)
	if entry.text != text:
		push_error("The focused log input did not receive the typed text.")
		return false
	return true

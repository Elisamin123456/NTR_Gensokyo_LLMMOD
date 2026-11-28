extends SceneTree
## Headless test harness. Save/load via the actual SaveMenu buttons.

func _initialize() -> void:
	_run.call_deferred()

func _run() -> void:
	change_scene_to_file("res://scenes/main.tscn")
	await process_frame
	await process_frame
	var main := current_scene
	var gs := root.get_node("GameState")
	gs.set("auto_save", false) # The test needs a deliberately unsaved tail.
	var command_bar: Control = main.get("command_bar")
	var composer: HBoxContainer = command_bar.get_parent().get_node("LLMDialogueComposer")
	var entry: TextEdit = composer.get_node("LLMLogInput")
	var send: Button = composer.get_node("LLMSend")
	var menu: Node = main.get("save_menu")
	var dir := ""
	for argument in OS.get_cmdline_user_args():
		if argument.begins_with("--autoplay="):
			dir = argument.trim_prefix("--autoplay=").path_join("events")
	var path := dir.path_join("probe_action.json")
	while true:
		await process_frame
		if not FileAccess.file_exists(path):
			continue
		var request: Dictionary = JSON.parse_string(FileAccess.get_file_as_string(path))
		DirAccess.remove_absolute(path)
		if request.kind == "talk":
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
				push_error("No ordinary talk target for save probe")
				quit(1)
				return
			await process_frame
			main.call("_select_target", target)
			var command: Dictionary = load("res://scripts/commands.gd").call("by_id", gs.get("state"), "talk")
			command_bar.emit_signal("command_pressed", command)
			entry.text = request.get("text", "")
			send.pressed.emit()
		elif request.kind == "direct_save":
			gs.call("save_game", int(request.slot))
		elif request.kind == "direct_load":
			gs.call("load_game", int(request.slot))
		else:
			menu.call("open", request.kind)
			await process_frame
			await process_frame
			var buttons: Dictionary = menu.get("_buttons")
			buttons[int(request.slot)].pressed.emit()
		print("SAVE_PROBE_DONE ", request.id)

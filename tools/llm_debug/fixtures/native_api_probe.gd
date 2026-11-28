extends SceneTree

func _initialize() -> void:
	_run.call_deferred()

func _run() -> void:
	change_scene_to_file("res://scenes/main.tscn")
	await process_frame
	await process_frame
	var main := current_scene
	var observer := root.get_node("LLMDebugEventObserver")
	var api = observer.get("_api_settings")
	var options: Control = main.get("options_menu")
	options.call("open")
	var button: Button = options.get("_page_tabs").get_node("LLMAPISettings")
	button.pressed.emit()
	await _settings_finished(api)
	if not api.get("_api_page").is_visible_in_tree() or options.get("page") != "llm_api":
		push_error("API options were not attached to the original settings tabs")
		quit(1)
		return
	var endpoint := ""
	var bridge := ""
	for argument in OS.get_cmdline_user_args():
		if argument.begins_with("--llm-test-url="):
			endpoint = argument.trim_prefix("--llm-test-url=")
		if argument.begins_with("--autoplay="):
			bridge = argument.trim_prefix("--autoplay=").path_join("events")
	api.get("_address").text = endpoint
	api.get("_key").text = "local-verification-key"
	_press(api.get("_api_page"), "连接并获取模型")
	await _settings_finished(api)
	var models: OptionButton = api.get("_model")
	if models.item_count != 2 or not api.get("_key").text.is_empty():
		push_error("API model listing or secret handling failed")
		quit(1)
		return
	models.select(1)
	models.item_selected.emit(1)
	await _settings_finished(api)
	api.get("_test").text = "从游戏设置发送测试"
	_press(api.get("_api_page"), "发送测试")
	await _settings_finished(api)
	if api.get("_feedback").text != "连接测试成功":
		push_error("In-game chat test did not show the API response")
		quit(1)
		return
	print("API_SETTINGS_VERIFIED")
	var gs := root.get_node("GameState")
	var bar: Control = main.get("command_bar")
	var composer: HBoxContainer = bar.get_parent().get_node("LLMDialogueComposer")
	var entry: TextEdit = composer.get_node("LLMLogInput")
	var send: Button = composer.get_node("LLMSend")
	var custom: Button = options.get("_page_tabs").get_node("LLMCustomSettings")
	custom.pressed.emit()
	await _settings_finished(api)
	var pages: TabContainer = api.get("_custom_tabs")
	var forms: Dictionary = api.get("_forms")
	if not pages.is_visible_in_tree() or pages.get_tab_count() != 5:
		push_error("Custom pages missing from native options")
		quit(1)
		return
	forms.global.prefix.text = "全局前置测试"
	forms.global.suffix.text = "全局后置测试"
	_press(api.get("_custom_page"), "保存")
	await _settings_finished(api)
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
	await process_frame
	main.call("_select_target", target)
	pages.current_tab = ["global", "marisa", "sanae", "reimu", "sakuya"].find(target)
	await _settings_finished(api)
	forms[target].prefix.text = "角色前置测试"
	forms[target].suffix.text = "角色后置测试"
	forms[target].memory.text = "手动编辑的当日记忆"
	_press(api.get("_custom_page"), "保存")
	await _settings_finished(api)
	if api.get("_custom_feedback").text != "已保存":
		push_error("Custom memory save did not complete")
		quit(1)
		return
	print("CUSTOM_SETTINGS_VERIFIED")
	options.call("close_menu")
	var command: Dictionary = load("res://scripts/commands.gd").call("by_id", gs.get("state"), "talk")
	for line in ["第一轮 API 游戏对话", "第二轮 API 游戏对话", "第三轮 API 游戏对话"]:
		bar.emit_signal("command_pressed", command)
		entry.text = line
		send.pressed.emit()
		var view = observer.get("_view")
		while view.snapshot().pending > 0:
			await process_frame
		var visible: String = view.snapshot().text.replace("\u2060", "")
		if not "远程角色动作" in visible:
			push_error("API response did not reach the original log: " + visible)
			quit(1)
			return
		await process_frame
	print("API_LOG_VERIFIED")
	bar.emit_signal("command_pressed", command)
	send.pressed.emit()
	await process_frame
	print("API_BLANK_VERIFIED")
	while not FileAccess.file_exists(bridge.path_join("probe_regenerate")):
		await process_frame
	var retry_view = observer.get("_view")
	var before: Dictionary = gs.get("state").call("to_dict").duplicate(true)
	var old_log: Array = gs.get("log").duplicate()
	var retry: Button = retry_view.get("regenerate_button")
	if retry.disabled or not retry_view.snapshot().regenerate_below_log:
		push_error("Regenerate button is unavailable or not below the log")
		quit(1)
		return
	retry.pressed.emit()
	var held_retry: Dictionary = retry_view.snapshot()
	if not retry.disabled or held_retry.pending != 1 or "远程角色对白3" in held_retry.text.replace("\u2060", ""):
		push_error("Regenerate did not immediately clear the old response")
		quit(1)
		return
	while retry_view.snapshot().pending > 0:
		await process_frame
	var retried: String = retry_view.snapshot().text.replace("\u2060", "")
	if "远程角色对白3" in retried or not "远程角色对白4" in retried:
		push_error("Regenerate did not replace the existing response: " + retried)
		quit(1)
		return
	if gs.get("state").call("to_dict") != before or gs.get("log") != old_log:
		push_error("Regenerate reran the original event or changed native state")
		quit(1)
		return
	print("API_REGENERATE_VERIFIED")
	while not FileAccess.file_exists(bridge.path_join("probe_failure")):
		await process_frame
	bar.emit_signal("command_pressed", command)
	entry.text = "API 故障测试"
	send.pressed.emit()
	while retry_view.snapshot().pending > 0:
		await process_frame
	var failed: Dictionary = retry_view.snapshot()
	if not "HTTP 503" in failed.reply_error or "HTTP 503" in failed.text or "「'对话内容'」角色动作" in failed.text:
		push_error("HTTP failure must show a separate error and keep the native log")
		quit(1)
		return
	print("API_HTTP_ERROR_VERIFIED")
	while not FileAccess.file_exists(bridge.path_join("probe_retry_failure")):
		await process_frame
	var failed_state: Dictionary = gs.get("state").call("to_dict").duplicate(true)
	var failed_log: Array = gs.get("log").duplicate()
	for expected in ["API 回复的行数与当前日志不符", ""]:
		if retry.disabled:
			push_error("Failed turn is unavailable for retry")
			quit(1)
			return
		retry.pressed.emit()
		var waiting: Dictionary = retry_view.snapshot()
		if waiting.pending != 1 or not waiting.reply_error.is_empty() or not "远程角色对白4" in waiting.text.replace("\u2060", ""):
			push_error("Retry cleared the previous successful turn instead of the failed one")
			quit(1)
			return
		while retry_view.snapshot().pending > 0:
			await process_frame
		var result: Dictionary = retry_view.snapshot()
		var displayed: String = result.text.replace("\u2060", "")
		if ((not expected.is_empty() and not expected in result.reply_error)
				or (expected.is_empty() and (not result.reply_error.is_empty() or not "远程角色对白7" in displayed))
				or not "远程角色对白4" in displayed or gs.get("state").call("to_dict") != failed_state
				or gs.get("log") != failed_log):
			push_error("Retry did not stay on the failed event: " + displayed)
			quit(1)
			return
	print("API_FAILED_TURN_RETRY_VERIFIED")
	while not FileAccess.file_exists(bridge.path_join("probe_mock")):
		await process_frame
	bar.emit_signal("command_pressed", command)
	entry.text = "切回固定回复"
	send.pressed.emit()
	var view = observer.get("_view")
	while view.snapshot().pending > 0:
		await process_frame
	var offline: Dictionary = view.snapshot()
	if "「'对话内容'」角色动作" in offline.text.replace("\u2060", "") or not offline.reply_error.is_empty():
		push_error("Mock replies must stay in the debugger after API is disabled")
		quit(1)
		return
	print("API_SWITCH_OFF_VERIFIED")
	while not FileAccess.file_exists(bridge.path_join("probe_daily")):
		await process_frame
	for step in range(12):
		var state = gs.get("state")
		if state.day > 1:
			print("NATIVE_DAY_ENDED")
			return
		var pending: Dictionary = state.pending
		var choices: Array = pending.get("options", [])
		if not choices.is_empty():
			gs.call("choose", choices[0].id)
		else:
			gs.call("next_slot")
		await process_frame
		await process_frame
	push_error("The original game did not reach the next day")

func _settings_finished(api) -> void:
	await process_frame
	while not api.get("_pending").is_empty():
		await process_frame

func _press(page: Control, text: String) -> void:
	for child in page.find_children("*", "Button", true, false):
		if child.text == text:
			child.pressed.emit()
			return
	push_error("Missing settings button")

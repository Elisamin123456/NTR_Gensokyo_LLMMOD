extends SceneTree
## Exercise both hooks against the v1.07 game, including a live language change.

var failed := false

func _initialize() -> void:
	_run.call_deferred()

func _run() -> void:
	change_scene_to_file("res://scenes/main.tscn")
	for index in 4:
		await process_frame
	var main := current_scene
	var gs := root.get_node("GameState")
	var observer := root.get_node("LLMDebugEventObserver")
	var api = observer.get("_api_settings")
	var view = observer.get("_view")
	var bridge := OS.get_environment("LLM_MOD_BRIDGE_DIR").path_join("events")
	_check(observer.call("_current_language") == "en", "Original I18n selected English")
	_check(_read(bridge.path_join("observer_ready.json")).get("language") == "en", "English ready record")

	var state: Object = gs.get("state")
	var heroines: Dictionary = state.get("heroines")
	var traits: Dictionary = JSON.parse_string(FileAccess.get_file_as_string("res://data/traits.json"))
	var presets: Array = traits["types"]
	var chosen: Dictionary = presets.filter(func(p): return p.id == "bitch")[0]
	heroines["reimu"]["traits"].merge(chosen.traits, true)
	heroines["reimu"]["self"].merge({"hypno": true, "drunk": 1, "clothing": "underwear"}, true)
	var descriptions: Dictionary = observer.call("_describe_characters")
	_check(descriptions.reimu["Active Preset"] == "Slut", "Official Slut preset")
	_check("Hypnotized (obedient" in descriptions.reimu["Special Status"], "English hypnosis status")
	_check("Drunk" in descriptions.reimu["Special Status"], "English intoxication status")
	_check("Wearing underwear only" in descriptions.reimu["Special Status"], "English clothing status")
	_check(descriptions.rival["Personality"] in ["Passive", "Sickly", "Gentle", "Pushy"], "Official rival personality")

	var options: Control = main.get("options_menu")
	options.call("open")
	var buttons: Container = options.get("_page_tabs")
	_check(buttons.get_node("LLMAPISettings").text == "LLM API", "API settings tab")
	_check(buttons.get_node("LLMCustomSettings").text == "Custom Settings", "Localized custom settings tab")
	var pages: TabContainer = api.get("_custom_tabs")
	_check(pages.name == &"LLMCustomPages" and pages.get_tab_count() == 6, "Six custom pages")
	for index in pages.get_tab_count():
		_check(pages.get_tab_title(index) == ["Global", "Marisa", "Sanae", "Reimu", "Sakuya", "Rival"][index],
			"Localized page title %d" % index)
	_check(api.get("_secondary_model").get_item_text(0) == "Use Primary Model", "Secondary model placeholder")
	_check(api.get("_address").placeholder_text == "https://your-endpoint/v1", "Endpoint placeholder")
	_check(api.get("_api_page").find_child("SecondaryTest", true, false).text == "Test Secondary Model", "Secondary test")
	_check(api.get("_custom_page").find_child("LLMSaveCustom", true, false).text == "Save", "Custom save caption")
	_check(_has_caption(api.get("_custom_page"), "Rival Personality · Pushy"), "Rival personality caption")
	_check(_has_caption(api.get("_custom_page"), "Long-Term Memory"), "Memory caption")
	_check(_has_caption(api.get("_custom_page"), "Heroine System Prompt"), "System prompt caption")

	pages.current_tab = 3
	var settings_request := bridge.path_join("api_settings_request.json")
	var request := _read(settings_request)
	_check(request.get("actor") == "reimu" and request.get("language") == "en", "English custom settings request")
	DirAccess.remove_absolute(settings_request)
	_write(bridge.path_join("api_settings_%s.json" % request["id"]), {
		"custom": {"active_preset": "Slut", "archetype": "Slut — bold and flirtatious", "today": ""}
	})
	api.call("poll")
	_check(_has_caption(api.get("_custom_page"), "Active Preset: Slut"), "English custom preset from the bridge")

	var entry: TextEdit = view.get("entry")
	_check(entry.name == &"LLMLogInput" and entry.placeholder_text == "Choose an action before entering dialogue", "Log composer")
	_check(view.get("send_button").name == &"LLMSend" and view.get("send_button").text == "Send", "Log send button")
	_check(view.get("regenerate_button").name == &"LLMRegenerate" and view.get("regenerate_button").text == "Regenerate",
		"Log regeneration button")
	view.call("_show_reply_error", "HTTP 503")
	_check(view.get("_reply_error").text == "LLM reply failed: HTTP 503", "Log reply error")
	_write(bridge.path_join("log_mode.json"), {"enabled": true})
	_write(bridge.path_join("token_usage.json"), {"last_action_tokens": 5, "total_tokens": 12, "primary_tokens": 7, "secondary_tokens": 5})
	await process_frame
	await process_frame
	_check(view.snapshot().token_bar_text == "Last action: 5 tokens  |  Total: 12 tokens (Primary: 7 / Secondary: 5)", "English token count")
	_check(view.get("_token_bar").name == &"LLMTokenBar", "Token bar node")

	observer.call("_queue_record", {"kind": "command", "id": "talk", "entity_id": "reimu"}, [], observer.call("_snapshot"))
	await process_frame
	await process_frame
	_check(_read(bridge.path_join("latest_event.json")).get("language") == "en", "English event record")
	_check(_read(bridge.path_join("latest_state.json")).get("language") == "en", "English state record")
	var i18n: Script = load("res://scripts/i18n.gd")
	i18n.call("set_language", "zh_CN")
	await process_frame
	await process_frame
	_check(_read(bridge.path_join("latest_state.json")).get("language") == "zh_CN", "Latest state changes with I18n")
	_check(buttons.get_node("LLMCustomSettings").text == "自定义配置", "Settings change without rebuilding controls")
	_check(view.get("send_button").text == "exe" and view.get("entry") == entry, "Log composer changes in place")
	_check(view.snapshot().token_bar_text == "本次行动：5 tokens | 累计总消耗：12 tokens", "Chinese token count restored")
	i18n.call("set_language", "en")
	await process_frame
	await process_frame
	_check(pages.get_tab_title(5) == "Rival" and view.get("send_button").text == "Send", "Switch back to English live")
	if not failed:
		print("LLM_ENGLISH_UI_PASSED")
	quit(1 if failed else 0)

func _has_caption(node: Node, caption: String) -> bool:
	for label in node.find_children("*", "Label", true, false):
		if label.text == caption:
			return true
	return false

func _read(path: String) -> Dictionary:
	return JSON.parse_string(FileAccess.get_file_as_string(path))

func _write(path: String, data: Dictionary) -> void:
	var file := FileAccess.open(path, FileAccess.WRITE)
	file.store_string(JSON.stringify(data))
	file.close()

func _check(condition: bool, label: String) -> void:
	if not condition:
		failed = true
		push_error(label)

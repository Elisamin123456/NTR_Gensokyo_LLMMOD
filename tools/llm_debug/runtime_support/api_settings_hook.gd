extends RefCounted
## Extend the original options tabs with API and custom prompt pages.

const CUSTOM_ACTORS := ["global", "marisa", "sanae", "reimu", "sakuya", "rival"]
const CUSTOM_NAMES := ["全局", "魔理沙", "早苗", "灵梦", "咲夜", "对手"]
const BACKGROUND_CAPTIONS := ["仅重要互动调用 API", "全部后台行动都调用 API", "仅本地模板"]
const BACKGROUND_MODES := ["important_only", "all", "template_only"]
const PROMPT_LABELS := {"heroine": "女主系统提示词", "rival": "对手系统提示词", "background": "后台行动记忆提示词",
	"daily_summary": "每日摘要提示词", "long_term_merge": "长期记忆合并提示词"}
const PERSONA_LABELS := {"archetype": "性格定位", "bio": "人物简介与背景", "speech_style": "说话风格与称呼",
	"relationship_guide": "关系阶段行为指引", "capabilities": "自定义能力 / 附加规则"}
const RIVAL_PRESETS := ["旁观", "病弱", "温柔", "强势"]
const MEMORY_TIERS := ["long_term", "summaries", "today"]
const MAP_FIELDS := ["system_prompts", "personality_presets"]

const ENGLISH := {
	"自定义配置": "Custom Settings",
	"主模型（前台对话）": "Primary Model (Dialogue)",
	"接口地址": "Endpoint",
	"https://接口地址/v1": "https://your-endpoint/v1",
	"模型": "Model",
	"连接并获取模型": "Connect and Load Models",
	"测试对话": "Test Message",
	"输入一条测试消息": "Enter a test message",
	"发送测试": "Send Test",
	"次要模型（后台 / 总结，留空复用主接口）": "Secondary Model (Background and Summaries; uses the primary endpoint by default)",
	"次要接口地址": "Secondary Endpoint",
	"留空复用主接口": "Leave blank to use the primary endpoint",
	"次要 API Key": "Secondary API Key",
	"跟随主模型": "Use Primary Model",
	"次要模型": "Secondary Model",
	"连接并获取次要模型": "Connect and Load Secondary Models",
	"次要测试对话": "Secondary Test Message",
	"测试次要模型": "Test Secondary Model",
	"全局": "Global",
	"魔理沙": "Marisa",
	"早苗": "Sanae",
	"灵梦": "Reimu",
	"咲夜": "Sakuya",
	"对手": "Rival",
	"当前局内预设：": "Active Preset: ",
	"默认": "Default",
	"碧池": "Slut",
	"容易随波逐流": "Easily swayed",
	"专一": "Devoted",
	"前置词": "Prompt Prefix",
	"后置词": "Prompt Suffix",
	"仅重要互动调用 API": "Call API for Important Interactions",
	"全部后台行动都调用 API": "Call API for All Background Activity",
	"仅本地模板": "Local Templates Only",
	"后台 API 策略": "Background API Policy",
	"API 报错时自动重试 1 次": "Retry once after an API error",
	"女主系统提示词": "Heroine System Prompt",
	"对手系统提示词": "Rival System Prompt",
	"后台行动记忆提示词": "Background Memory Prompt",
	"每日摘要提示词": "Daily Summary Prompt",
	"长期记忆合并提示词": "Long-Term Memory Merge Prompt",
	"性格定位": "Archetype",
	"人物简介与背景": "Biography and Background",
	"说话风格与称呼": "Speech Style and Forms of Address",
	"关系阶段行为指引": "Relationship Guide",
	"自定义能力 / 附加规则": "Custom Abilities and Rules",
	"对手分支 · ": "Rival Personality · ",
	"旁观": "Passive",
	"病弱": "Sickly",
	"温柔": "Gentle",
	"强势": "Pushy",
	"AI 自动生成对手人设": "Generate Rival Persona with AI",
	"长期记忆": "Long-Term Memory",
	"往日摘要": "Daily Summaries",
	"今日流水": "Today's Journal",
	"保存": "Save",
	"恢复默认": "Restore Defaults",
	"恢复该角色默认": "Restore Character Defaults",
	"无法向 Debugger 发送设置请求。": "Could not send settings to the Debugger.",
	"正在处理…": "Working…",
	"已保存，留空沿用": "Saved. Leave blank to keep it."
}

var _language := "zh_CN"
var _pending_language := ""
var _captions: Array[Dictionary] = []
var _reset_button: Button
var _directory: String
var _api_page: VBoxContainer
var _custom_page: VBoxContainer
var _custom_tabs: TabContainer
var _custom_feedback: Label
var _forms := {}
var _pending_actor := ""
var _pending_operation := ""
var _pending_values := {}
var _pending_quiet := false
var _queued_custom := {}
var _next_custom_refresh := 0
var _rival_context: Callable
var _address: LineEdit
var _key: LineEdit
var _model: OptionButton
var _test: LineEdit
var _secondary_address: LineEdit
var _secondary_key: LineEdit
var _secondary_model: OptionButton
var _secondary_test: LineEdit
var _feedback: Label
var _pending := ""
var _syncing := false

func _init(directory: String, rival_context: Callable = Callable(), language: String = "zh_CN") -> void:
	_language = language
	_directory = directory
	_rival_context = rival_context

func _tr(key: String) -> String:
	if _language != "en":
		return key
	if key.begins_with("对手分支 · "):
		return "Rival Personality · " + _tr(key.trim_prefix("对手分支 · "))
	return ENGLISH.get(key, key)

func _bind_caption(control: Control, property: String, key: String) -> void:
	_captions.append({"control": control, "property": property, "key": key})
	control.set(property, _tr(key))

func _preset_label(value: String) -> String:
	return _tr("当前局内预设：") + _tr(value)

func set_language(language: String) -> void:
	if _language == language:
		return
	_language = language
	for caption in _captions:
		if is_instance_valid(caption.control):
			caption.control.set(caption.property, _tr(caption.key))
	if is_instance_valid(_custom_tabs):
		for index in CUSTOM_ACTORS.size():
			_custom_tabs.set_tab_title(index, _tr(CUSTOM_NAMES[index]))
		_update_reset_caption()
	for actor in _forms:
		var form: Dictionary = _forms[actor]
		if form.has("active_preset"):
			var raw_preset: String = str(form.get("raw_preset", "默认"))
			form.active_preset.text = _preset_label(raw_preset)
		else:
			var mode: OptionButton = form.background_api_mode
			for index in mode.item_count:
				mode.set_item_text(index, _tr(BACKGROUND_CAPTIONS[index]))
	if is_instance_valid(_secondary_model):
		_secondary_model.set_item_text(0, _tr("跟随主模型"))
		for field in [_key, _secondary_key]:
			if not field.placeholder_text.is_empty():
				field.placeholder_text = _tr("已保存，留空沿用")
		_feedback.text = _tr("正在处理…") if not _pending.is_empty() and _pending_actor.is_empty() else ""
	if is_instance_valid(_custom_feedback):
		_custom_feedback.text = ""
	_next_custom_refresh = 0

func attach(options: Control) -> void:
	if not is_instance_valid(options):
		return
	var tabs: Container = options.get("_page_tabs")
	if not is_instance_valid(tabs) or tabs.has_node("LLMAPISettings"):
		return
	_captions.clear()
	_api_page = _add_page(options, "llm_api", "LLMAPISettings", "LLM API")
	_build_api(_api_page)
	_custom_page = _add_page(options, "llm_custom", "LLMCustomSettings", "自定义配置")
	_build_custom(_custom_page)
	options.get("_page_buttons")["llm_api"].pressed.connect(_request.bind("status"))
	options.get("_page_buttons")["llm_custom"].pressed.connect(_custom_request.bind("custom_status"))

func _add_page(options: Control, id: String, node_name: String, caption: String) -> VBoxContainer:
	var pages: Dictionary = options.get("_pages")
	var buttons: Dictionary = options.get("_page_buttons")
	var button := Button.new()
	button.name = node_name
	_bind_caption(button, "text", caption)
	button.toggle_mode = true
	button.theme_type_variation = buttons["general"].theme_type_variation
	options.get("_page_tabs").add_child(button)
	button.pressed.connect(options.call.bind("show_page", id))
	var page := VBoxContainer.new()
	page.name = node_name + "Page"
	page.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	page.hide()
	pages["general"].get_parent().add_child(page)
	pages[id] = page
	buttons[id] = button
	return page

func _build_api(page: VBoxContainer) -> void:
	page.size_flags_vertical = Control.SIZE_EXPAND_FILL
	var scroll := ScrollContainer.new()
	scroll.name = "LLMAPISettingsScroll"
	scroll.custom_minimum_size.y = 290
	scroll.size_flags_vertical = Control.SIZE_EXPAND_FILL
	scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
	scroll.follow_focus = true
	page.add_child(scroll)
	var content := VBoxContainer.new()
	content.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	scroll.add_child(content)
	var primary_title := Label.new()
	_bind_caption(primary_title, "text", "主模型（前台对话）")
	content.add_child(primary_title)
	_address = _field(content, "接口地址", "https://接口地址/v1")
	_key = _field(content, "API Key", "")
	_key.secret = true
	_model = OptionButton.new()
	_row(content, "模型", _model)
	_model.item_selected.connect(func(_index): _request("select"))
	var connect_button := Button.new()
	_bind_caption(connect_button, "text", "连接并获取模型")
	content.add_child(connect_button)
	connect_button.pressed.connect(_request.bind("connect"))
	_test = _field(content, "测试对话", "输入一条测试消息")
	var send := Button.new()
	_bind_caption(send, "text", "发送测试")
	content.add_child(send)
	send.pressed.connect(_request.bind("test"))

	content.add_child(HSeparator.new())
	var secondary_title := Label.new()
	_bind_caption(secondary_title, "text", "次要模型（后台 / 总结，留空复用主接口）")
	secondary_title.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	content.add_child(secondary_title)
	_secondary_address = _field(content, "次要接口地址", "留空复用主接口", "SecondaryEndpoint")
	_secondary_key = _field(content, "次要 API Key", "", "SecondaryAPIKey")
	_secondary_key.secret = true
	_secondary_model = OptionButton.new()
	_secondary_model.name = "SecondaryModel"
	_secondary_model.add_item(_tr("跟随主模型"))
	_row(content, "次要模型", _secondary_model)
	_secondary_model.item_selected.connect(func(_index): _request("secondary_select"))
	var secondary_connect := Button.new()
	secondary_connect.name = "SecondaryConnect"
	_bind_caption(secondary_connect, "text", "连接并获取次要模型")
	content.add_child(secondary_connect)
	secondary_connect.pressed.connect(_request.bind("secondary_connect"))
	_secondary_test = _field(content, "次要测试对话", "输入一条测试消息", "SecondaryTestMessage")
	var secondary_send := Button.new()
	secondary_send.name = "SecondaryTest"
	_bind_caption(secondary_send, "text", "测试次要模型")
	content.add_child(secondary_send)
	secondary_send.pressed.connect(_request.bind("secondary_test"))

	_feedback = Label.new()
	_feedback.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	page.add_child(_feedback)

func _build_custom(content: VBoxContainer) -> void:
	_forms.clear()
	_custom_tabs = TabContainer.new()
	_custom_tabs.name = "LLMCustomPages"
	_custom_tabs.size_flags_vertical = Control.SIZE_EXPAND_FILL
	content.add_child(_custom_tabs)
	for index in CUSTOM_ACTORS.size():
		var actor: String = CUSTOM_ACTORS[index]
		var scroll := ScrollContainer.new()
		scroll.name = actor
		scroll.custom_minimum_size.y = 290
		scroll.horizontal_scroll_mode = ScrollContainer.SCROLL_MODE_DISABLED
		scroll.follow_focus = true
		_custom_tabs.add_child(scroll)
		_custom_tabs.set_tab_title(index, _tr(CUSTOM_NAMES[index]))
		var page := VBoxContainer.new()
		page.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		scroll.add_child(page)
		var preset: Label
		if actor != "global":
			preset = Label.new()
			preset.text = _preset_label("默认")
			page.add_child(preset)
		var form := {"prefix": _text_box(page, "前置词", 66), "suffix": _text_box(page, "后置词", 66)}
		if actor == "global":
			var mode := OptionButton.new()
			for caption in BACKGROUND_CAPTIONS:
				mode.add_item(_tr(caption))
			_row(page, "后台 API 策略", mode)
			var retry := CheckBox.new()
			_bind_caption(retry, "text", "API 报错时自动重试 1 次")
			page.add_child(retry)
			form["background_api_mode"] = mode
			form["auto_retry_on_error"] = retry
			form["system_prompts"] = {}
			for key in PROMPT_LABELS:
				form.system_prompts[key] = _text_box(page, PROMPT_LABELS[key], 94)
		else:
			form["active_preset"] = preset
			for key in PERSONA_LABELS:
				form[key] = _text_box(page, PERSONA_LABELS[key], 52 if key == "archetype" else 85)
			if actor == "rival":
				form["personality_presets"] = {}
				for key in RIVAL_PRESETS:
					form.personality_presets[key] = _text_box(page, "对手分支 · " + key, 74)
				var generate := Button.new()
				_bind_caption(generate, "text", "AI 自动生成对手人设")
				generate.pressed.connect(_custom_request.bind("custom_generate_rival"))
				page.add_child(generate)
			form["long_term"] = _text_box(page, "长期记忆", 85)
			form["summaries"] = _text_box(page, "往日摘要", 110)
			form["today"] = _text_box(page, "今日流水", 110)
			form["memory"] = form.today
		form["revision"] = ""
		form["memory_revisions"] = {}
		form["baseline"] = {}
		form["legacy"] = false
		_forms[actor] = form
	var save := Button.new()
	save.name = "LLMSaveCustom"
	_bind_caption(save, "text", "保存")
	save.pressed.connect(_custom_request.bind("custom_save"))
	content.add_child(save)
	_reset_button = Button.new()
	_update_reset_caption()
	_reset_button.pressed.connect(_custom_request.bind("custom_reset"))
	content.add_child(_reset_button)
	_custom_tabs.tab_changed.connect(func(_index):
		_update_reset_caption()
		_custom_request("custom_status"))
	_custom_feedback = Label.new()
	_custom_feedback.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	content.add_child(_custom_feedback)

func _update_reset_caption() -> void:
	if is_instance_valid(_reset_button):
		_reset_button.text = _tr("恢复默认" if _custom_tabs.current_tab == 0 else "恢复该角色默认")

func _text_box(content: VBoxContainer, caption: String, height: float) -> TextEdit:
	var field := TextEdit.new()
	field.name = caption
	field.wrap_mode = TextEdit.LINE_WRAPPING_BOUNDARY
	field.custom_minimum_size.y = height
	_row(content, caption, field)
	return field

func _row(parent: Container, caption: String, field: Control) -> void:
	var row := HBoxContainer.new()
	var label := Label.new()
	_bind_caption(label, "text", caption)
	label.custom_minimum_size.x = 128
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	row.add_child(label)
	field.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(field)
	parent.add_child(row)

func _field(parent: Container, caption: String, placeholder: String, node_name: String = "") -> LineEdit:
	var field := LineEdit.new()
	field.name = {"接口地址": "Endpoint", "API Key": "APIKey", "测试对话": "TestMessage"}[caption] if node_name.is_empty() else node_name
	if not placeholder.is_empty():
		_bind_caption(field, "placeholder_text", placeholder)
	_row(parent, caption, field)
	return field

func _request(operation: String) -> void:
	if _syncing or not _pending.is_empty():
		return
	var secondary := operation.begins_with("secondary_")
	var picker := _secondary_model if secondary else _model
	var model := "" if picker.selected < (1 if secondary else 0) else picker.get_item_text(picker.selected)
	var request := {"operation": operation, "address": _secondary_address.text if secondary else _address.text,
		"api_key": "", "model": model, "message": ""}
	if operation in ["connect", "test", "secondary_connect", "secondary_test"]:
		request.api_key = _secondary_key.text if secondary else _key.text
	if operation in ["test", "secondary_test"]:
		request.message = _secondary_test.text if secondary else _test.text
	_send(request)

func _custom_request(operation: String) -> void:
	if not is_instance_valid(_custom_tabs):
		return
	var actor: String = CUSTOM_ACTORS[_custom_tabs.current_tab]
	if not _pending.is_empty():
		if operation != "custom_status":
			_queued_custom = {"operation": operation, "actor": actor}
		return
	_send_custom(operation, actor)

func _send_custom(operation: String, actor: String, quiet: bool = false) -> void:
	var form: Dictionary = _forms[actor]
	if operation == "custom_save" and form.baseline.is_empty():
		operation = "custom_status"
	var request := {"operation": operation, "actor": actor}
	_pending_values = _form_values(form)
	if operation == "custom_save":
		request.merge(_changes(_pending_values, form.baseline))
		if form.has("memory"):
			request["revision"] = form.revision
			if form.legacy:
				request["memory"] = form.memory.text
			else:
				request["memory_revisions"] = form.memory_revisions
	elif operation == "custom_generate_rival" and _rival_context.is_valid():
		request["rival_context"] = _rival_context.call()
	_next_custom_refresh = Time.get_ticks_msec() + 750
	_send(request, quiet)

func _form_values(form: Dictionary) -> Dictionary:
	var values := {"prefix": form.prefix.text, "suffix": form.suffix.text}
	for key in PERSONA_LABELS:
		if form.has(key):
			values[key] = form[key].text
	if form.has("memory"):
		values["long_term"] = form.long_term.text
		if form.legacy:
			values["memory"] = form.memory.text
		else:
			values["summaries"] = form.summaries.text
			values["today"] = form.today.text
	else:
		values["background_api_mode"] = BACKGROUND_MODES[form.background_api_mode.selected]
		values["auto_retry_on_error"] = form.auto_retry_on_error.button_pressed
	for group in MAP_FIELDS:
		if form.has(group):
			values[group] = {}
			for key in form[group]:
				values[group][_tr(key) if group == "personality_presets" else key] = form[group][key].text
	return values

func _changes(values: Dictionary, baseline: Dictionary) -> Dictionary:
	var changed := {}
	for key in values:
		if values[key] is Dictionary:
			var fields := _changes(values[key], baseline.get(key, {}))
			if not fields.is_empty():
				changed[key] = fields
		elif values[key] != baseline.get(key):
			changed[key] = values[key]
	return changed

func _populate_custom(form: Dictionary, values: Dictionary) -> void:
	for key in values:
		if not form.has(key):
			continue
		if key in MAP_FIELDS:
			for field in form[key]:
				var id := _tr(field) if key == "personality_presets" else str(field)
				if values[key].has(id) and form[key][field].text != values[key][id]:
					form[key][field].text = values[key][id]
		elif key == "active_preset":
			form[key].text = _preset_label(values[key])
		elif key == "background_api_mode":
			form[key].select(maxi(0, BACKGROUND_MODES.find(values[key])))
		elif key == "auto_retry_on_error":
			form[key].set_pressed_no_signal(values[key])
		elif form[key] is TextEdit and (key != "memory" or form.legacy) and form[key].text != values[key]:
			form[key].text = values[key]

func _refresh_visible_custom() -> void:
	if not is_instance_valid(_custom_tabs) or not _custom_tabs.is_visible_in_tree() or Time.get_ticks_msec() < _next_custom_refresh:
		return
	var actor: String = CUSTOM_ACTORS[_custom_tabs.current_tab]
	_send_custom("custom_status", actor, true)

func _send(request: Dictionary, quiet: bool = false) -> void:
	_pending = str(Time.get_ticks_usec())
	_pending_actor = request.get("actor", "")
	_pending_operation = request.operation
	_pending_quiet = quiet
	_pending_language = _language
	request["language"] = _language
	request["id"] = _pending
	var feedback := _feedback if _pending_actor.is_empty() else _custom_feedback
	var target := _directory.path_join("api_settings_request.json")
	var file := FileAccess.open(target + ".tmp", FileAccess.WRITE)
	if file == null:
		feedback.text = _tr("无法向 Debugger 发送设置请求。")
		_pending = ""
		return
	file.store_string(JSON.stringify(request))
	file.close()
	if DirAccess.rename_absolute(target + ".tmp", target) != OK:
		feedback.text = _tr("无法向 Debugger 发送设置请求。")
		_pending = ""
	elif not quiet:
		feedback.text = _tr("正在处理…")

func poll() -> void:
	if _pending.is_empty():
		_refresh_visible_custom()
		return
	var path := _directory.path_join("api_settings_" + _pending + ".json")
	if not FileAccess.file_exists(path):
		return
	var reply = JSON.parse_string(FileAccess.get_file_as_string(path))
	DirAccess.remove_absolute(path)
	_pending = ""
	if _pending_language != _language or not reply is Dictionary or not is_instance_valid(_api_page):
		return
	if not _pending_actor.is_empty():
		var message: String = reply.get("message", "")
		if not message.is_empty() or _custom_feedback.text == _tr("正在处理…"):
			_custom_feedback.text = message
		var form: Dictionary = _forms[_pending_actor]
		var custom: Dictionary = reply.get("custom", {})
		if not custom.is_empty():
			var baseline: Dictionary = form.baseline if _pending_operation == "custom_status" else _pending_values
			var draft := _changes(_form_values(form), baseline) if not baseline.is_empty() else {}
			if not _pending_quiet and form.get("reload_on_status", false):
				draft.clear()
				form.erase("reload_on_status")
			var previous_revision: String = form.revision
			var previous_revisions: Dictionary = form.memory_revisions
			form.legacy = custom.has("memory") and not custom.has("today")
			form.revision = custom.get("revision", "")
			form.memory_revisions = custom.get("memory_revisions", {})
			var clean := _form_values(form)
			for key in clean:
				if custom.has(key):
					clean[key] = custom[key]
			form.baseline = clean
			var display_values := clean.duplicate(true)
			for key in draft:
				if key in MAP_FIELDS:
					display_values[key].merge(draft[key], true)
				elif display_values.has(key):
					display_values[key] = draft[key]
			if custom.has("active_preset"):
				display_values["active_preset"] = custom.active_preset
			_populate_custom(form, display_values)
			if _pending_operation in ["custom_status", "custom_save", "custom_reset"]:
				if form.legacy and (draft.has("memory") or draft.has("long_term")):
					form.revision = previous_revision
				for key in MEMORY_TIERS:
					if draft.has(key) and previous_revisions.has(key):
						form.memory_revisions[key] = previous_revisions[key]
		elif (message.begins_with("当前记忆已更新") or message.begins_with("Memory has changed")) and _pending_operation == "custom_save":
			form["reload_on_status"] = true
		var generated: Dictionary = reply.get("generated", {})
		for key in ["bio", "speech_style", "relationship_guide"]:
			if not str(generated.get(key, "")).is_empty():
				form[key].text = generated[key]
		if not _queued_custom.is_empty():
			var queued := _queued_custom
			_queued_custom = {}
			_send_custom(queued.operation, queued.actor)
		elif CUSTOM_ACTORS[_custom_tabs.current_tab] != _pending_actor:
			_custom_request("custom_status")
		return
	_feedback.text = reply.get("message", "")
	var settings: Dictionary = reply.get("settings", {})
	if settings.is_empty():
		return
	_syncing = true
	if _pending_operation in ["status", "connect", "select"]:
		_address.text = settings.address
		_key.clear()
		_key.placeholder_text = _tr("已保存，留空沿用") if settings.has_key else ""
		_model.clear()
		for model in settings.models:
			_model.add_item(model)
			if model == settings.model:
				_model.select(_model.item_count - 1)
	if _pending_operation in ["status", "secondary_connect", "secondary_select"]:
		_secondary_address.text = settings.get("secondary_address", "")
		_secondary_key.clear()
		_secondary_key.placeholder_text = _tr("已保存，留空沿用") if settings.get("secondary_has_key", false) else ""
		_secondary_model.clear()
		_secondary_model.add_item(_tr("跟随主模型"))
		var models: Array = settings.get("secondary_models", [])
		if models.is_empty() and _secondary_address.text.strip_edges().is_empty():
			models = settings.models
		var selected: String = settings.get("secondary_model", "")
		if not selected.is_empty() and not models.has(selected):
			models = models + [selected]
		for model in models:
			_secondary_model.add_item(model)
			if model == selected:
				_secondary_model.select(_secondary_model.item_count - 1)
	_syncing = false

extends RefCounted
## Extend the original options tabs with API and custom prompt pages.

const CUSTOM_ACTORS := ["global", "marisa", "sanae", "reimu", "sakuya", "rival"]
const CUSTOM_NAMES := ["全局", "魔理沙", "早苗", "灵梦", "咲夜", "对手"]
const BACKGROUND_MODES := ["important_only", "all", "template_only"]
const PROMPT_LABELS := {"heroine": "女主系统提示词", "rival": "对手系统提示词", "background": "后台行动记忆提示词",
	"daily_summary": "每日摘要提示词", "long_term_merge": "长期记忆合并提示词"}
const PERSONA_LABELS := {"archetype": "性格定位", "bio": "人物简介与背景", "speech_style": "说话风格与称呼",
	"relationship_guide": "关系阶段行为指引", "capabilities": "自定义能力 / 附加规则"}
const RIVAL_PRESETS := ["旁观", "病弱", "温柔", "强势"]
const MEMORY_TIERS := ["long_term", "summaries", "today"]
const MAP_FIELDS := ["system_prompts", "personality_presets"]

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

func _init(directory: String, rival_context: Callable = Callable()) -> void:
	_directory = directory
	_rival_context = rival_context

func attach(options: Control) -> void:
	if not is_instance_valid(options):
		return
	var tabs: Container = options.get("_page_tabs")
	if not is_instance_valid(tabs) or tabs.has_node("LLMAPISettings"):
		return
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
	button.text = caption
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
	primary_title.text = "主模型（前台对话）"
	content.add_child(primary_title)
	_address = _field(content, "接口地址", "https://接口地址/v1")
	_key = _field(content, "API Key", "")
	_key.secret = true
	_model = OptionButton.new()
	_row(content, "模型", _model)
	_model.item_selected.connect(func(_index): _request("select"))
	var connect_button := Button.new()
	connect_button.text = "连接并获取模型"
	content.add_child(connect_button)
	connect_button.pressed.connect(_request.bind("connect"))
	_test = _field(content, "测试对话", "输入一条测试消息")
	var send := Button.new()
	send.text = "发送测试"
	content.add_child(send)
	send.pressed.connect(_request.bind("test"))

	content.add_child(HSeparator.new())
	var secondary_title := Label.new()
	secondary_title.text = "次要模型（后台 / 总结，留空复用主接口）"
	secondary_title.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	content.add_child(secondary_title)
	_secondary_address = _field(content, "次要接口地址", "留空复用主接口", "SecondaryEndpoint")
	_secondary_key = _field(content, "次要 API Key", "", "SecondaryAPIKey")
	_secondary_key.secret = true
	_secondary_model = OptionButton.new()
	_secondary_model.name = "SecondaryModel"
	_secondary_model.add_item("跟随主模型")
	_row(content, "次要模型", _secondary_model)
	_secondary_model.item_selected.connect(func(_index): _request("secondary_select"))
	var secondary_connect := Button.new()
	secondary_connect.name = "SecondaryConnect"
	secondary_connect.text = "连接并获取次要模型"
	content.add_child(secondary_connect)
	secondary_connect.pressed.connect(_request.bind("secondary_connect"))
	_secondary_test = _field(content, "次要测试对话", "输入一条测试消息", "SecondaryTestMessage")
	var secondary_send := Button.new()
	secondary_send.name = "SecondaryTest"
	secondary_send.text = "测试次要模型"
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
		_custom_tabs.set_tab_title(index, CUSTOM_NAMES[index])
		var page := VBoxContainer.new()
		page.size_flags_horizontal = Control.SIZE_EXPAND_FILL
		scroll.add_child(page)
		var preset: Label
		if actor != "global":
			preset = Label.new()
			preset.text = "当前局内预设：默认"
			page.add_child(preset)
		var form := {"prefix": _text_box(page, "前置词", 66), "suffix": _text_box(page, "后置词", 66)}
		if actor == "global":
			var mode := OptionButton.new()
			for caption in ["仅重要互动调用 API", "全部后台行动都调用 API", "仅本地模板"]:
				mode.add_item(caption)
			_row(page, "后台 API 策略", mode)
			var retry := CheckBox.new()
			retry.text = "API 报错时自动重试 1 次"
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
				generate.text = "AI 自动生成对手人设"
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
	save.text = "保存"
	save.pressed.connect(_custom_request.bind("custom_save"))
	content.add_child(save)
	var reset := Button.new()
	reset.text = "恢复默认"
	reset.pressed.connect(_custom_request.bind("custom_reset"))
	content.add_child(reset)
	_custom_tabs.tab_changed.connect(func(index):
		reset.text = "恢复默认" if index == 0 else "恢复该角色默认"
		_custom_request("custom_status"))
	_custom_feedback = Label.new()
	_custom_feedback.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	content.add_child(_custom_feedback)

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
	label.text = caption
	label.custom_minimum_size.x = 128
	label.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	row.add_child(label)
	field.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(field)
	parent.add_child(row)

func _field(parent: Container, caption: String, placeholder: String, node_name: String = "") -> LineEdit:
	var field := LineEdit.new()
	field.name = {"接口地址": "Endpoint", "API Key": "APIKey", "测试对话": "TestMessage"}[caption] if node_name.is_empty() else node_name
	field.placeholder_text = placeholder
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
				values[group][key] = form[group][key].text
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
				if values[key].has(field) and form[key][field].text != values[key][field]:
					form[key][field].text = values[key][field]
		elif key == "active_preset":
			form[key].text = "当前局内预设：" + values[key]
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
	request["id"] = _pending
	var feedback := _feedback if _pending_actor.is_empty() else _custom_feedback
	var target := _directory.path_join("api_settings_request.json")
	var file := FileAccess.open(target + ".tmp", FileAccess.WRITE)
	if file == null:
		feedback.text = "无法向 Debugger 发送设置请求。"
		_pending = ""
		return
	file.store_string(JSON.stringify(request))
	file.close()
	if DirAccess.rename_absolute(target + ".tmp", target) != OK:
		feedback.text = "无法向 Debugger 发送设置请求。"
		_pending = ""
	elif not quiet:
		feedback.text = "正在处理…"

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
	if not reply is Dictionary or not is_instance_valid(_api_page):
		return
	if not _pending_actor.is_empty():
		var message: String = reply.get("message", "")
		if not message.is_empty() or _custom_feedback.text == "正在处理…":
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
		elif message.begins_with("当前记忆已更新") and _pending_operation == "custom_save":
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
		_key.placeholder_text = "已保存，留空沿用" if settings.has_key else ""
		_model.clear()
		for model in settings.models:
			_model.add_item(model)
			if model == settings.model:
				_model.select(_model.item_count - 1)
	if _pending_operation in ["status", "secondary_connect", "secondary_select"]:
		_secondary_address.text = settings.get("secondary_address", "")
		_secondary_key.clear()
		_secondary_key.placeholder_text = "已保存，留空沿用" if settings.get("secondary_has_key", false) else ""
		_secondary_model.clear()
		_secondary_model.add_item("跟随主模型")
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

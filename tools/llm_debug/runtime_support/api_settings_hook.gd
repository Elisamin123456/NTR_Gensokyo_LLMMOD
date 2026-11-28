extends RefCounted
## Extend the original options tabs with API and custom prompt pages.

const CUSTOM_ACTORS := ["global", "marisa", "sanae", "reimu", "sakuya"]
const CUSTOM_NAMES := ["全局", "魔理沙", "早苗", "灵梦", "咲夜"]

var _directory: String
var _api_page: VBoxContainer
var _custom_page: VBoxContainer
var _custom_tabs: TabContainer
var _custom_feedback: Label
var _forms := {}
var _pending_actor := ""
var _address: LineEdit
var _key: LineEdit
var _model: OptionButton
var _test: LineEdit
var _feedback: Label
var _mode: CheckButton
var _pending := ""
var _syncing := false

func _init(directory: String) -> void:
	_directory = directory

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

func _build_api(content: VBoxContainer) -> void:
	_address = _field(content, "接口地址", "https://接口地址/v1")
	_key = _field(content, "API Key", "")
	_key.secret = true
	_model = OptionButton.new()
	_row(content, "模型", _model)
	_model.item_selected.connect(func(_index): _request("select"))
	_mode = CheckButton.new()
	_mode.text = "调用API"
	content.add_child(_mode)
	_mode.toggled.connect(func(_value): _request("mode"))
	var connect_button := Button.new()
	connect_button.text = "连接并获取模型"
	content.add_child(connect_button)
	connect_button.pressed.connect(_request.bind("connect"))
	_test = _field(content, "测试对话", "输入一条测试消息")
	var send := Button.new()
	send.text = "发送测试"
	content.add_child(send)
	send.pressed.connect(_request.bind("test"))
	_feedback = Label.new()
	_feedback.autowrap_mode = TextServer.AUTOWRAP_WORD_SMART
	content.add_child(_feedback)

func _build_custom(content: VBoxContainer) -> void:
	_forms.clear()
	_custom_tabs = TabContainer.new()
	_custom_tabs.name = "LLMCustomPages"
	content.add_child(_custom_tabs)
	for index in CUSTOM_ACTORS.size():
		var actor: String = CUSTOM_ACTORS[index]
		var page := VBoxContainer.new()
		page.name = actor
		_custom_tabs.add_child(page)
		_custom_tabs.set_tab_title(index, CUSTOM_NAMES[index])
		var form := {"prefix": _text_box(page, "前置词", 66), "suffix": _text_box(page, "后置词", 66)}
		if actor != "global":
			form["memory"] = _text_box(page, "当前记忆", 185)
		form["revision"] = ""
		_forms[actor] = form
	_custom_tabs.tab_changed.connect(func(_index): _custom_request("custom_status"))
	var save := Button.new()
	save.name = "LLMSaveCustom"
	save.text = "保存"
	save.pressed.connect(_custom_request.bind("custom_save"))
	content.add_child(save)
	_custom_feedback = Label.new()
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
	label.custom_minimum_size.x = 94
	row.add_child(label)
	field.size_flags_horizontal = Control.SIZE_EXPAND_FILL
	row.add_child(field)
	parent.add_child(row)

func _field(parent: Container, caption: String, placeholder: String) -> LineEdit:
	var field := LineEdit.new()
	field.name = {"接口地址": "Endpoint", "API Key": "APIKey", "测试对话": "TestMessage"}[caption]
	field.placeholder_text = placeholder
	_row(parent, caption, field)
	return field

func _request(operation: String) -> void:
	if _syncing or not _pending.is_empty():
		return
	var model := "" if _model.selected < 0 else _model.get_item_text(_model.selected)
	var request := {"operation": operation, "address": _address.text,
		"api_key": _key.text if operation == "connect" or operation == "test" else "",
		"model": model, "call_api": _mode.button_pressed, "message": _test.text if operation == "test" else ""}
	_send(request)

func _custom_request(operation: String) -> void:
	if not _pending.is_empty() or not is_instance_valid(_custom_tabs):
		return
	var actor: String = CUSTOM_ACTORS[_custom_tabs.current_tab]
	var form: Dictionary = _forms[actor]
	var request := {"operation": operation, "actor": actor}
	if operation == "custom_save":
		request.merge({"prefix": form.prefix.text, "suffix": form.suffix.text, "revision": form.revision,
			"memory": form.memory.text if form.has("memory") else ""})
	_send(request)

func _send(request: Dictionary) -> void:
	_pending = str(Time.get_ticks_usec())
	_pending_actor = request.get("actor", "")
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
	DirAccess.rename_absolute(target + ".tmp", target)
	feedback.text = "正在处理…"

func poll() -> void:
	if _pending.is_empty():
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
		_custom_feedback.text = reply.get("message", "")
		var custom: Dictionary = reply.get("custom", {})
		if not custom.is_empty():
			var form: Dictionary = _forms[custom.actor]
			form.prefix.text = custom.prefix
			form.suffix.text = custom.suffix
			if form.has("memory"):
				form.memory.text = custom.memory
				form.revision = custom.revision
		if CUSTOM_ACTORS[_custom_tabs.current_tab] != _pending_actor:
			_custom_request("custom_status")
		return
	_feedback.text = reply.get("message", "")
	var settings: Dictionary = reply.get("settings", {})
	if settings.is_empty():
		return
	_syncing = true
	_address.text = settings.address
	_key.clear()
	_key.placeholder_text = "已保存，留空沿用" if settings.has_key else ""
	_model.clear()
	for model in settings.models:
		_model.add_item(model)
		if model == settings.model:
			_model.select(_model.item_count - 1)
	_mode.set_pressed_no_signal(settings.call_api)
	_syncing = false

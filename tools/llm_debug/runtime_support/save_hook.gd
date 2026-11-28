extends RefCounted
## Key a Mod checkpoint to the exact native slot and bytes.

const LOAD_NOTICE := "―― ロードした ――"
const SAVE_FILE := "^save_(auto|0|[1-9][0-9]?|100)\\.json$"
var _gs: Node
var _known: Dictionary = {}
var _loaded_notice: Array = [LOAD_NOTICE]
var _pattern := RegEx.create_from_string(SAVE_FILE)
var _menu: Node
var _loaded := false
var _hint: Callable
var _saved: Callable
var _force := false
var _next_scan := 0
var _save_directory := ""

func _init(gs: Node, hint: Callable, saved: Callable) -> void:
	_gs = gs
	_hint = hint
	_saved = saved
	if ResourceLoader.exists("res://scripts/save_slots.gd"):
		var slots: Script = load("res://scripts/save_slots.gd")
		var sample: String = slots.call("save_path", 1)
		_save_directory = sample.get_base_dir()
	for language in ["zh_CN", "en", "ko"]:
		var text := FileAccess.get_file_as_string("res://data/i18n/%s.json" % language) if FileAccess.file_exists("res://data/i18n/%s.json" % language) else ""
		var table = JSON.parse_string(text) if not text.is_empty() else null
		if table is Dictionary and table.get(LOAD_NOTICE) is String:
			_loaded_notice.append(table[LOAD_NOTICE])
	for path in _paths():
		_known[path] = [FileAccess.get_modified_time(path), FileAccess.get_sha256(path)]

func attach_menu(menu: Node) -> void:
	_menu = menu
	if menu != null:
		menu.connect("loaded", func(): _loaded = true)

func _bind_slots() -> void:
	if not is_instance_valid(_menu):
		return
	var buttons: Dictionary = _menu.get("_buttons")
	for slot in buttons:
		var button: Button = buttons[slot]
		var handler := _picked.bind(int(slot))
		if not button.pressed.is_connected(handler):
			button.pressed.connect(handler)

func _picked(slot: int) -> void:
	if _loaded:
		_hint.call("auto" if slot == -1 else str(slot))
	else:
		# A failed load leaves the file unchanged; poll below still requires a new digest.
		_saved.call("auto" if slot == -1 else str(slot))
	_loaded = false
	_force = true

func _paths() -> Array[String]:
	var paths: Array[String] = []
	if _save_directory.is_empty():
		return paths
	for name in DirAccess.get_files_at(_save_directory):
		if _pattern.search(name) != null:
			paths.append(_save_directory.path_join(name))
	return paths

func _read(path: String) -> Dictionary:
	var bytes := FileAccess.get_file_as_bytes(path)
	if bytes.is_empty():
		return {}
	var raw = JSON.parse_string(bytes.get_string_from_utf8())
	if not raw is Dictionary or not raw.get("log") is Array:
		return {}
	var hash := HashingContext.new()
	hash.start(HashingContext.HASH_SHA256)
	hash.update(bytes)
	var digest := hash.finish().hex_encode()
	return {"raw": raw, "digest": digest, "key": (ProjectSettings.globalize_path(path) + "|" + digest).sha256_text(),
		"slot": path.get_file().trim_prefix("save_").trim_suffix(".json")}

func _state_key(value: Dictionary, for_load: bool) -> String:
	var clean := value.duplicate()
	for name in ["log", "log_refused", "saved_at", "summary"]:
		clean.erase(name)
	if for_load:
		# The original load resets RNG even when the saved gameplay state matches.
		clean.erase("rng_seed")
		clean.erase("rng_state")
	return JSON.stringify(JSON.parse_string(JSON.stringify(clean)))

func candidates(state: Dictionary, log: Array) -> Array:
	var matches: Array = []
	if log.is_empty() or not _loaded_notice.has(log[-1]):
		return matches
	var prefix := log.slice(0, -1)
	var sig := _state_key(state, true)
	for path in _paths():
		var file := _read(path)
		if file.is_empty() or _state_key(file.raw, true) != sig:
			continue
		var saved: Array = file.raw.log
		if prefix == saved or (not saved.is_empty() and log.size() == saved.size() and prefix == saved.slice(1)):
			matches.append({"key": file.key, "slot": file.slot})
	return matches

func poll(force: bool, explicit_slot: String = "", only_special: bool = false) -> Array:
	_bind_slots()
	var found: Array = []
	var now := Time.get_ticks_msec()
	force = force or _force
	if not force and now < _next_scan:
		return found
	_force = false
	_next_scan = now + 100
	var sig := ""
	for path in _paths():
		var special := path.get_file() in ["save_auto.json", "save_0.json"]
		if only_special and not special:
			continue
		var modified := FileAccess.get_modified_time(path)
		var old: Array = _known.get(path, [-1, ""])
		if modified == old[0] and not force:
			if not special or FileAccess.get_sha256(path) == old[1]:
				continue
		var file := _read(path)
		if file.is_empty():
			continue
		_known[path] = [modified, file.digest]
		if file.digest == old[1]:
			continue
		if file.slot != explicit_slot:
			if file.slot not in ["auto", "0"]:
				continue
			# A copied file is not evidence of a new dialogue checkpoint.
			var copied := false
			for other in _known:
				if other != path and _known[other][1] == file.digest:
					copied = true
					break
			if copied:
				continue
		if sig.is_empty():
			sig = _state_key(_gs.get("state").call("to_dict"), false)
		if _state_key(file.raw, false) == sig:
			found.append({"record_type": "checkpoint", "key": file.key, "slot": file.slot})
	return found

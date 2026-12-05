extends RefCounted
## Cache the original game's local prompt labels through its own resource API.

static func configure_save_mode(mode: String, custom_dir: String = "") -> bool:
	var save_dir: Script = load("res://scripts/save_dir.gd")
	save_dir.call("setup", false)
	if not custom_dir.is_empty():
		var normalized := custom_dir.replace("\\", "/")
		if not normalized.ends_with("/"):
			normalized += "/"
		if DirAccess.make_dir_recursive_absolute(normalized) != OK:
			push_error("Cannot open shared save directory: " + normalized)
			return false
		save_dir.set("base", normalized)
		save_dir.call("_apply")
		return true
	if mode == "debug":
		# The previous bundled runtime used this dev-run folder for --autoplay.
		var base := "user://dev_runs/d41d8cd9/"
		if DirAccess.make_dir_recursive_absolute(ProjectSettings.globalize_path(base)) != OK:
			push_error("Cannot open the existing Mod debug save directory")
			return false
		save_dir.set("base", base)
		save_dir.call("_apply")
	return true

static func copy_prompt_data(directory: String) -> bool:
	var paths := ["expressions.json", "rooms.json", "i18n/zh_CN.json"]
	for name in DirAccess.get_files_at("res://data/characters"):
		if name.get_extension() == "json":
			paths.append("characters/" + name)
	if paths.size() == 3:
		push_error("Original character data is missing")
		return false
	for optional in ["en.json", "en/traits.json", "en/rival.json", "zh_CN/traits.json", "zh_CN/rival.json"]:
		var path: String = "i18n/" + optional
		if FileAccess.file_exists("res://data/" + path):
			paths.append(path)
	for path in paths:
		var source := FileAccess.open("res://data/" + path, FileAccess.READ)
		var target := directory.path_join(path)
		if source == null or DirAccess.make_dir_recursive_absolute(target.get_base_dir()) != OK:
			push_error("Cannot read or stage prompt data: " + path)
			return false
		var output := FileAccess.open(target, FileAccess.WRITE)
		if output == null or not output.store_buffer(source.get_buffer(source.get_length())):
			push_error("Cannot cache prompt data: " + path)
			return false
		output.close()
	var ready := FileAccess.open(directory.path_join(".ready"), FileAccess.WRITE)
	if ready == null:
		return false
	ready.close()
	return true

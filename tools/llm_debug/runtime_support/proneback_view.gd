extends Control
## The shipped game omits this development-only gallery prototype.
## Keep it unavailable while allowing the debug UI to initialize.

var effects_enabled := false
var tau := 0.0

static func has_cg(_id: String) -> bool:
	return false

func running_check() -> void:
	set_process(false)

func show_pn(_id: String, _moving: bool, _shadow: bool) -> void:
	hide()

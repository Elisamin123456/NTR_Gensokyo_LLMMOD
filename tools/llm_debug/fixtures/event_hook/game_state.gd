extends Node
## Synthetic fixture only. This is not the original game's GameState.

signal state_changed
signal message_added(text)
signal cue(kind: String, arg: String, who: String)
signal game_over

class FixtureState extends RefCounted:
	var fields := {
		"day": 1, "ap": 5, "rng_seed": "fixture-seed", "rng_state": "fixture-rng",
		"heroines": {"fixture_entity": {"pc": {"affection": 10}}}
	}
	func to_dict() -> Dictionary:
		return fields

var state := FixtureState.new()
var log: Array = []
var refused_lines: Dictionary = {}
var reaction: Dictionary = {}
var param_deltas: Dictionary = {}
var last_cues: Array = []

func fixture_event() -> void:
	state.fields.ap -= 1
	state.fields.heroines.fixture_entity.pc.affection += 2
	if state.fields.ap == 4:
		refused_lines["fixture event"] = true
	else:
		refused_lines.clear()
	log.append("fixture event")
	message_added.emit("fixture event")
	last_cues = [{"kind": "command", "arg": "fixture", "who": "fixture_entity"}]
	state_changed.emit()
	cue.emit("command", "fixture", "fixture_entity")

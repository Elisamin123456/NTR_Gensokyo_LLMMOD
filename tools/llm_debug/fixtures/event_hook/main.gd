extends Control
## Drives fake values in a standalone fixture, never original-game actions.

class FixtureCommandBar extends Node:
	signal command_pressed(command: Dictionary)

var command_bar := FixtureCommandBar.new()
var target := "fixture_entity"

func _ready() -> void:
	add_child(command_bar)
	command_bar.command_pressed.connect(_execute)
	GameState.message_added.emit("fixture boot message")
	GameState.state_changed.emit()
	await get_tree().process_frame
	await get_tree().process_frame
	for step in [1, 2]:
		command_bar.command_pressed.emit({"id": "fixture", "effect": {"affection": 2}, "step": step})
	GameState.state_changed.emit()
	await get_tree().process_frame
	await get_tree().process_frame
	get_tree().quit()

func _execute(_command: Dictionary) -> void:
	GameState.fixture_event()

"""Contract tests against the original cmd.json / result.json bridge format."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

from .core import Scope, clean_snapshot
from .game_debug import GameDebugChannel, LaunchProfile, inspect_engine


class GameDebugTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.profile = LaunchProfile(engine="Godot.exe", project=str(self.root), bridge_dir=str(self.root / "bridge"))
        self.channel = GameDebugChannel(self.profile)

    def fixture(self):
        result = {"done": 0, "stopped": "ready", "log": ["debug log"], "state": {
            "day": 2, "slot": "noon", "ap": 4, "pc": {"room": "lounge"},
            "heroines": {"reimu": {"pc": {"relation": "friend", "affection": 45, "mood": 60, "pleasure": 0},
                "self": {"loneliness": 5, "lust": 10}, "knowledge": 100},
                "other": {"secret": "not-for-model"}}}}
        self.channel.directory.mkdir(parents=True)
        (self.channel.directory / "result.json").write_text(json.dumps(result), encoding="utf-8")
        return result

    def test_command_keeps_project_path_and_game_args_separate_without_shell(self):
        self.profile.project = str(self.root / "带 空格 的解包目录")
        self.profile.headless = True
        command = self.profile.command()
        self.assertEqual(command[:3], ["Godot.exe", "--path", str(Path(self.profile.project).resolve())])
        self.assertIn("--headless", command)
        self.assertTrue(command[command.index("--") + 1].startswith("--autoplay="))

    def test_main_pack_can_be_selected_instead_of_project_directory(self):
        pack = self.root / "game.pck"
        pack.touch()
        self.profile.project = str(pack)
        self.assertEqual(self.profile.command()[1], "--main-pack")

    def test_mod_play_uses_a_bridge_without_game_args_that_disable_sound(self):
        from .release_entry import profile_for

        play = profile_for(self.root, "play")
        debug = profile_for(self.root, "debug").command()
        self.assertNotIn("--", play.command())
        self.assertTrue(debug[debug.index("--") + 1].startswith("--autoplay="))
        launch = Mock()
        channel = GameDebugChannel(play, popen=launch)
        with patch("tools.llm_debug.game_debug.inspect_engine", return_value={"path_overrides": True}):
            channel.launch()
        self.addCleanup(channel.stop)
        self.assertEqual(launch.call_args.kwargs["env"]["LLM_MOD_BRIDGE_DIR"], str(channel.directory))

    def test_refresh_only_sends_empty_action_list(self):
        self.channel.request_snapshot()
        self.assertEqual((self.channel.directory / "cmd.json").read_text(), "[]")
        self.assertFalse((self.channel.directory / "cmd.json.tmp").exists())

    def test_original_dump_projects_only_the_selected_entity_and_does_not_mutate_it(self):
        original = self.fixture()
        snapshot = self.channel.snapshot(Scope("save", "branch", "reimu"))
        self.assertEqual(snapshot["entity"]["stats"]["affection"], 45)
        self.assertEqual(snapshot["entity"]["knowledge"], [])
        self.assertEqual(snapshot["tags"], [])
        self.assertNotIn("not-for-model", json.dumps(snapshot))
        self.assertEqual(self.channel.read_result(), original)
        clean_snapshot(snapshot)

    def test_process_control_is_scoped_to_the_process_created_by_this_adapter(self):
        process = Mock(pid=123)
        process.poll.return_value = None
        popen = Mock(return_value=process)
        self.channel.popen = popen
        self.profile.environment = {"APPDATA": str(self.root / "isolated-appdata")}
        with patch("tools.llm_debug.game_debug.inspect_engine", return_value={"path_overrides": True}):
            self.assertEqual(self.channel.launch(), 123)
        self.assertNotIn("shell", popen.call_args.kwargs)
        self.assertEqual(popen.call_args.kwargs["env"]["APPDATA"], str(self.root / "isolated-appdata"))
        self.channel.stop()
        process.terminate.assert_called_once()
        process.wait.assert_called_once()

    def test_unsupported_original_exe_is_not_started_as_a_game(self):
        self.channel.popen = Mock()
        with patch("tools.llm_debug.game_debug.inspect_engine", return_value={"path_overrides": False}):
            with self.assertRaises(ValueError):
                self.channel.launch()
        self.channel.popen.assert_not_called()

    def test_help_detection_and_profile_round_trip(self):
        output = Mock(stdout="Godot 4.7.2\n--path <directory>\n--main-pack <pack>\n--script <script>\n--editor <arg>\n--debug-collisions\n", stderr="", returncode=0)
        with patch("subprocess.run", return_value=output) as run:
            capabilities = inspect_engine("Godot.exe")
            self.assertTrue(capabilities["path_overrides"])
            self.assertTrue(capabilities["debug_features"])
            self.assertEqual(run.call_args.args[0], ["Godot.exe", "--help"])
        path = self.root / "profile.json"
        self.profile.save(path)
        self.assertEqual(LaunchProfile.load(path), self.profile)


if __name__ == "__main__":
    unittest.main()

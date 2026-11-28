"""Launch the original debugger bridge or the Mod's independent event bridge.

Extension points: LaunchProfile.command(), GameDebugChannel, project_snapshot().
No loader, engine patch, numerical setter, or action executor is installed here.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field, replace
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import Callable

from .core import Scope

PROJECT_ROOT = Path(__file__).resolve().parents[2]


def inspect_engine(engine: str) -> dict:
    """--help exits before game startup; it does not load the original game's autoloads."""
    result = subprocess.run([engine, "--help"], capture_output=True, encoding="utf-8",
                            errors="replace", timeout=15,
                            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
    help_text = re.sub(r"\x1b\[[0-9;]*m", "", result.stdout)
    return {"banner": help_text.splitlines()[0] if help_text else result.stderr.strip(),
            "path_overrides": "--path " in help_text and "--main-pack " in help_text,
            "script": "--script " in help_text,
            "editor": "--editor " in help_text,
            "debug_features": "--debug-collisions" in help_text,
            "exit_code": result.returncode}


@dataclass
class LaunchProfile:
    engine: str = ""
    project: str | None = str(PROJECT_ROOT)
    bridge_dir: str = str(Path(__file__).resolve().parent / ".local" / "game_bridge")
    headless: bool = False
    engine_args: list[str] = field(default_factory=lambda: ["--debug"])
    game_args: list[str] = field(default_factory=lambda: ["--lang=zh_CN"])
    environment: dict[str, str] = field(default_factory=dict)
    native_autoplay: bool = True

    def command(self) -> list[str]:
        if not self.engine:
            raise ValueError("请指定 Godot 4.7.2 编辑器或 debug 构建的 EXE；发行版 EXE 不会启用原作调试桥")
        target = []
        if self.project is not None:
            project = Path(self.project).resolve()
            target = ["--main-pack" if project.is_file() else "--path", str(project)]
        game_args = self.game_args
        if self.native_autoplay:
            game_args = ["--autoplay=" + str(Path(self.bridge_dir).resolve()), *game_args]
        return [self.engine, *target, *(["--headless"] if self.headless else []),
                *self.engine_args, *(["--", *game_args] if game_args else [])]

    def save(self, path: Path):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(asdict(self), ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Path) -> "LaunchProfile":
        if path.exists():
            return cls(**json.loads(path.read_text(encoding="utf-8")))
        return cls(engine=os.environ.get("GODOT_BIN") or shutil.which("godot") or shutil.which("godot4") or "")


def project_snapshot(result: dict, scope: Scope, project: Path) -> dict:
    """Map the original bridge's dump to the LLM v1 projection. Easy to replace."""
    state = result["state"]
    character = state["heroines"][scope.entity_id]
    definition_path = project / "data" / "characters" / (scope.entity_id + ".json")
    definition = json.loads(definition_path.read_text(encoding="utf-8-sig"), strict=False) if definition_path.is_file() else {}
    pc = character["pc"]
    own = character["self"]
    stats = {key: pc[key] for key in ("affection", "mood", "pleasure") if key in pc}
    stats.update({key: own[key] for key in ("loneliness", "lust") if key in own})
    return {
        "schema_version": 1, **vars(scope),
        "world": {"day": state["day"], "slot": state["slot"], "room": state["pc"]["room"]},
        "entity": {"name": definition.get("name", scope.entity_id), "traits": definition.get("traits", {}),
                   "stats": stats, "relation": pc["relation"], "knowledge": []},
        "action": {"id": "inspect", "source": "original_autoplay_bridge", "outcome": "observed_only"},
        "tags": [],
        "original_text": "\n".join(result.get("log", [])[-5:]),
    }


class GameDebugChannel:
    """Own one launched debug process, or attach to an existing bridge directory.

The only bridge command provided is [] (refresh the read-only dump). Add future
development operations in a separate adapter; LLM responses never reach this class.
"""
    def __init__(self, profile: LaunchProfile | None = None,
                 projector: Callable = project_snapshot, popen: Callable = subprocess.Popen):
        self.profile = profile or LaunchProfile()
        self.projector = projector
        self.popen = popen
        self.process = None
        self.stdout_file = None

    @property
    def directory(self) -> Path:
        return Path(self.profile.bridge_dir).resolve()

    def launch(self):
        if self.process is not None and self.process.poll() is None:
            raise RuntimeError("本工具已启动一个调试进程，请先停止它")
        command = self.profile.command()
        embedded = self.profile.project is None
        if not embedded and not inspect_engine(self.profile.engine)["path_overrides"]:
            raise ValueError("所选 EXE 未开放 --path/--main-pack，不能调试解包工程；请选择 Godot 编辑器/debug 构建")
        self.directory.mkdir(parents=True, exist_ok=True)
        if self.stdout_file is not None:
            self.stdout_file.close()
            self.stdout_file = None
        log = self.directory / "stdout.log"
        if embedded:
            command[1:1] = ["--log-file", str(log)]
        else:
            self.stdout_file = log.open("w", encoding="utf-8")
        target = Path(self.profile.engine if embedded else self.profile.project).resolve()
        environment = {**os.environ, **self.profile.environment}
        if not self.profile.native_autoplay:
            # User arguments activate the original game's scripted launch path.
            environment["LLM_MOD_BRIDGE_DIR"] = str(self.directory)
        self.process = self.popen(command, cwd=str(target if target.is_dir() else target.parent),
            stdout=subprocess.DEVNULL if embedded else self.stdout_file, stderr=subprocess.STDOUT,
            env=environment,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        return self.process.pid

    def stop(self):
        if self.process is not None and self.process.poll() is None:
            self.process.terminate()
            self.process.wait(timeout=5)
        if self.stdout_file is not None:
            self.stdout_file.close()
            self.stdout_file = None

    def request_snapshot(self):
        self.directory.mkdir(parents=True, exist_ok=True)
        temporary = self.directory / "cmd.json.tmp"
        temporary.write_text("[]", encoding="utf-8")
        temporary.replace(self.directory / "cmd.json")

    def read_result(self) -> dict:
        return json.loads((self.directory / "result.json").read_text(encoding="utf-8-sig"))

    def read_stdout(self) -> str:
        path = self.directory / "stdout.log"
        return path.read_text(encoding="utf-8", errors="replace")[-40000:] if path.exists() else ""

    def snapshot(self, scope: Scope) -> dict:
        target = Path(self.profile.project).resolve() if self.profile.project is not None else PROJECT_ROOT
        return self.projector(self.read_result(), scope, target if target.is_dir() else PROJECT_ROOT)

    def status(self) -> dict:
        return {"pid": self.process.pid if self.process else None,
                "exit_code": self.process.poll() if self.process else None,
                "bridge_dir": str(self.directory), "has_result": (self.directory / "result.json").exists()}

    def event_hook(self):
        from .event_hook import EventHookReader
        return EventHookReader(self.directory / "events")


def start_test_game(profile: LaunchProfile) -> GameDebugChannel:
    root = Path(profile.bridge_dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    directory = tempfile.mkdtemp(prefix="run-", dir=root)
    channel = GameDebugChannel(replace(profile, bridge_dir=directory))
    channel.launch()
    return channel

# 原作 Godot 测试环境

配置日期：2026-11-23，观察器更新于 2026-11-24。已配置官方 Godot 4.7.2 Windows x64 便携版、独立原作资源包和隔离数据目录。当前默认测试包启用事件与数值只读 Hook，详见 event_hook_debug.md。没有安装系统组件或修改全局 PATH。

## 使用

- 双击 `tools/llm_debug/run_game_test.cmd`：打开 Debug 工具并启动原作测试游戏。
- 双击 `tools/llm_debug/run_debug.cmd` 同样会打开工具并自动启动测试游戏和 Mod。
- 在游戏中推进后，Debug 左侧自动增加一条进度记录。选中事件后，通过 Event、Stats 或 IO / Prompt 查看对应的调试数据。
- 关闭工具会停止由该工具启动的游戏；停止测试游戏后再重建资源包。

```powershell
python -m tools.llm_debug --start-game
python -m tools.llm_debug.setup_runtime
python -m tools.llm_debug.verify_runtime
python -m tools.llm_debug.verify_runtime --windowed
```

`setup_runtime` 将解包目录中的运行资源重新打包；修改 JSON 或其他资源后需执行它或双击 `rebuild_game_test.cmd`。不会打包调试数据库、API 配置或 bug_reports 中的用户报告。

## 路径

以下路径均相对于工程根目录：

| 内容 | 路径 |
| --- | --- |
| Godot 编辑器 | `tools/llm_debug/.local/runtime/godot-4.7.2/Godot_v4.7.2-stable_win64.exe` |
| 官方下载与校验记录 | `tools/llm_debug/.local/runtime/godot-4.7.2/download.json` |
| Debug 工具启动配置 | `tools/llm_debug/.local/game_debug.json` |
| 默认事件观察测试包 | `tools/llm_debug/.local/test_environment/event_hook/original_game.zip` |
| 观察器 Autoload 配置 | `tools/llm_debug/.local/test_environment/event_hook/override.cfg` |
| 不含观察器的旧基线包 | `tools/llm_debug/.local/test_environment/original_game.zip` |
| 每次启动的事件记录与 stdout | `tools/llm_debug/.local/test_environment/bridge/run-*/` |
| 用户数据与缓存 | `tools/llm_debug/.local/test_environment/appdata/`、`localappdata/`、`temp/` |
| 环境配置报告 | `tools/llm_debug/.local/test_environment/environment.json` |
| 无界面验证报告 | `tools/llm_debug/.local/test_environment/headless_verification.json` |
| 窗口模式验证报告 | `tools/llm_debug/.local/test_environment/windowed_verification.json` |

启动器只为 Godot 子进程覆盖 APPDATA、LOCALAPPDATA、TEMP 和 TMP。原作正式存档路径与系统环境变量保持原样。

## 下载与兼容

来源：[官方 4.7.2 发布页](https://github.com/godotengine/godot/releases/tag/4.7.2-stable)。文件为 `Godot_v4.7.2-stable_win64.exe.zip`，SHA256 已与[官方资产摘要](https://github.com/godotengine/godot/releases/expanded_assets/4.7.2-stable)核对：

```text
731980f9608d61333e5baf54a2ef17210acc7a538446c0cb9969f002aca1e953
```

原作 EXE 关闭了路径覆盖，因此使用官方编辑器构建运行独立 ZIP 包。测试包保留 2316 个原始运行文件的内容，额外加入 `runtime_support/proneback_view.gd` 对应的缺失开发原型占位资源。该组件仅返回“原型不可用”，不创建数值、剧情或替换已有角色资源。

`environment` 是 LaunchProfile 的普通字典字段；`build_pack`、`prepare_environment`、`verify_runtime` 均为可直接调用的函数，便于以后修改。

## 验证

- 官方引擎版本为 `4.7.2.stable.official.ed1daf0bf`，支持项目路径、主包与脚本运行。
- 无界面与窗口模式均返回 `ready`、进入原作主界面、导出四个角色状态，运行错误与脚本错误均为 0。
- 空操作数组被原桥消费，刷新前后其 `state` 导出对象完全一致；当前实体快照通过 LLM 输入协议校验。
- 31 项 Python 组件、桥协议与打包测试通过。
- 基线运行检查不执行原作行为。游戏内输入和原日志 Mock 回填由 `python -m tools.llm_debug.verify_game_log` 单独验收。

2026-11-24 的 Hook 专项验证另行记录：37 项 Python 测试和 headless 观察器验证通过，包含完整序列化状态与 RNG 的两次只读检查，以及独立假数据事件夹具。该轮不使用 computer-use，不启动桌面窗口，不通过工具执行原作行为。

# 日志 Mod 原始方案

先点原作指令，再在选项栏下方输入本轮内容。按回车或点 `exe` 后，原作结算一次。有输入的交谈和原作有对白的事件使用 `{char}「'对话内容'」{角色动作}`。其余有输入的事件使用 `{char}{角色动作}`。空输入显示原文。

调度器按以下顺序组装十块 JSON，每两块之间空一行。角色和当前事件决定 `system`、`character` 和 `memory`，自定义前后置词在输入两侧。

`system → character → memory → event → state → injected_prompt_mod → pre_input → input → post_input → output_format`

解释器把回复拆成 `log_output` 和 `system_dispatch`。`log_output` 按本次事件的格式回填暂扣的日志。`system_dispatch` 预留给 Mod 自有的笔记和上下文。已回填的用户输入和角色正文自动形成对话记忆，随原作保存点提交和恢复。

## 对应到解包项目

| 原作文件或节点 | 作用及接入点 |
| --- | --- |
| `project.binary`、`scenes/main.tscn.remap` | 原作配置与主场景入口。隔离测试包追加 Mod 脚本，保留原作资源。 |
| `scripts/ui/main.gdc`、`scripts/ui/panels/command_bar.gdc` | 原作选项节点在 `Main/Margin/Body/RightPanel/BottomBox/BottomVBox/CommandBar`。输入框是它下面的一个新节点。原来的 `command_pressed` 回调继续结算行动。 |
| `scripts/game_state.gdc`、`scripts/state.gdc` | 观察 `message_added`、`state_changed`、`cue`；用 `State.to_dict()` 读状态。 |
| `scripts/commands.gdc`、`scripts/events.gdc`、`scripts/dialogue.gdc` | 原作选择行为、事件和台词。定义在 `data/commands.json`、`data/dialogue/`、`data/characters/` 等目录。台词选择和事件结算仍由这些脚本完成。 |
| `scripts/ui/overlays/log_overlay.gdc`、`scripts/ui/name_style.gdc` | `Main.message` 是 `LogOverlay` 中的原有日志标签。暂扣和回填发生在这个标签，复用原作标题、着色和排版函数。 |

## 当前进度

| 原始需求 | 状态 |
| --- | --- |
| 选项栏下的输入、原作结算、游戏内日志暂扣和回填 | **本地 HTTP 验收通过。** 正式游戏使用 API 回复，未连接或调用失败时保留原文并显示错误。固定回复仅在调试器中预览。 |
| 独立事件与数值 Hook | **部分完成。** 已核对普通交谈和时段推进；目前边界是原作公开信号和结算。未发信号的子事件、确切台词条目还没有映射。 |
| 十块 JSON 与自动调度 | 按用户文档调度角色设定、原作状态描述、当天记忆、每日摘要和自定义前后置词。 |
| 请求真实 LLM | **已接入 OpenAI 兼容接口。** Debugger 和游戏设置共用 API 配置，可拉取模型并测试对话。本地 HTTP 验收通过。 |
| 输出解释 | **部分完成。** 日志片段已回填，系统调度目前只解析 JSON。 |
| 对话记忆与原作存档同步 | 每个角色独立记忆，保存点恢复记录和摘要。日末自动生成每日摘要，自定义配置可以编辑当前记忆。 |

逐项验收见 [llm_mod_progress.json](llm_mod_progress.json)。原作日志专项测试是 `python -m tools.llm_debug.verify_game_log`。

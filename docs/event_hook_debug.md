# 原作事件与日志 Hook

测试游戏启动时，同目录的 `override.cfg` 加载 `LLMDebugEventObserver`。它订阅 GameState 的状态、日志、cue 和结束信号，主场景加载后记录初始基线，每个可观察结算自动写一条记录。Debugger 按增量读取。

## 记录边界

- `state_changed` 提供结算边界。原作 `last_cues` 提供 `command`、`move`、`next`、`scene_act`、`prompt` 标识，其他状态推进保留为 `state_changed`。独立的结束信号记为 `game_over`。
- 每条记录有会话内的 `sequence` 和唯一 `event_id`。即使两个同类型动作在同一帧结算，也各自编号。启动日志和无变化、无新 cue 的刷新不产生推进记录。
- 原作结算前发出的日志按原顺序归入当前事件，后续实际发出的 cue 补到同一事件。CommandBar 可补充原作选项参数。起点是前一个观察边界，内部未发信号的子事件和精确台词条目仍待补充。
- 日志片段可带 `refused: true`，读取自原作拒绝样式表。记录保留原作原文、标点和换行。格式映射见 [Prompt 管线说明](prompt_pipeline.md)。
- 开启 Mod 时，先点指令，再输入并发送。发送才调用原作指令处理，并将本轮文字绑定该次结算。无结算信号时从 `CommandBar.command_pressed` 补记录。LogOverlay 按事件 ID 回填，没有原作文案时使用事件专属的显示行。
- `events.jsonl` 也按顺序记录已经回填的日志、保存和读档。Debugger 通过这些消息写对话保存点；命令行的事件拆分仍只输出游戏事件。

## 调试接口

| 位置 | 用途 |
| --- | --- |
| `runtime_support/event_observer.gd` | 捕获原作信号和状态快照。 |
| `runtime_support/log_view_hook.gd` | 在原作选项栏下加输入框，暂扣及回填 LogOverlay 的显示副本。 |
| `event_hook.py` | `read_records(offset)` 增量读取，`split_event(record)` 输出 event 和 stats。stats 有数值快照及字段路径、前值、后值、delta。原始快照仍保留在捕获文件。 |
| `prompt_interpreter.py`、`prompt_scheduler.py` | 从 Hook 提取事件和状态，调度十个 Prompt 区块。`prompt_debug.py` 为 Debugger 提供角色名适配。 |

新增或删除的值只出现在前后快照中。数值差异使用双方均有的数字字段，布尔值及 RNG 字符串不参与计算。

运行目录的 `events/` 包含 `events.jsonl`、`observer_ready.json`、`latest_event.json` 和 `latest_state.json`。每次启动使用新目录。 `snapshot_request.json` 和 `snapshot_response.json` 供无窗口验证读取当前完整状态与日志。

## 验证

```powershell
python -m tools.llm_debug.setup_runtime
python -m tools.llm_debug.verify_event_hook
python -m tools.llm_debug.verify_game_log
python -m unittest discover -q -s tools/llm_debug -t .
```

专项验证以 headless 模式运行。真实游戏首先比较两次只读检查的完整状态、日志和 RNG，再在独立临时存档中推进一次，核对事件与前后快照。独立假数据项目检查同一帧两次同类型结算、日志分组和数值差异。结果写入 `.local/test_environment/event_hook_verification.json`。

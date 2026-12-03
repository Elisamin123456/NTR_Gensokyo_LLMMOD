# 日志 Mod 调试

双击 `run_debug.cmd` 或 `run_game_test.cmd` 会同时打开 Debugger 和测试游戏，并启用 Mod。游戏每次推进后，Debugger 左侧都会新增一条记录。

| 切页 | 用法 |
| --- | --- |
| Event | 选一条推进，查看事件、原作选项、日志、cue 和反应。 |
| Stats | 查看同一条推进的数值变化和前后快照。首条记录出现前显示初始数值。 |
| IO / Prompt | 游戏推进后自动显示请求、API 或 Mock 响应和回填结果，支持一键「重新生成选中回复」。 |
| Debug 空间 | 热编辑系统提示词、5 位角色（含黄毛对手）人设/口癖/能力、三层记忆（长期/摘要/今日）、后台 API 策略，支持 AI 自动生成对手人设与一键导出社区 `.pck`。 |

## API 设置

在 Debugger 点「API 设置」，或进入原作设置的「LLM API」页。填写 OpenAI 兼容接口的地址和 API Key，点击「连接并获取模型」，选择模型后可以输入测试消息并点「发送测试」。两处共用 `tools/llm_debug/.local/api_settings.json`，API Key 保存在本地，输入框会遮蔽它。

先点原作指令，再输入对话。按回车或点右侧 `exe` 发送，Shift+回车可换行。成功连接 API 后自动启用 API 回复。关闭调试器的「调用API」时，固定回复只在调试器里预览。空输入保留原作日志，正式游戏的 API 错误显示在日志下方。日末摘要在启用 API 时自动生成。

日志下方的「重新生成」会重做当天最近一条生成回复，并替换对应记忆。原作结算沿用首次发送的结果。

原作设置的「自定义配置」有全局和四位角色页面。可保存前置词、后置词，并查看和编辑各角色的当前记忆。

终端 Prompt Reviewer 显示十块 JSON，每两块之间空一行。`--wire` 原样输出 Prompt，`--export prompt.json` 写出同一份数据。

```powershell
python -m tools.llm_debug review --session-dir '<当前 Mod 会话目录>' --wire
```

十块 Prompt 和日志格式见 [Prompt 管线说明](../../docs/prompt_pipeline.md)。

每次启动使用独立的记录目录 `.local/test_environment/bridge/run-*/events/`。命令行可拆解已录制的记录，每一行包含对应的一对 `event` 和 `stats`：

```powershell
python -m tools.llm_debug.event_hook 'tools/llm_debug/.local/test_environment/bridge/<run目录>/events' --sequence 1
```

运行环境使用已配置的 Godot 4.7.2 和 Python 3.10+（带 Tkinter）。如果改了观察器或解包资源，关闭测试游戏后运行 `rebuild_game_test.cmd`。

```powershell
python -m unittest discover -q -s tools/llm_debug -t .
python -m tools.llm_debug.verify_event_hook
.\tools\llm_debug\run_debug.cmd --verify
python -m tools.llm_debug.verify_save_memory
python -m tools.llm_debug.verify_api
```

接口和捕获边界见 [Hook 说明](../../docs/event_hook_debug.md)，完成范围见 [原始方案](../../docs/llm_mod_plan.md)。

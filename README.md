# NTR Gensokyo LLM Mod

> **新手必看 / New to AI & APIs?** 先看中英双语详细指南：[使用指南与常见 Q&A / User Guide & FAQ](FAQ.md)（含零基础 API 开通教程、留空跳过省钱技巧、自定义上下文与 Debug 改人设进阶玩法）。

为《ふしだら幻想郷》v1.07 添加 LLM 对话。点选原作指令后可以输入角色对话，生成的回复显示在原作日志里。事件结算和数值沿用原作。

## 下载与启动

支持 Windows 64 位。安装时准备原作 v1.07 的 EXE，原作运行时会读取自身的游戏资源。

1. 打开 [最新 Release](https://github.com/Elisamin123456/NTR_Gensokyo_LLMMOD/releases/latest)，在 **Assets** 下载 [modsetup.exe](https://github.com/Elisamin123456/NTR_Gensokyo_LLMMOD/releases/latest/download/modsetup.exe)。
2. 把 `modsetup.exe` 放到原作 EXE 同目录并运行，安装器会旁挂 Mod 脚本并生成 `modstart.exe` 和 `debug.exe`。
3. 双击 `modstart.exe` 从标题界面进入游戏。安装后如果需要补回启动器，可以单独下载同版本的 [modstart.exe](https://github.com/Elisamin123456/NTR_Gensokyo_LLMMOD/releases/latest/download/modstart.exe)，放回原作目录。

## 使用

- 在普通指令栏或 H-scene 中点选动作，输入对话后按回车或点 `exe`。空输入保留原作日志。
- 在游戏设置的「LLM API」里填写 OpenAI 兼容接口地址和 API Key，点「连接并获取模型」即可使用。未连接或调用失败时，游戏保留原作日志，并在日志下方显示错误。
- 点击日志下方的「重新生成」可以重试本轮输入，包括接口报错或超时的对话。重试只更新本轮回复和对应记忆。
- 从 `debug.exe` 进入调试模式，可查看事件、数值、Prompt 和日志回填。关闭调试器的「调用API」时，固定回复只在调试器窗口预览。

Mod 存档、记忆和 API 设置保存在原作目录的 `.llm_mod/userdata`。

开发时，将本仓库的 `tools` 和 `docs` 放入自己的原作解包目录，再从该目录运行测试。部分测试会读取本地原作数据。开发说明见 [调试器](tools/llm_debug/README.md)、[Prompt 管线](docs/prompt_pipeline.md)和 [Windows 封包](docs/mod_release.md)。

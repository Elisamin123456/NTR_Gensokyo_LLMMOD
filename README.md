# NTR Gensokyo LLM Mod

为《ふしだら幻想郷》v1.07 添加 LLM 对话。点选原作指令后可以输入角色对话，生成的回复显示在原作日志里。事件结算和数值沿用原作。

## 下载与启动

支持 Windows 64 位。准备原作 v1.07 的 EXE 和同版本的本地解包资源，解包目录命名为 `extracted`，其中应有 `project.binary`、`.godot` 和 `data` 等原作资源。

1. 打开 [最新 Release](https://github.com/Elisamin123456/NTR_Gensokyo_LLMMOD/releases/latest)，在 **Assets** 下载 [modsetup.exe](https://github.com/Elisamin123456/NTR_Gensokyo_LLMMOD/releases/latest/download/modsetup.exe)。
2. 把 `modsetup.exe` 放到与原作 EXE、`extracted` 目录同级的位置并运行。安装器在本地构建游戏资源包，生成 `modstart.exe` 和 `debug.exe`。
3. 双击 `modstart.exe` 从标题界面进入游戏。安装后如果需要补回启动器，可以单独下载同版本的 [modstart.exe](https://github.com/Elisamin123456/NTR_Gensokyo_LLMMOD/releases/latest/download/modstart.exe)，放回原作目录。

## 使用

- 点选原作指令，输入对话后按回车或点 `exe`。空输入保留原作日志。
- 在游戏设置的「LLM API」里填写 OpenAI 兼容接口地址和 API Key，点「连接并获取模型」即可使用。未连接或调用失败时，游戏保留原作日志，并在日志下方显示错误。
- 从 `debug.exe` 进入调试模式，可查看事件、数值、Prompt 和日志回填。关闭调试器的「调用API」时，固定回复只在调试器窗口预览。

发布包需要本地原作资源。Mod 存档、记忆和 API 设置保存在原作目录的 `.llm_mod/userdata`。

开发时，将本仓库的 `tools` 和 `docs` 放入自己的原作解包目录，再从该目录运行测试。部分测试会读取本地原作数据。开发说明见 [调试器](tools/llm_debug/README.md)、[Prompt 管线](docs/prompt_pipeline.md)和 [Windows 封包](docs/mod_release.md)。

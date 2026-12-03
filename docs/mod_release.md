# Windows 封包

`modsetup.exe` 放在 `ふしだら幻想郷_v1.07.exe` 所在目录。运行后，它读取同目录 EXE 的文件大小和 SHA-256，识别构建所用的版本。原作文件名改动时仍可按 SHA-256 识别。

| 文件 | 用途 |
| --- | --- |
| `modsetup.exe` | 安装 Mod 脚本和 Python 运行时，通过原作 EXE 加载 Mod。 |
| `modstart.exe` | 打开原作标题界面，玩家可新建或读取存档。Mod 日志和模型服务在后台运行。 |
| `debug.exe` | 同时打开游戏和 Mod Debugger。 |

安装器在私有目录中为原作 EXE 创建启动入口和 `override.cfg`，由原作 Godot 运行时加载 Mod。安装阶段通过原作的资源接口读取本地 Prompt 所需的标签和角色数据。两个入口共用 `.llm_mod/userdata` 中的 Mod 存档、记忆和 API 设置。正式入口的对话由已配置的 API 生成，未连接或调用失败时在日志下方报错并保留原作日志。固定测试回复仅用于 Debugger 的预览。

## 重新构建

公开发布使用 `--native-overlay`。构建时读取原作 EXE 的版本指纹。发布包提供 Mod 脚本和 Python，安装端直接使用原作的 EXE。

```powershell
python -X utf8 -m tools.llm_debug.build_release --original '..\ふしだら幻想郷_v1.07.exe' --native-overlay
```

公开版同时生成可以随 Release 提供的 `modstart.exe`。初次安装时，由 `modsetup.exe` 配置运行时和两个启动器。

在已有的解包开发目录，可以构建完整安装包。它在构建时嵌入原作资源，安装端只需把 `modsetup.exe` 放到受支持的原作 EXE 旁边。

```powershell
python -X utf8 -m tools.llm_debug.build_release --original '..\ふしだら幻想郷_v1.07.exe'
```

输出到 `tools/llm_debug/.local/release/modsetup.exe`。将该文件放回原作目录运行。安装器可用 `--quiet` 执行无窗口安装。两个安装后的启动器都支持 `--verify --quiet`，验收结果写入 `.llm_mod/userdata/verify-play.json` 或 `.llm_mod/userdata/verify-debug.json`。普通入口的验收会先通过原作默认启动流程确认标题画面，再检查日志功能。

## 社区版 `.pck` 导出（推荐社区分发）

为避免社区对 `.exe` 安装包的顾虑，可使用内置的 Godot 4 `.pck`（GDPC v2）打包器导出仅包含 Mod Hook 脚本的纯 `.pck` 文件（不含原作资源、不含可执行程序）：

```powershell
python -X utf8 -m tools.llm_debug.setup_runtime --build-pck tools/llm_debug/.local/publish/ntr_gensokyo_llm_mod.pck
```

也可以直接在 Debugger 的「Debug 空间」点击「导出社区 .pck Mod」一键生成。该 `.pck` 为增量补丁包（Overlay / Patch PCK，不含 `project.binary`），需通过社区 Mod 加载器或 Godot `ProjectSettings.load_resource_pack("ntr_gensokyo_llm_mod.pck")` 挂载到原作运行环境中，不能直接用 `--main-pack` 替代原作主包启动。

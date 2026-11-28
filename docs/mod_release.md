# Windows 封包

`modsetup.exe` 放在 `ふしだら幻想郷_v1.07.exe` 所在目录。运行后，它读取同目录 EXE 的文件大小和 SHA-256，识别构建所用的版本。原作文件名改动时仍可按 SHA-256 识别。

| 文件 | 用途 |
| --- | --- |
| `modsetup.exe` | 安装独立的 Mod 资源包、Godot 和 Python 运行时。 |
| `modstart.exe` | 打开原作标题界面，玩家可新建或读取存档。Mod 日志和模型服务在后台运行。 |
| `debug.exe` | 打开 Mod 游戏和 Debugger，并开启原作调试界面。 |

安装器在本地基于解包资源构建可独立加载的 Mod 资源包，启动时由配套 Godot 加载。开发源码位于 `extracted`。两个发布入口共用原作同目录下 `.llm_mod/userdata` 中的 Mod 存档、记忆和 API 设置。正式入口的对话由已配置的 API 生成，未连接或调用失败时在日志下方报错并保留原作日志。固定测试回复仅用于 Debugger 的预览。

## 重新构建

公开发布使用 `--mod-only`。安装时，从原作同级的 `extracted` 目录读取本地资源并构建运行包。构建前，把对应 Godot 版本的 `LICENSE.txt` 和 `COPYRIGHT.txt` 放在 Godot EXE 旁边。

```powershell
python -X utf8 -m tools.llm_debug.build_release --original '..\ふしだら幻想郷_v1.07.exe' --mod-only
```

公开版同时生成可以随 Release 提供的 `modstart.exe`。初次安装时，由 `modsetup.exe` 配置运行时和两个启动器。

在已有的解包开发目录，可以构建含本地资源的安装包用于本机测试。

```powershell
python -X utf8 -m tools.llm_debug.build_release --original '..\ふしだら幻想郷_v1.07.exe'
```

输出到 `tools/llm_debug/.local/release/modsetup.exe`。将该文件放回原作目录运行。安装器可用 `--quiet` 执行无窗口安装。两个安装后的启动器都支持 `--verify --quiet`，验收结果写入 `.llm_mod/userdata/verify-play.json` 或 `.llm_mod/userdata/verify-debug.json`。普通入口的验收会先通过原作默认启动流程确认标题画面，再检查日志功能。

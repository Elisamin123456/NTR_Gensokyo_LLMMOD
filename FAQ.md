# NTR Gensokyo LLM Mod — 使用指南与常见 Q&A / User Guide & FAQ

[简体中文 Q&A](#简体中文-qa) | [English Q&A](#english-qa)

---

<a id="简体中文-qa"></a>
# 简体中文 Q&A

> **没接触过 AI Agent 或 API？别慌！** 看完「第一部分：零基础上手」，3 分钟就能正常玩起来。

---

## 一、零基础上手：这个 Mod 到底怎么工作？

### Q1：这个 Mod 会改坏原作的数值、剧情或者存档吗？
**不会。**
- 原作的所有数值计算、好感度/性欲/心情变化、事件触发和结局逻辑**全部原封不动**。
- Mod 只做一件事：当你对角色输入对话时，把当前场景、角色性格和记忆整理好发给 AI，把 AI 生成的对话和动作显示到游戏日志里。
- **存档安全**：Mod 默认与原作 `save/` 目录互通，但**不会往原版 `save_*.json` 里写入任何多余字段**（AI 记忆单独保存在 `.llm_mod/userdata/mod_saves`）。随时关掉 Mod 用原版 `.exe` 打开，存档照样完好无损。

---

### Q2：什么是 API / API Key？我从来没用过，怎么配置？
把 Mod 想象成一部“手机”，**API 就是电话线，API Key 就是你的电话卡密码**——Mod 本身不自带大模型，需要连到你选的 AI 服务（支持所有 **OpenAI 兼容接口**，例如 DeepSeek、OpenRouter、硅基流动、各类中转站，或你自己电脑上的 Ollama / LM Studio）。

**3 步配好就能用：**
1. 双击 `modstart.exe`（或 `debug.exe`）进游戏，打开原作的 **「设置 → LLM API」**。
2. 填入 **接口地址**（通常是 `https://域名/v1`；本地 Ollama 一般是 `http://127.0.0.1:11434/v1`）和 **API Key**（本地模型可留空或随便填；Key 只保存在你本地电脑，不会上传给任何人）。
3. 点击 **「连接并获取模型」** → 在下拉框选一个模型 → 在「测试对话」里随便打个“你好”点 **「发送测试」**，看到正常回复就配好了！

---

### Q2.5：推荐用什么模型？官方渠道怎么开 API？（黄金省钱搭配教学）

**推荐黄金组合：主模型用 `Gemini 4 Argon` + 辅助（次要）模型用 `DeepSeek`！**
- **主模型（前台对话）选 Gemini 4 Argon**：角色扮演细腻自然、不僵硬、长上下文记忆稳，最适合前台和女主们互动。
- **辅助/次要模型（后台自由行动、每日摘要、长期记忆合并）选 DeepSeek (`deepseek-chat`)**：国内直连速度快、总结准确、费用极低，专门干后台杂活，能把整体 API 花费压到很低。

#### 第一步：官方渠道开通 Gemini 4 Argon（填在「主模型」）
1. 打开 Google AI Studio 官网：https://aistudio.google.com/apikey （登录 Google 账号；国内网络环境需先开启代理）。
2. 点击页面上的 **Create API key**，新建并复制生成的密钥（通常以 `AIza` 开头）。
3. 回到游戏 **「设置 → LLM API」**（或 Debugger「API 设置」）的 **主模型** 区域：
   - **接口地址**填：`https://generativelanguage.googleapis.com/v1beta/openai`
   - **API Key** 填：刚才复制的 `AIza...` 密钥
   - 点 **「连接并获取模型」** → 在模型下拉框中选择 **`gemini-4-argon`**（以接口实际返回的 Gemini 4 Argon 模型名为准）→ 点 **「发送测试」** 看到回复即完成！

#### 第二步：官方渠道开通 DeepSeek（填在「次要模型」）
1. 打开 DeepSeek 官方开放平台：https://platform.deepseek.com/ （支持手机号/邮箱注册，国内直连无需代理）。
2. 在左侧进入 **「充值」** 充少量余额（比如 5~10 元就能跑很久后台总结），然后进入 **「API keys」** → 点 **「创建 API key」**，复制生成的 `sk-...` 密钥（只展示一次，记得先复制保存）。
3. 回到游戏 **「设置 → LLM API」**（或 Debugger「API 设置」）下方的 **次要模型（后台/总结）** 区域：
   - **次要接口地址**填：`https://api.deepseek.com/v1`
   - **次要 API Key** 填：刚才复制的 `sk-...` 密钥
   - 点 **「连接并获取次要模型」** → 在次要模型下拉框选择 **`deepseek-chat`** → 点 **「测试次要模型」** 看到回复即完成！

> 这样配完后，你每次和角色聊天都享受 **Gemini 4 Argon** 的顶级文笔，而每天换日总结、长期记忆合并和后台 NPC 互动都自动交给超便宜的 **DeepSeek** 处理！

---

### Q3：游戏里怎么和 AI 对话？每回合都必须打字吗？（必看小技巧！）
**绝对不需要每回合都跟 AI 互动！**

- **想和 AI 聊的时候**：先点原作指令（比如「交谈」「称赞」「H-scene 动作」），指令栏下方的输入框会激活 → 输入你想说的话 → 按 **回车** 或点右侧 **`exe`** 发送（`Shift + 回车` 可以换行）。
- **不想聊 / 想快速过日常 / 想省 Token 的时候（核心小技巧）**：
  > **点完原作指令后，输入框直接「留空」，直接按回车或点 `exe`！**
  > 留空发送会**完全跳过 AI、消耗 0 Token**，直接秒出原作原版日志。你可以只在关键剧情、想调戏角色或 H-scene 时再打字，平时赶进度全程「留空 + `exe`」，又快又省钱！

---

### Q4：AI 回复报错、超时或胡言乱语怎么办？会卡死吗？
**不会卡死，也不会浪费行动点。**
- 无论遇到断网、超时、接口限流还是模型输出异常，游戏都会保留本轮原作日志，并在日志下方显示具体报错原因。
- 直接点击日志下方的 **「重新生成」** 按钮，Mod 会用同一轮输入重新请求 AI，**原作行动和数值不会重复结算**，成功后自动覆盖本轮回复和记忆。

---

### Q5：窗口正下方的 Token 数字是什么意思？怎么玩最省钱？
游戏窗口和 Debugger 窗口**正下方**会实时显示：
`本次行动：xxx tokens | 累计总消耗：xxxxx tokens`（Debugger 还会显示主/次模型分项）。

**两个最实用的省钱技巧：**
1. **主 / 次双模型分工（强烈推荐）**：
   - 在「LLM API」设置里，**主模型**只负责前台玩家对话（选文笔好、人设还原度高的模型）；
   - **次要模型**专门负责后台角色自由行动、每日摘要、长期记忆合并和 AI 生成对手人设——你可以选同平台的便宜小模型（如 mini / flash），甚至填独立的**本地 Ollama / LM Studio 地址**，实现“云端高配聊前台 + 本地免费跑后台”！
   - 次要接口留空时会自动复用主接口/主模型。
2. **随时关闭后台 API**：
   - 如果不想后台行动消耗任何额外 Token，打开「自定义配置 → 全局」，把「后台自由行动 / 对手互动策略」切为 **「仅本地模板（后台不调 API）」** 即可。

---

## 二、进阶操作：自定义上下文、修改人设、三层记忆与 Debug 空间

### Q6：怎么自定义上下文（前置词/后置词）、修改人设，甚至给角色“加新能力/设定”？
**完全不需要改代码，也不需要重启游戏，保存后下一轮立刻生效（热重载）！**

你可以在 **游戏内「设置 → 自定义配置」** 或 **Debugger 的「Debug 空间」**（两边完全双向同步）里随时修改：
- **全局页（Global）**：
  - **全局前置词 / 后置词**：每轮都会自动包裹在你的输入前后，适合写通用文风要求、世界观补充或输出偏好（如“回复请多带细节动作描写”）。
  - **5 套系统提示词**：分别控制女主对话、黄毛对手对话、后台互动记忆、每日摘要、长期记忆合并的底层规则。
  - **后台 API 策略**与**API 报错自动重试 1 次**开关。
- **5 位角色页（灵梦 / 魔理沙 / 早苗 / 咲夜 / 对手）**：
  - **角色专属前置词 / 后置词**：只对该角色生效的补充上下文。
  - **性格定位 / 人物简介 / 说话风格与口癖 / 关系阶段行为指引**：想魔改人设直接改文本框。
  - **自定义能力 / 附加规则**：直接手写任何新能力、秘密设定或行为规则（例如“灵梦保留了一点微弱的直觉，能隐约察觉异常”），AI 下一轮就会按你的设定演。
  - **黄毛对手专属**：支持分别编辑 4 种原作性格分支（旁观 / 病弱 / 温柔 / 强势），还支持点击 **「AI 自动生成对手人设」** 让 AI 帮你写一套新档案。
- 改乱了随时点 **「恢复该角色默认」** 或 **「恢复全部默认」**（恢复默认不会删掉已有记忆）。

---

### Q7：开局选了「碧池 / 容易随波逐流 / 专一」等原作预设，AI 会跟着变吗？
**会实时同步，不会出现机制和对话割裂。**
- Mod 会实时读取原作全部 10 项性格特质、开局预设（默认 / 专一 / 容易随波逐流 / 碧池）以及特殊状态（催眠中及已植入暗示、醉酒、今日动摇、只穿内衣/赤身裸体），自动切换对应的人设定位和关系指引。
- 如果你手动改过某个角色的人设，程序会锁定保留你的手改版；想重新跟随当前局内预设时，点一下 **「恢复该角色默认」** 即可。

---

### Q8：角色记忆是怎么运作的？「三层记忆」有什么用？
每位角色（4 位女主 + 黄毛对手）都有独立的 **三层记忆**，均可在游戏内或 Debugger 随时查看、手改、删减：
1. **长期记忆**：跨日永久保留的核心关系、重大里程碑、约定与深刻印象（换日时由 AI 增量合并，程序自带旧条目保护，不会把以前的约定洗掉）。
2. **往日每日摘要**：过去每一天的精简回顾。
3. **今日实时流水**：今天发生的所有互动——而且严格遵守 **角色真实视角**：
   - 在起居室/餐桌选「大家一起聊」，或当着 B 的面和 A 聊天，**同房间清醒的角色都会以亲历/在场目睹视角记下**；
   - 不在同一房间或正在睡觉的角色**不会**收到这条记忆（不会开天眼）；
   - 角色在后台自由行动、女主间闲聊、与黄毛对手互动，以及原作里的亲眼目击/传闻，也会自动写进对应角色的记忆里。

---

### Q9：`debug.exe`（Debugger 调试器）什么时候用？有哪些高级功能？
平时玩直接用 `modstart.exe` 就行；想深度调教 Prompt、看后台细节或测试剧情时，双击 **`debug.exe`**：
- **Event / Stats / IO & Prompt 切页**：实时查看每轮 Hook 到的原作事件、数值前后变化、发给 AI 的完整 10 区块 JSON 以及模型原始返回。
- **Debug 空间**：比游戏内设置更宽敞的全功能编辑器（人设、能力、三层记忆、系统提示词、AI 生成对手人设、一键导出社区 `.pck`）。
- **顶部实用开关**：
  - **语言切换**：`跟随游戏 (Auto) / 中文 / English` 即时切换。
  - **共享原作存档**：勾选则直接读写原作 `save/`；想开测试档不碰主力存档时取消勾选。
  - **Debug 解锁催眠**：勾选后一周目开局直接解锁催眠装置，方便测试催眠与暗示对话。

---

## 三、安装、本地模型与语言切换 Q&A

### Q10：Release 里有 `modsetup.exe` 和 `ntr_gensokyo_llm_mod.pck`，我该下哪个？
- **绝大多数 Windows 玩家**：下载 **`modsetup.exe`**，放到 `ふしだら幻想郷_v1.07.exe` 同目录双击运行，装完后双击生成的 **`modstart.exe`** 开玩（想调教就开 `debug.exe`）。已兼容 DLsite 正版及各渠道 v1.07 构建，不含原作版权素材。
- **社区进阶玩家 / 外部加载器用户**：下载 **`ntr_gensokyo_llm_mod.pck`**（仅含 Mod 脚本的纯 Godot 4 增量补丁，不能单独双击运行）。

### Q11：本地模型（Ollama / LM Studio / vLLM）能用吗？
**可以。** 只要提供 OpenAI 兼容接口（`/v1/chat/completions` 和 `/v1/models`）即可使用。Mod 已针对本地模型做过专门容错：
- 自动剥离 `<think>...</think>` 思考标签和 Markdown 代码块；
- 不支持严格 `json_schema` 时自动降级为纯文本解析；
- 不返回 `usage` 时 Token 栏如实显示 `--`，绝不报错。

### Q12：怎么切换英语 / 中文？
Mod 会**自动跟随原作游戏语言**。在原作设置里切到 English 后，游戏内 Mod 界面、发给 AI 的 10 区块 Prompt、角色人设、三层记忆都会自动切为纯英文（中英文人设配置分别保存，互不覆盖）；Debugger 顶部也可以随时手动切语言。

---
---

<a id="english-qa"></a>
# English Q&A

> **Never used AI agents or APIs before? No worries!** Read Part 1 below and you'll be up and running in 3 minutes.

---

## 1. Beginner Basics: How Does This Mod Work?

### Q1: Will this mod break the original game's stats, events, or saves?
**No.**
- All original mechanics—affection, mood, lust, event triggers, and endings—remain **100% handled by the base game**.
- The mod only takes the current scene, character persona, and memory, asks your configured AI to generate dialogue/actions, and displays them in the game log.
- **Save safety**: The mod shares your base game `save/` folder by default **without injecting extra fields into vanilla `save_*.json` files** (AI memories are stored separately in `.llm_mod/userdata/mod_saves`). You can always launch the vanilla `.exe` anytime with zero save corruption.

---

### Q2: What is an API / API Key? I've never used one—how do I set it up?
Think of the mod as a phone: the **API Endpoint** is the phone line, and the **API Key** is your password. The mod doesn't bundle an AI model itself; instead it connects to any **OpenAI-compatible API** (such as OpenRouter, DeepSeek, OpenAI, third-party relays, or local **Ollama / LM Studio** on your own PC).

**3-step setup:**
1. Launch the game via `modstart.exe` (or `debug.exe`) and open **Options → LLM API**.
2. Enter your **Endpoint URL** (usually ending in `/v1`, e.g. `http://127.0.0.1:11434/v1` for local Ollama) and **API Key** (can be blank or any dummy string for local models; stored locally only).
3. Click **Connect & Fetch Models** → pick a model → type `"Hello"` in Test Message and click **Send Test**. Once it replies, you're ready!

---

### Q2.5: Which models do you recommend, and how do I get official API keys?

**Recommended Dual-Model Setup: `Gemini 4 Argon` (Primary) + `DeepSeek` (Secondary)**
- **Primary Model (Foreground Dialogue) — Gemini 4 Argon**: Natural, expressive roleplay with strong persona consistency and long-context memory.
- **Secondary Model (Background Activity, Daily Summaries, Long-Term Memory Merge) — DeepSeek (`deepseek-chat`)**: Fast, accurate at summarization, and very inexpensive—ideal for offloading all background tasks.

#### Step 1: Get an Official Gemini API Key (for Primary Model)
1. Open Google AI Studio: https://aistudio.google.com/apikey and sign in with your Google account.
2. Click **Create API key** and copy your key (starts with `AIza...`).
3. In **Options → LLM API** (or Debugger **API Settings**) under **Primary Model**:
   - **Endpoint URL**: `https://generativelanguage.googleapis.com/v1beta/openai`
   - **API Key**: paste your `AIza...` key
   - Click **Connect & Fetch Models** → pick the **Gemini 4 Argon** model ID from the dropdown → click **Send Test** to verify.

#### Step 2: Get an Official DeepSeek API Key (for Secondary Model)
1. Open the DeepSeek Platform: https://platform.deepseek.com/ and sign in.
2. Top up a small balance under **Top up** (a few dollars lasts a very long time for background summaries), then go to **API keys** → **Create new API key** and copy your `sk-...` key (shown only once).
3. In **Options → LLM API** (or Debugger **API Settings**) under **Secondary Model (Background / Summary)**:
   - **Secondary Endpoint**: `https://api.deepseek.com/v1`
   - **Secondary API Key**: paste your `sk-...` key
   - Click **Connect Secondary** → pick **`deepseek-chat`** → click **Test Secondary** to verify.

> With this setup, every foreground conversation uses **Gemini 4 Argon**, while background NPC interactions, daily summaries, and long-term memory merges automatically run on **DeepSeek** at a fraction of the cost!

---

### Q3: How do I talk to characters? Do I have to type on every single turn? (Must-Know Tip!)
**You do NOT need to talk to the AI on every turn!**

- **When you want AI dialogue**: Click any game command (or H-scene action) → the input box activates → type what you want to say → press **Enter** or click **`exe`** (`Shift + Enter` for a new line).
- **When you want to skip AI / move fast / save tokens (Pro Tip!)**:
  > **After clicking a command, leave the input box EMPTY and press Enter or click `exe`!**
  > Sending an empty input **completely skips the AI (0 tokens used)** and instantly shows the original game text. Chat with the AI only when you want to, and breeze through routine turns for free!

---

### Q4: What if the AI errors out, times out, or gives a bad reply? Will the game freeze?
**Never.**
- On any network issue, timeout, or bad response, the game keeps the original log and shows the error message underneath.
- Click **Regenerate** below the log to retry the exact same turn—the game action and stats are **not** re-applied, and a successful retry cleanly replaces both the displayed line and that turn's memory.

---

### Q5: What is the Token bar at the bottom of the window? How do I save API costs?
Both the game window and the Debugger show a live centered bar at the bottom:
`Last action: xxx tokens | Total: xxxxx tokens` (with Primary / Secondary breakdown in the Debugger).

**Two best ways to save money:**
1. **Dual-Model Routing (Primary + Secondary)**:
   - In **LLM API** settings, assign your best model as the **Primary Model** (used only for foreground player dialogue).
   - Assign a cheap model—or even an **independent local Ollama / LM Studio endpoint**—as the **Secondary Model** (used for background NPC activity, daily summaries, long-term memory merges, and AI rival persona generation).
   - Leaving the secondary fields blank automatically reuses your primary endpoint/model.
2. **Turn off background API calls anytime**:
   - Open **Custom Config → Global** and set **Background API Policy** to **Templates only (no background API)** if you want zero background token usage.

---

## 2. Advanced Usage: Custom Context, Editing Personas, 3-Tier Memory & Debug Workspace

### Q6: How do I add custom context, tweak personas, or give characters new abilities/rules?
**No coding and no restart required—everything hot-reloads on the very next turn!**

Edit everything either inside **In-Game Options → Custom Config** or in the **Debugger → Debug Workspace** (both stay bidirectionally synced):
- **Global tab**:
  - **Global Prefix / Suffix**: Automatically wrapped before/after your input on every turn (great for writing style instructions or global rules).
  - **5 System Prompts**: Customize the base prompts for Heroines, Rival, Background Activity, Daily Summary, and Long-Term Memory Merge.
  - **Background API Policy** and **Auto-retry once on API error** toggle.
- **5 Character tabs (Reimu / Marisa / Sanae / Sakuya / Rival)**:
  - **Per-character Prefix / Suffix**, **Archetype**, **Bio**, **Speech Style**, **Relationship Guide**, and **Custom Capabilities / Extra Rules** (type any custom ability or rule and the AI will follow it immediately on the next turn).
  - **Rival-only extras**: Edit all 4 original personality branches (`Passive / Sickly / Gentle / Pushy`), or click **AI Generate Rival Persona** to draft one automatically.
- Click **Reset Character Default** or **Reset All Defaults** anytime (resetting personas never deletes your memories).

---

### Q7: Do original New-Game personality presets (`Devoted` / `Easily swayed` / `Slut`) affect the AI?
**Yes—automatically and in real time.**
- The mod hooks all 10 live character traits, the active preset (`Default / Devoted / Easily swayed / Slut`), and live special states (Hypnotized & active suggestions, Drunk, Shaken/Easily swayed today, Underwear/Nude), updating the persona and relationship guide so dialogue always matches game mechanics.
- Hand-edited personas are locked as your custom override until you click **Reset Character Default**, which restores the template for the currently active in-game preset.

---

### Q8: How does character memory work? What is the 3-Tier Memory system?
Every character (all 4 heroines + Rival) has an independent **3-tier memory** that you can view and edit anytime:
1. **Long-Term Memory**: Persistent core relationships, promises, and milestones preserved across days (incrementally merged at day-end with automatic retention of prior facts).
2. **Daily Summaries**: Concise day-by-day recaps of past days.
3. **Today's Log**: Detailed log of today's interactions—with **strict character POV**:
   - Group chats ("Chat with everyone") and same-room conversations (e.g. talking to Character A while Character B is sitting at the same table) are faithfully recorded from each awake witness's perspective;
   - Characters in other rooms or asleep do **not** receive that memory (no omniscient leaks);
   - Off-screen movement, heroine chats, rival interactions, and original game sightings/rumors (`knowledge`) are also recorded automatically.

---

### Q9: When should I use `debug.exe` (the Debugger)?
Use `modstart.exe` for normal play, and `debug.exe` when you want full visibility and authoring tools:
- **Event / Stats / IO & Prompt tabs**: Inspect raw game events, stat deltas, the exact 10-block JSON prompt sent to the LLM, and raw model output.
- **Debug Workspace**: Spacious editor for personas, custom capabilities, 3-tier memory, system prompts, AI rival generator, and 1-click community `.pck` export.
- **Toolbar toggles**:
  - **Language**: `Auto / 中文 / English` instant switch.
  - **Share Original Saves**: Uncheck if you want an isolated sandbox save for testing.
  - **Debug Unlock Hypnosis**: Unlocks the hypnosis device on Loop 1 Day 1 for convenient testing.

---

## 3. Installation, Local Models & Language Switching

### Q10: Should I download `modsetup.exe` or `ntr_gensokyo_llm_mod.pck`?
- **Most Windows players**: Download **`modsetup.exe`**, place it next to `ふしだら幻想郷_v1.07.exe`, and run it. Then launch **`modstart.exe`** to play (or **`debug.exe`** for game + debugger). Supports DLsite official and other v1.07 builds; contains no original game assets.
- **Advanced community / mod-loader users**: Download **`ntr_gensokyo_llm_mod.pck`** (a lightweight Godot 4 overlay `.pck` containing only Mod hook scripts; cannot be run standalone by double-clicking).

### Q11: Can I use local models (Ollama / LM Studio / vLLM)?
**Yes!** Point the Endpoint URL to your local OpenAI-compatible server (e.g. `http://127.0.0.1:11434/v1` or `http://127.0.0.1:1234/v1`). The mod automatically strips `<think>...</think>` reasoning tags and Markdown code fences, falls back gracefully if strict `json_schema` isn't supported, and displays `--` cleanly when a local server omits token `usage`.

### Q12: How do I switch between English and Chinese?
The mod **automatically follows the game's language**. Switching the game to English switches in-game Mod UI, 10-block prompts, personas, and memories to English (Chinese and English persona configs are stored separately so neither overwrites the other). You can also override the Debugger UI language anytime from its top toolbar.

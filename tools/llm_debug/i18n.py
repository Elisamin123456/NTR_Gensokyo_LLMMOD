"""Shared locale selection and text used by the Debugger and prompt pipeline."""
import re


def normalize_locale(value) -> str:
    if isinstance(value, str) and value.strip().lower().replace("-", "_").split("_", 1)[0] == "en":
        return "en"
    return "zh_CN"


def language_preference(value) -> str:
    return "auto" if value in ("auto", None, "") else normalize_locale(value)


ENGLISH = {
    "玩家": "Player",
    "灵梦": "Reimu", "魔理沙": "Marisa", "早苗": "Sanae", "咲夜": "Sakuya", "对手": "Rival",
    "默认": "Default", "专一": "Devoted", "容易随波逐流": "Easily swayed", "碧池": "Slut",
    "旁观": "Passive", "病弱": "Sickly", "温柔": "Gentle", "强势": "Pushy",
    "当前性格预设": "Active Preset", "当前特殊状态": "Special Status", "性格类型": "Archetype",
    "社交": "Sociability", "贞操观念": "Chastity", "易动心程度": "Fickleness", "嫉妒心": "Jealousy",
    "积极性": "Assertiveness", "敏感度": "Sensitivity", "情绪起伏": "Mood swings", "怕寂寞": "Gets lonely",
    "性欲强度": "Libido", "修罗场反应": "Reaction to affairs", "当前时间": "Time", "当前位置": "Location",
    "好感度": "Affection", "心情": "Mood", "性欲": "Lust", "开发度": "Sensitivity training", "寂寞": "Loneliness",
    "周期": "Cycle", "真命": "Favorite", "目标": "Target", "所托之事": "Requests", "强度": "Strength",
    "性格": "Personality", "无": "None", "拒绝": "refusal",
    "清晨": "Early Morning", "上午": "Morning", "中午": "Noon", "下午": "Afternoon",
    "傍晚": "Evening", "夜晚": "Night", "深夜": "Late Night",
    "交谈": "Talk", "混入药物": "Mix in a drug", "移动": "Move", "推进时间": "Advance time", "当前操作": "Current action",
    "角色定位": "Archetype", "人物简介": "Biography", "性格指引": "Personality guide",
    "当前生效的原作机制性格指引": "Active game traits", "说话风格与称呼": "Speech style and forms of address",
    "关系阶段行为指引": "Relationship guide", "自定义能力与附加规则": "Custom abilities and rules",
    "【长期记忆】": "[Long-Term Memory]", "【往日摘要】": "[Daily Summaries]", "## 原始记录": "## Original entries",
    "第{day}天：": "Day {day}:", "第{day}天（手动编辑）：": "Day {day} (edited):", "第{day}天": "Day {day}",
    "第{start}~{end}天": "Days {start}–{end}:",
    "记忆内包含不属于当前存档进度的日期": "Memory contains a date outside the current save's progress.",
    "每日记忆总结缺少角色或内容": "The daily summary is missing a character or their summary.",
    "记忆文档缺少每日摘要正文": "The memory guide is missing the daily summary instructions.",
    "记忆字段必须是文本": "Memory fields must contain text.",
    "当前记忆已更新，重新打开此页后再保存。": "Memory has changed. Reopen this page before saving.",
    "未知的记忆角色": "Unknown memory character.",
    "未知的自定义配置页面": "Unknown custom settings page.",
    "前后置词必须是文本": "Prompt prefixes and suffixes must be text.",
    "配置字段必须按名称提供": "Provide configuration fields by name.",
    "{key} 必须是文本": "{key} must contain text.",
    "接口地址应为 HTTP 或 HTTPS 基址": "Enter an HTTP or HTTPS API base URL.",
    "API Key 应为单行文本": "The API key must be a single line.",
    "接口返回 HTTP {code}": "The API returned HTTP {code}.",
    "无法连接 API 或等待回复超时": "Could not reach the API or the request timed out.",
    "API 返回的内容不是有效 JSON": "The API did not return valid JSON.",
    "接口未返回可用模型": "The API returned no available models.",
    "请在 LLM API 设置中为次要接口选择模型": "Select a model for the secondary endpoint in LLM API settings.",
    "请在「LLM API」设置中连接并选择模型": "Connect to an endpoint and select a model in LLM API settings.",
    "API 未返回对话正文": "The API reply is missing its message content.",
    "API 返回了空回复": "The API returned an empty reply.",
    "API 返回错误：{message}": "API error: {message}",
    "API 回复缺少「{name}」的对白": "The API reply is missing dialogue for {name}.",
    "API 未返回按角色区分的后台记忆": "The API did not return background memories by character.",
    "回复须包含 log_output 数组和 system_dispatch 对象": "The reply must include a log_output array and a system_dispatch object.",
    "回复条数与本次事件的输出格式不匹配": "The number of reply entries does not match the event format.",
    "回复字段或正文与输出格式不匹配": "The reply fields or content do not match the output format.",
    "日志 Mod": "Log Mod",
    "日志 Mod 调试": "Log Mod Debugger",
    "启动测试游戏": "Start Test Game",
    "停止测试游戏": "Stop Test Game",
    "启用 Mod": "Enable Mod",
    "调用API": "Use API",
    "共享原作存档": "Share Game Saves",
    "Debug解锁催眠": "Unlock Hypnosis",
    "API 设置": "API Settings",
    "切换配置": "Switch Profile",
    "当前配置 {save}": "Profile {save}",
    "启动游戏后，事件会自动出现在左侧。": "Events will appear on the left once the game starts.",
    "游戏进度": "Game Progress",
    "Debug 空间": "Debug Workspace",
    "重新生成选中回复": "Regenerate Selected Reply",
    "打开 Debug 空间": "Open Debug Workspace",
    "响应 JSON": "Response JSON",
    "日志输出 / Mod 调度": "Log Output / Mod Dispatch",
    "游戏运行中请直接点击游戏日志下方的「重新生成」按钮，以保持游戏画面与记忆同步。": "Use Regenerate under the in-game log to keep the display and memory in sync.",
    "游戏未运行时不直接修改已确认的历史记忆；请启动游戏后使用游戏内「重新生成」。": "Start the game and use Regenerate under the log to update a confirmed reply.",
    "游戏内开关更新失败：{error}": "Could not update the in-game toggle: {error}",
    "请停止游戏后切换 Mod 配置。原作读档会自动切换对话记忆。": "Stop the game before switching profiles. Loading a game save restores its dialogue memory.",
    "正在收尾上一次 API 请求，请稍后启动。": "Finishing the previous API request. Try starting again in a moment.",
    "正在启动并连接事件 Hook…": "Starting the game and connecting to the event hook…",
    "读取 Hook 失败：{error}": "Could not read the event hook: {error}",
    "后台记忆 API 提示：{error}": "Background memory API: {error}",
    "后台记忆生成失败：{error}": "Could not generate background memory: {error}",
    "每日总结提示：{error}": "Daily summary: {error}",
    "每日总结失败：{error}": "Could not summarize the day: {error}",
    "该回复已无法重新生成": "This reply can no longer be regenerated.",
    "正在重新生成回复…": "Regenerating the reply…",
    "正在等待 API 回复…": "Waiting for the API…",
    "游戏日志回传失败：{error}": "Could not send the reply to the game log: {error}",
    "{day} 日 {slot}  AP {ap}": "Day {day}, {slot}  AP {ap}",
    "游戏已停止（{code}） · {count} 条记录": "Game stopped ({code}) · {count} records",
    "Hook 未连接。查看 {path}": "The event hook did not connect. See {path}",
    "游戏启动失败。查看 {path}": "The game could not start. See {path}",
    "API 回复": "API replies",
    "固定测试回复（仅调试器）": "Sample replies (Debugger only)",
    "Mod 已关闭": "Mod disabled",
    "Hook 已连接 · {count} 次推进 · {mode}": "Event hook connected · {count} events · {mode}",
    "Prompt JSON（等待游戏推进）": "Prompt JSON (waiting for an event)",
    "Prompt JSON（处理失败）": "Prompt JSON (processing failed)",
    "Prompt JSON（已收到 API 回复）": "Prompt JSON (API reply received)",
    "Prompt JSON（已生成固定回复）": "Prompt JSON (sample reply generated)",
    "Prompt JSON（回复失败）": "Prompt JSON (reply failed)",
    "Prompt JSON（预览 · 本事件无回复）": "Prompt JSON (preview · no reply for this event)",
    "本次行动：{last} tokens  |  累计总消耗：{total} tokens（主：{primary} / 次：{secondary}）": "Last action: {last} tokens  |  Total: {total} tokens (Primary: {primary} / Secondary: {secondary})",
    "存档 ID 使用小写字母、数字、短横线或下划线，首字符为字母或数字": "Use lowercase letters, digits, hyphens, or underscores in the save ID. Start with a letter or digit.",
    "请输入测试消息": "Enter a test message.",
    "已连接，获取到 {count} 个模型。": "Connected. Found {count} models.",
    "次要接口已连接，获取到 {count} 个模型。": "Connected to the secondary endpoint. Found {count} models.",
    "仅对手页可生成对手人设": "Open the Rival page to generate a rival persona.",
    "AI 已生成人设。请检查内容后保存。": "AI generated a persona. Review it before saving.",
    "已保存": "Saved",
    "已恢复默认": "Defaults restored",
    "未定": "Undecided",
    "LLM API 设置": "LLM API Settings",
    "主模型（前台对话）": "Primary Model (Dialogue)",
    "次要模型（后台行动 / 日结 / 总结，留空复用主接口或主模型）": "Secondary Model (Background and Summaries; uses primary settings when left blank)",
    "接口地址": "Endpoint",
    "模型": "Model",
    "测试对话": "Test Message",
    "跟随主模型": "Use Primary Model",
    "连接并获取模型": "Connect and Load Models",
    "发送测试": "Send Test",
    "正在处理…": "Working…",
    "API Key 已保存，留空沿用。": "API key saved. Leave the field blank to keep it.",
    "仅重要互动调用 API（推荐：对手互动/闲聊/独处）": "Call API for important interactions",
    "全部后台行动都调用 API": "Call API for all background activity",
    "仅本地模板（后台不调 API）": "Use local templates only",
    "女主系统提示词": "Heroine System Prompt",
    "黄毛对手系统提示词": "Rival System Prompt",
    "后台自主行动记忆提示词": "Background Memory Prompt",
    "每日摘要提示词": "Daily Summary Prompt",
    "长期记忆增量合并提示词": "Long-Term Memory Merge Prompt",
    "修改并保存后，下一轮对话立即生效（无需重启游戏）。": "Saved changes take effect on the next turn.",
    "刷新数据": "Refresh Data",
    "保存当前配置（热重载）": "Save Settings",
    "导出社区 .pck Mod": "Export Community .pck Mod",
    "角色人设与能力": "Personas and Abilities",
    "选择角色：": "Character:",
    "对手（黄毛）": "Rival",
    "AI 自动生成对手人设": "Generate Rival Persona with AI",
    "保存角色": "Save Character",
    "恢复该角色默认": "Restore Character Defaults",
    "性格定位：": "Archetype:",
    "人物简介与背景": "Biography and Background",
    "说话风格、口癖与称呼习惯": "Speech Style and Forms of Address",
    "自定义能力 / 附加规则（手写即生效）": "Custom Abilities and Rules",
    "对手原作性格分支人设": "Rival Personality Presets",
    "分支：": "Preset:",
    "三层记忆编辑": "Memory Editor",
    "查看/编辑角色：": "Character:",
    "保存三层记忆": "Save Memory",
    "读取最新记忆": "Reload Memory",
    "1. 长期记忆（跨日持久保留：核心关系 / 里程碑 / 约定 / 固定印象）": "1. Long-Term Memory",
    "2. 往日每日摘要（按「第N天：」分段）": "2. Daily Summaries (use Day N: headings)",
    "3. 今日实时流水": "3. Today's Journal",
    "系统提示词与策略": "System Prompts and Policies",
    "后台行动与容错策略": "Background Activity and Error Handling",
    "后台自由行动 / 对手互动策略：": "Background API Policy:",
    "API 报错时自动重试 1 次": "Retry once after an API error",
    "恢复全局默认": "Restore Global Defaults",
    "保存策略与提示词": "Save Policies and Prompts",
    "全局前后置词": "Global Prompt Wrappers",
    "前置词": "Prompt Prefix",
    "后置词": "Prompt Suffix",
    "当前局内预设：{preset}": "Active Preset: {preset}",
    "已保存「{actor}」人设与能力，下一轮立即生效。": "Saved persona and abilities for {actor}. Changes apply on the next turn.",
    "已将「{actor}」恢复为当前局内预设。": "Restored the active game preset for {actor}.",
    "已保存系统提示词与策略，下一轮立即生效。": "Saved system prompts and policies. Changes apply on the next turn.",
    "已保存全部 Debug 配置，下一轮对话立即热重载生效。": "Saved all Debug settings. Changes apply on the next turn.",
    "确认重置": "Confirm Reset",
    "确定要恢复全局前后置词、系统提示词与策略吗？": "Restore the global prompt wrappers, system prompts, and policies?",
    "已恢复全局默认。": "Restored global defaults.",
    "游戏已跨日，请先点击「刷新数据」再编辑往日摘要或今日流水（长期记忆可单独保存）。": "The game has moved to a new day. Refresh before editing summaries or today's journal. You can save long-term memory separately.",
    "记忆内容未变化，无需保存。": "Memory has no changes to save.",
    "保存记忆失败：{error}": "Could not save memory: {error}",
    "已保存「{actor}」修改的记忆层，下一轮立即生效。": "Saved the edited memory for {actor}. Changes apply on the next turn.",
    "未配置 API，无法自动生成对手人设。": "Configure an API to generate a rival persona.",
    "正在调用 AI 生成黄毛对手人设…": "Generating a rival persona…",
    "AI 生成对手人设失败：{error}": "Could not generate a rival persona: {error}",
    "AI 已生成新的对手人设！请检查内容后点击「保存角色」生效。": "Persona generated. Review it and select Save Character.",
    "导出社区版 Godot .pck Mod 包": "Export Community Godot .pck Mod",
    "导出 .pck 失败：{error}": "Could not export the .pck: {error}",
    "已导出社区 .pck（{files} 个 Mod 脚本，{size} 字节）：{name}": "Exported {name} ({files} Mod scripts, {size} bytes).",
    "语言": "Language",
    "跟随游戏 (Auto)": "Follow Game (Auto)",
}


def t(key, locale="zh_CN", **kwargs) -> str:
    text = ENGLISH.get(key, key) if normalize_locale(locale) == "en" else key
    return text.format(**kwargs) if kwargs else text


_CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff\uf900-\ufaff]")


def has_cjk(value):
    return isinstance(value, str) and _CJK.search(value) is not None

class LocalizedLabels:
    """Keep Tk widget captions and notebook tabs in sync with a window's locale."""

    def __init__(self, locale="zh_CN"):
        self.locale = normalize_locale(locale)
        self._bindings = []

    def translate(self, key, **kwargs):
        return t(key, self.locale, **kwargs)

    def widget(self, widget):
        self._bind(lambda text: widget.configure(text=text), widget.cget("text"))
        return widget

    def tab(self, notebook, page, key):
        notebook.add(page)
        self._bind(lambda text: notebook.tab(page, text=text), key)

    def title(self, window, key):
        self._bind(window.title, key)

    def _bind(self, setter, key):
        self._bindings.append((setter, key))
        setter(self.translate(key))

    def set_locale(self, locale):
        self.locale = normalize_locale(locale)
        for setter, key in self._bindings:
            setter(self.translate(key))

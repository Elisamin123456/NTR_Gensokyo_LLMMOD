"""Interactive Debug Workspace for hot-editing personas, capabilities, prompts, and 3-tier memory."""
from __future__ import annotations

from pathlib import Path
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from tkinter.scrolledtext import ScrolledText

from .api_client import APIClient
from .pck_builder import build_mod_pck
from .persona_store import ACTOR_LABELS, ALL_ACTORS, BACKGROUND_API_MODES


MODE_LABELS = {
    "important_only": "仅重要互动调用 API（推荐：对手互动/闲聊/独处）",
    "all": "全部后台行动都调用 API",
    "template_only": "仅本地模板（后台不调 API）",
}
LABEL_TO_MODE = {label: key for key, label in MODE_LABELS.items()}
RIVAL_PERSONALITIES = ("旁观", "病弱", "温柔", "强势")
PROMPT_TITLES = (
    ("heroine", "女主系统提示词"),
    ("rival", "黄毛对手系统提示词"),
    ("background", "后台自主行动记忆提示词"),
    ("daily_summary", "每日摘要提示词"),
    ("long_term_merge", "长期记忆增量合并提示词"),
)


def _set_text(widget: ScrolledText, value: str) -> None:
    widget.delete("1.0", "end")
    widget.insert("1.0", value or "")


def _get_text(widget: ScrolledText) -> str:
    return widget.get("1.0", "end-1c").strip()


class DebugWorkspace(ttk.Frame):
    """Hot-reloadable editor for personas, capabilities, system prompts, and 3-tier memory."""

    def __init__(self, parent, *, get_scheduler, get_api_bridge, get_latest_rival_context=None):
        super().__init__(parent, padding=8)
        self._get_scheduler = get_scheduler
        self._get_api = get_api_bridge
        self._get_rival_context = get_latest_rival_context
        self._gen_future = None

        self.status_var = tk.StringVar(value="修改并保存后，下一轮对话立即生效（无需重启游戏）。")
        self.char_actor = tk.StringVar(value="reimu")
        self.rival_preset_key = tk.StringVar(value="温柔")
        self.mem_actor = tk.StringVar(value="reimu")
        self.bg_mode_label = tk.StringVar(value=MODE_LABELS["important_only"])
        self.auto_retry_var = tk.BooleanVar(value=True)

        self._build_header()
        self.subtabs = ttk.Notebook(self)
        self.subtabs.pack(fill="both", expand=True, pady=(6, 0))

        self._build_character_tab()
        self._build_memory_tab()
        self._build_system_tab()
        self.refresh_all()

    def _store(self):
        return self._get_scheduler().persona_store

    def _build_header(self) -> None:
        bar = ttk.Frame(self)
        bar.pack(fill="x")
        ttk.Button(bar, text="刷新数据", command=self.refresh_all).pack(side="left")
        ttk.Button(bar, text="保存当前配置（热重载）", command=self.save_all_config).pack(side="left", padx=6)
        ttk.Button(bar, text="导出社区 .pck Mod", command=self.export_pck).pack(side="left", padx=6)
        ttk.Label(bar, textvariable=self.status_var).pack(side="left", padx=10)

    def _build_character_tab(self) -> None:
        tab = ttk.Frame(self.subtabs, padding=8)
        self.subtabs.add(tab, text="角色人设与能力")

        top = ttk.Frame(tab)
        top.pack(fill="x", pady=(0, 6))
        ttk.Label(top, text="选择角色：").pack(side="left")
        for actor in ALL_ACTORS:
            label = f"{ACTOR_LABELS[actor]}（黄毛）" if actor == "rival" else ACTOR_LABELS[actor]
            ttk.Radiobutton(
                top, text=label, value=actor, variable=self.char_actor, command=self._load_character_form
            ).pack(side="left", padx=4)

        actions = ttk.Frame(top)
        actions.pack(side="right")
        self.ai_rival_btn = ttk.Button(actions, text="AI 自动生成对手人设", command=self.generate_rival_ai)
        self.ai_rival_btn.pack(side="left", padx=4)
        ttk.Button(actions, text="保存角色", command=self.save_character_form).pack(side="left", padx=4)
        ttk.Button(actions, text="恢复该角色默认", command=self.reset_character_form).pack(side="left", padx=4)

        arch_row = ttk.Frame(tab)
        arch_row.pack(fill="x", pady=(0, 6))
        ttk.Label(arch_row, text="性格定位：").pack(side="left")
        self.archetype_entry = ttk.Entry(arch_row)
        self.archetype_entry.pack(side="left", fill="x", expand=True, padx=(4, 0))

        grid = ttk.Panedwindow(tab, orient="horizontal")
        grid.pack(fill="both", expand=True)

        left = ttk.Frame(grid)
        right = ttk.Frame(grid)
        grid.add(left, weight=1)
        grid.add(right, weight=1)

        self.bio_box = self._labeled_editor(left, "人物简介与背景", height=7)
        self.style_box = self._labeled_editor(left, "说话风格、口癖与称呼习惯", height=6)
        self.rel_box = self._labeled_editor(right, "关系阶段行为指引", height=6)
        self.cap_box = self._labeled_editor(right, "自定义能力 / 附加规则（手写即生效）", height=5)

        self.rival_preset_frame = ttk.Labelframe(right, text="对手原作性格分支人设", padding=6)
        preset_bar = ttk.Frame(self.rival_preset_frame)
        preset_bar.pack(fill="x", pady=(0, 4))
        ttk.Label(preset_bar, text="分支：").pack(side="left")
        for key in RIVAL_PERSONALITIES:
            ttk.Radiobutton(
                preset_bar, text=key, value=key, variable=self.rival_preset_key,
                command=self._load_rival_preset_box,
            ).pack(side="left", padx=4)
        self.rival_preset_box = ScrolledText(self.rival_preset_frame, height=4, wrap="word")
        self.rival_preset_box.pack(fill="both", expand=True)

    def _build_memory_tab(self) -> None:
        tab = ttk.Frame(self.subtabs, padding=8)
        self.subtabs.add(tab, text="三层记忆编辑")

        top = ttk.Frame(tab)
        top.pack(fill="x", pady=(0, 6))
        ttk.Label(top, text="查看/编辑角色：").pack(side="left")
        for actor in ALL_ACTORS:
            ttk.Radiobutton(
                top, text=ACTOR_LABELS[actor], value=actor, variable=self.mem_actor,
                command=self.refresh_memory_tab,
            ).pack(side="left", padx=4)
        ttk.Button(top, text="保存三层记忆", command=self.save_memory_tab).pack(side="right", padx=4)
        ttk.Button(top, text="读取最新记忆", command=self.refresh_memory_tab).pack(side="right", padx=4)

        panes = ttk.Panedwindow(tab, orient="vertical")
        panes.pack(fill="both", expand=True)

        f1 = ttk.Labelframe(panes, text="1. 长期记忆（跨日持久保留：核心关系 / 里程碑 / 约定 / 固定印象）", padding=4)
        f2 = ttk.Labelframe(panes, text="2. 往日每日摘要（按「第N天：」分段）", padding=4)
        f3 = ttk.Labelframe(panes, text="3. 今日实时流水", padding=4)
        panes.add(f1, weight=2)
        panes.add(f2, weight=2)
        panes.add(f3, weight=2)

        self.lt_box = ScrolledText(f1, height=6, wrap="word")
        self.lt_box.pack(fill="both", expand=True)
        self.sum_box = ScrolledText(f2, height=6, wrap="word")
        self.sum_box.pack(fill="both", expand=True)
        self.today_box = ScrolledText(f3, height=6, wrap="word")
        self.today_box.pack(fill="both", expand=True)

    def _build_system_tab(self) -> None:
        tab = ttk.Frame(self.subtabs, padding=8)
        self.subtabs.add(tab, text="系统提示词与策略")

        policy = ttk.Labelframe(tab, text="后台行动与容错策略", padding=8)
        policy.pack(fill="x", pady=(0, 8))
        row = ttk.Frame(policy)
        row.pack(fill="x")
        ttk.Label(row, text="后台自由行动 / 对手互动策略：").pack(side="left")
        combo = ttk.Combobox(
            row, textvariable=self.bg_mode_label, values=list(MODE_LABELS.values()),
            state="readonly", width=44,
        )
        combo.pack(side="left", padx=6)
        ttk.Checkbutton(
            row, text="API 报错时自动重试 1 次", variable=self.auto_retry_var
        ).pack(side="left", padx=12)
        ttk.Button(row, text="恢复全部默认", command=self.reset_all_config).pack(side="right")
        ttk.Button(row, text="保存策略与提示词", command=self.save_system_tab).pack(side="right", padx=6)

        prompt_tabs = ttk.Notebook(tab)
        prompt_tabs.pack(fill="both", expand=True)
        self.prompt_boxes: dict[str, ScrolledText] = {}
        for key, title in PROMPT_TITLES:
            frame = ttk.Frame(prompt_tabs, padding=6)
            prompt_tabs.add(frame, text=title)
            box = ScrolledText(frame, height=10, wrap="word")
            box.pack(fill="both", expand=True)
            self.prompt_boxes[key] = box

    def _labeled_editor(self, parent, title: str, height: int = 6) -> ScrolledText:
        frame = ttk.Labelframe(parent, text=title, padding=4)
        frame.pack(fill="both", expand=True, pady=(0, 6))
        box = ScrolledText(frame, height=height, wrap="word")
        box.pack(fill="both", expand=True)
        return box

    def refresh_all(self) -> None:
        self._load_character_form()
        self.refresh_memory_tab()
        self._load_system_tab()

    def _load_character_form(self) -> None:
        actor = self.char_actor.get()
        cfg = self._store().load()
        data = cfg["characters"].get(actor, {})
        self.archetype_entry.delete(0, "end")
        self.archetype_entry.insert(0, data.get("archetype", ""))
        _set_text(self.bio_box, data.get("bio", ""))
        _set_text(self.style_box, data.get("speech_style", ""))
        _set_text(self.rel_box, data.get("relationship_guide", ""))
        _set_text(self.cap_box, data.get("capabilities", ""))
        if actor == "rival":
            self.rival_preset_frame.pack(fill="both", expand=True, pady=(0, 4))
            self.ai_rival_btn.configure(state="normal")
            self._load_rival_preset_box()
        else:
            self.rival_preset_frame.pack_forget()
            self.ai_rival_btn.configure(state="disabled")

    def _load_rival_preset_box(self) -> None:
        cfg = self._store().load()
        presets = cfg["characters"].get("rival", {}).get("personality_presets", {})
        _set_text(self.rival_preset_box, presets.get(self.rival_preset_key.get(), ""))

    def save_character_form(self) -> None:
        actor = self.char_actor.get()
        cfg = self._store().load()
        entry = cfg["characters"].setdefault(actor, {})
        entry["archetype"] = self.archetype_entry.get().strip()
        entry["bio"] = _get_text(self.bio_box)
        entry["speech_style"] = _get_text(self.style_box)
        entry["relationship_guide"] = _get_text(self.rel_box)
        entry["capabilities"] = _get_text(self.cap_box)
        if actor == "rival":
            presets = entry.setdefault("personality_presets", {})
            presets[self.rival_preset_key.get()] = _get_text(self.rival_preset_box)
        self._store().save(cfg)
        self.status_var.set(f"已保存「{ACTOR_LABELS[actor]}」人设与能力，下一轮立即生效。")

    def reset_character_form(self) -> None:
        actor = self.char_actor.get()
        self._store().reset(section="character", actor=actor)
        self._load_character_form()
        self.status_var.set(f"已将「{ACTOR_LABELS[actor]}」恢复为默认原作人设。")

    def _load_system_tab(self) -> None:
        cfg = self._store().load()
        mode = cfg.get("background_api_mode", "important_only")
        self.bg_mode_label.set(MODE_LABELS.get(mode, MODE_LABELS["important_only"]))
        self.auto_retry_var.set(bool(cfg.get("auto_retry_on_error", True)))
        prompts = cfg.get("system_prompts", {})
        for key, box in self.prompt_boxes.items():
            _set_text(box, prompts.get(key, ""))

    def save_system_tab(self) -> None:
        cfg = self._store().load()
        mode = LABEL_TO_MODE.get(self.bg_mode_label.get(), "important_only")
        cfg["background_api_mode"] = mode if mode in BACKGROUND_API_MODES else "important_only"
        cfg["auto_retry_on_error"] = bool(self.auto_retry_var.get())
        prompts = cfg.setdefault("system_prompts", {})
        for key, box in self.prompt_boxes.items():
            prompts[key] = _get_text(box)
        self._store().save(cfg)
        self.status_var.set("已保存系统提示词与策略，下一轮立即生效。")

    def save_all_config(self) -> None:
        self.save_character_form()
        self.save_system_tab()
        self.status_var.set("已保存全部 Debug 配置，下一轮对话立即热重载生效。")

    def reset_all_config(self) -> None:
        if not messagebox.askyesno("确认重置", "确定要将所有角色人设、能力与系统提示词恢复为默认吗？（不会清除已有记忆）"):
            return
        self._store().reset()
        self.refresh_all()
        self.status_var.set("已恢复全部默认人设与系统提示词。")

    def refresh_memory_tab(self) -> None:
        actor = self.mem_actor.get()
        scheduler = self._get_scheduler()
        if hasattr(scheduler, "memory_tiers"):
            tiers = scheduler.memory_tiers(actor)
        else:
            name = ACTOR_LABELS.get(actor, actor)
            tiers = {"long_term": "", "summaries": "", "today": scheduler.character_memory.current(actor, name, scheduler.day)}
        lt, sm, td = tiers.get("long_term", ""), tiers.get("summaries", ""), tiers.get("today", "")
        self._loaded_tiers = (actor, scheduler.day, lt.strip(), sm.strip(), td.strip())
        _set_text(self.lt_box, lt)
        _set_text(self.sum_box, sm)
        _set_text(self.today_box, td)

    def refresh_memory_if_clean(self) -> None:
        prev = getattr(self, "_loaded_tiers", None)
        if prev is None:
            self.refresh_memory_tab()
            return
        actor = self.mem_actor.get()
        lt, sm, td = _get_text(self.lt_box), _get_text(self.sum_box), _get_text(self.today_box)
        if prev[0] == actor and (lt, sm, td) == (prev[2], prev[3], prev[4]):
            self.refresh_memory_tab()

    def save_memory_tab(self) -> None:
        actor = self.mem_actor.get()
        scheduler = self._get_scheduler()
        lt, sm, td = _get_text(self.lt_box), _get_text(self.sum_box), _get_text(self.today_box)
        prev = getattr(self, "_loaded_tiers", None)
        same_actor = prev is not None and prev[0] == actor
        day_changed = same_actor and prev[1] != scheduler.day
        lt_arg = None if (same_actor and lt == prev[2]) else lt
        sm_arg = None if (same_actor and sm == prev[3]) else sm
        td_arg = None if (same_actor and td == prev[4]) else td
        if day_changed and (sm_arg is not None or td_arg is not None):
            self.status_var.set("游戏已跨日，请先点击「刷新数据」再编辑往日摘要或今日流水（长期记忆可单独保存）。")
            return
        if lt_arg is None and sm_arg is None and td_arg is None:
            self.status_var.set("记忆内容未变化，无需保存。")
            return
        try:
            if hasattr(scheduler, "save_memory_tiers"):
                scheduler.save_memory_tiers(actor, lt_arg, sm_arg, td_arg)
            else:
                name = ACTOR_LABELS.get(actor, actor)
                scheduler.character_memory.edit(actor, name, scheduler.day, td)
        except (OSError, ValueError) as exc:
            self.status_var.set(f"保存记忆失败：{exc}")
            return
        self.refresh_memory_tab()
        self.status_var.set(f"已保存「{ACTOR_LABELS[actor]}」修改的记忆层，下一轮立即生效。")

    def generate_rival_ai(self) -> None:
        api_bridge = self._get_api()
        if not api_bridge:
            self.status_var.set("未配置 API，无法自动生成对手人设。")
            return
        settings = api_bridge.settings()
        if not settings.address.strip() or not settings.model.strip():
            self.status_var.set("请先在「API 设置」中连接并选择模型。")
            return
        context = self._get_rival_context() if self._get_rival_context else {}
        if not context:
            context = {"性格": self.rival_preset_key.get(), "强度": "强", "真命": "未定", "目标": "未定"}
        self.ai_rival_btn.configure(state="disabled")
        self.status_var.set("正在调用 AI 生成黄毛对手人设…")
        client = APIClient(settings)
        self._gen_future = api_bridge.pool.submit(client.generate_rival_persona, context)
        self.after(200, self._poll_rival_ai)

    def _poll_rival_ai(self) -> None:
        if self._gen_future is None:
            return
        if not self._gen_future.done():
            self.after(200, self._poll_rival_ai)
            return
        future = self._gen_future
        self._gen_future = None
        if self.char_actor.get() == "rival":
            self.ai_rival_btn.configure(state="normal")
        try:
            generated = future.result()
        except Exception as exc:
            self.status_var.set(f"AI 生成对手人设失败：{exc}")
            return
        if self.char_actor.get() != "rival":
            self.char_actor.set("rival")
            self._load_character_form()
        if generated.get("bio"):
            _set_text(self.bio_box, generated["bio"])
        if generated.get("speech_style"):
            _set_text(self.style_box, generated["speech_style"])
        if generated.get("relationship_guide"):
            _set_text(self.rel_box, generated["relationship_guide"])
        self.status_var.set("AI 已生成新的对手人设！请检查内容后点击「保存角色」生效。")

    def export_pck(self) -> None:
        default_dir = Path(__file__).resolve().parent / ".local" / "publish"
        default_dir.mkdir(parents=True, exist_ok=True)
        selected = filedialog.asksaveasfilename(
            title="导出社区版 Godot .pck Mod 包",
            initialdir=str(default_dir),
            initialfile="ntr_gensokyo_llm_mod.pck",
            defaultextension=".pck",
            filetypes=[("Godot Resource Pack", "*.pck"), ("All Files", "*.*")],
        )
        if not selected:
            return
        try:
            report = build_mod_pck(Path(selected))
        except OSError as exc:
            self.status_var.set(f"导出 .pck 失败：{exc}")
            return
        self.status_var.set(
            f"已导出社区 .pck（{report['file_count']} 个 Mod 脚本，{report['bytes']} 字节）：{Path(selected).name}"
        )

"""One window for the V2 event stream and offline prompt inspection."""
from dataclasses import replace
import json
import tkinter as tk
from tkinter import ttk
from tkinter.scrolledtext import ScrolledText

from .api_client import APIClient, API_PATH
from .api_settings import SettingsBridge, show_settings
from .debug_workspace import DebugWorkspace
from .event_hook import numeric_stats, split_event
from .game_debug import PROJECT_ROOT, start_test_game
from .i18n import LocalizedLabels, language_preference, normalize_locale, t
from .model_prompt import SLOTS
from .live_prompt import DEFAULT_SAVE_ID, SAVE_ROOT, SavePromptScheduler


def show_text(widget, text):
    widget.configure(state="normal")
    widget.delete("1.0", "end")
    widget.insert("1.0", text)
    widget.configure(state="disabled")


def show_json(widget, value):
    show_text(widget, json.dumps(value, ensure_ascii=False, indent=2) if value is not None else "")


def json_box(parent, height=12):
    box = ScrolledText(parent, height=height, width=20, wrap="word", undo=False)
    box.pack(fill="both", expand=True)
    return box


def reply_lines(turn):
    if isinstance(turn, dict) or turn.response is None or not turn.result.get("api"):
        return []
    sources = {row["source_log_id"].split("#", 1)[0] for row in turn.result["log_output"]["segments"]}
    return [line for line in turn.result["rendered_log"] if line["source_log_id"] in sources]


def publish_turn(hook, record, turn, attempt=0):
    result = turn if isinstance(turn, dict) else turn.result
    hook.publish_log_reply(record, reply_lines(turn), attempt, error=result.get("error", ""))


class Debugger:
    locale = "zh_CN"
    game_locale = "zh_CN"
    api = None
    allow_mock = True
    _api_turn = None
    _daily_work = None
    _bg_work = None
    _deferred = ()
    _log_mode = None

    def __init__(self, root, profile, save_id=DEFAULT_SAVE_ID, *, enable_mod=True, allow_mock=True,
                 save_root=SAVE_ROOT, api_path=API_PATH):
        self.root, self.profile = root, profile
        self.channel = None
        self.hook = None
        self.ready = False
        self.records = []
        self.turns = []
        self.offset = 0
        self.save_root = save_root
        self.allow_mock = allow_mock
        self.api = SettingsBridge(api_path)
        self.ui_language = self.api.settings().ui_language
        self.locale = self.game_locale if self.ui_language == "auto" else self.ui_language
        self._labels = LocalizedLabels(self.locale)
        self._settings_dialogs = []
        self.scheduler = SavePromptScheduler(save_root, save_id, allow_mock=allow_mock, locale=self.locale)
        self.save_id = tk.StringVar(value=save_id)
        self.active_save = tk.StringVar(value=t("当前配置 {save}", self.locale, save=save_id))
        self.mod_enabled = tk.BooleanVar(value=enable_mod)
        self.call_api = tk.BooleanVar(value=self.api.settings().call_api)
        self._original_save_dir = PROJECT_ROOT.parent / "save"
        self.share_original_save = tk.BooleanVar(value=self._original_save_dir.is_dir())
        self.debug_hypno = tk.BooleanVar(value=allow_mock)
        self.prompt_title = tk.StringVar(value="Prompt JSON")
        self.status = tk.StringVar()
        self._set_status("启动游戏后，事件会自动出现在左侧。")
        self._labels.title(root, "日志 Mod 调试")
        root.geometry("1120x720")
        root.minsize(760, 460)
        root.protocol("WM_DELETE_WINDOW", self.close)

        toolbar = ttk.Frame(root, padding=(10, 8))
        toolbar.pack(fill="x")
        self.launch_button = ttk.Button(toolbar, command=self.toggle_game)
        self.launch_button.configure(text=t("启动测试游戏", self.locale))
        self.launch_button.pack(side="left")
        self._labels.widget(ttk.Checkbutton(toolbar, text="启用 Mod", variable=self.mod_enabled,
                        command=self.toggle_mod)).pack(side="left", padx=10)
        if self.allow_mock:
            self._labels.widget(ttk.Checkbutton(toolbar, text="调用API", variable=self.call_api,
                            command=self.toggle_api)).pack(side="left", padx=5)
        if self._original_save_dir.is_dir():
            self._labels.widget(ttk.Checkbutton(toolbar, text="共享原作存档", variable=self.share_original_save)).pack(side="left", padx=5)
        if self.allow_mock:
            self._labels.widget(ttk.Checkbutton(toolbar, text="Debug解锁催眠", variable=self.debug_hypno)).pack(side="left", padx=5)
        self._labels.widget(ttk.Button(toolbar, text="API 设置", command=self._open_api_settings)).pack(side="left", padx=5)
        save_entry = ttk.Entry(toolbar, textvariable=self.save_id, width=16)
        save_entry.pack(side="left")
        save_entry.bind("<Return>", self.switch_save)
        self._labels.widget(ttk.Button(toolbar, text="切换配置", command=self.switch_save)).pack(side="left", padx=4)
        ttk.Label(toolbar, textvariable=self.active_save).pack(side="left", padx=5)
        language_row = ttk.Frame(root, padding=(10, 0, 10, 4))
        language_row.pack(fill="x")
        self._labels.widget(ttk.Label(language_row, text="语言")).pack(side="left")
        self.language_picker = ttk.Combobox(language_row, state="readonly", width=20)
        self.language_picker.pack(side="left", padx=6)
        self._show_language_choices()
        self.language_picker.bind("<<ComboboxSelected>>", self._language_selected)
        ttk.Label(root, textvariable=self.status, padding=(10, 0, 10, 6)).pack(fill="x")

        self.token_label_var = tk.StringVar(master=root)
        self.token_bar = ttk.Frame(root, padding=(10, 4))
        self.token_bar.pack(side="bottom", fill="x")
        ttk.Label(self.token_bar, textvariable=self.token_label_var, anchor="center").pack(fill="x")

        layout = ttk.Panedwindow(root, orient="horizontal")
        layout.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        history = ttk.Frame(layout)
        layout.add(history, weight=1)
        self._labels.widget(ttk.Label(history, text="游戏进度")).pack(anchor="w", pady=(0, 6))
        scrollbar = ttk.Scrollbar(history, orient="vertical")
        scrollbar.pack(side="right", fill="y")
        self.history = tk.Listbox(history, width=34, exportselection=False, yscrollcommand=scrollbar.set)
        self.history.pack(fill="both", expand=True)
        scrollbar.configure(command=self.history.yview)
        self.history.bind("<<ListboxSelect>>", self.select_event)

        self.tabs = ttk.Notebook(layout)
        layout.add(self.tabs, weight=3)
        event_page = ttk.Frame(self.tabs, padding=8)
        stats_page = ttk.Frame(self.tabs, padding=8)
        self.io_page = ttk.Frame(self.tabs, padding=8)
        for page, title in ((event_page, "Event"), (stats_page, "Stats"), (self.io_page, "IO / Prompt")):
            self._labels.tab(self.tabs, page, title)
        self.event_box = json_box(event_page)
        self.stats_box = json_box(stats_page)
        self.build_io()
        self.debug_workspace = DebugWorkspace(
            self.tabs,
            get_scheduler=lambda: self.scheduler,
            get_api_bridge=lambda: self.api,
            get_latest_rival_context=self._latest_rival_context,
            locale=self.locale,
        )
        self._labels.tab(self.tabs, self.debug_workspace, "Debug 空间")
        self.poll()

    def _set_status(self, key, **values):
        self._status_message = key, values
        self.status.set(t(key, self.locale, **{name: t(value, self.locale) if name == "mode" else value
                                             for name, value in values.items()}))

    def _show_language_choices(self):
        self.language_picker.configure(values=(t("跟随游戏 (Auto)", self.locale), "中文", "English"))
        self.language_picker.current(("auto", "zh_CN", "en").index(self.ui_language))

    def _language_selected(self, _event=None):
        choice = self.language_picker.current()
        if choice >= 0:
            try:
                self.set_ui_language(("auto", "zh_CN", "en")[choice])
            except (OSError, ValueError) as exc:
                self._show_language_choices()
                self._set_status(str(exc))

    def set_ui_language(self, preference):
        preference = language_preference(preference)
        self.api.update(ui_language=preference)
        self.ui_language = preference
        locale = self.game_locale if preference == "auto" else preference
        if not self.channel or self.channel.process.poll() is not None:
            self.scheduler.set_locale(locale)
        self._apply_locale(locale)
        self._refresh_workspace_locale()

    def _apply_locale(self, locale):
        if self.locale == locale:
            return
        self.locale = locale
        self._labels.set_locale(locale)
        self._show_language_choices()
        running = self.channel and self.channel.process.poll() is None
        self.launch_button.configure(text=t("停止测试游戏" if running else "启动测试游戏", locale))
        self.active_save.set(t("当前配置 {save}", locale, save=self.scheduler.save_id))
        key, values = self._status_message
        self._set_status(key, **values)
        selection = self.history.curselection()
        if self.records:
            self.history.delete(0, "end")
            for record in self.records:
                self.history.insert("end", self._history_row(record))
            if selection:
                self.history.selection_set(selection[0])
        self.select_event()
        self.debug_workspace.set_locale(locale)
        self._settings_dialogs = [dialog for dialog in self._settings_dialogs if dialog.winfo_exists()]
        for dialog in self._settings_dialogs:
            dialog.set_locale(locale)
        self.refresh_token_usage()

    def _read_game_locale(self):
        language = None
        for read in (self.hook.state, self.hook.status):
            try:
                language = read().get("language")
            except (OSError, ValueError):
                continue
            if language:
                break
        if language:
            self.game_locale = normalize_locale(language)
            if getattr(self, "ui_language", None) == "auto":
                self._apply_locale(self.game_locale)

    def _refresh_workspace_locale(self):
        workspace = getattr(self, "debug_workspace", None)
        if workspace is not None and workspace.form_locale != self.scheduler.locale:
            workspace.form_locale = self.scheduler.locale
            workspace.refresh_clean()

    def _history_row(self, record):
        event, state = record["event"], record["state_after"]
        label = event["kind"] + (f' / {event["id"]}' if event["id"] else "")
        slot = state.get("slot", "")
        if self.locale == "en" and slot in SLOTS:
            slot = t(SLOTS[slot], self.locale)
        progress = t("{day} 日 {slot}  AP {ap}", self.locale, day=state.get("day", "?"), slot=slot, ap=state.get("ap", "?"))
        return f'#{record["sequence"]}  {label}  ·  {progress}  [{self.scheduler.save_id}]'

    def _open_api_settings(self):
        self._settings_dialogs.append(show_settings(self.root, self.api, self.locale))

    def _latest_rival_context(self):
        for record in reversed(self.records):
            ctx = record.get("character_context", {}).get("rival")
            if isinstance(ctx, dict) and ctx:
                return ctx
        return {}

    def build_io(self):
        io_bar = ttk.Frame(self.io_page)
        io_bar.pack(fill="x", pady=(0, 6))
        self._labels.widget(ttk.Button(io_bar, text="重新生成选中回复", command=self.regenerate_selected)).pack(side="left")
        self._labels.widget(ttk.Button(io_bar, text="打开 Debug 空间", command=lambda: self.tabs.select(self.debug_workspace))).pack(side="left", padx=6)
        panes = ttk.Panedwindow(self.io_page, orient="horizontal")
        panes.pack(fill="both", expand=True)
        preview = ttk.Labelframe(panes, padding=6)
        preview.configure(labelwidget=ttk.Label(preview, textvariable=self.prompt_title))
        response = self._labels.widget(ttk.Labelframe(panes, text="响应 JSON", padding=6))
        panes.add(preview, weight=1)
        panes.add(response, weight=1)
        self.prompt_box = json_box(preview)
        self.response_box = json_box(response)
        decoded = self._labels.widget(ttk.Labelframe(self.io_page, text="日志输出 / Mod 调度", padding=6))
        decoded.pack(fill="x", pady=(8, 0))
        self.decoded_box = json_box(decoded, height=8)
        self.select_event()

    def regenerate_selected(self):
        if self.channel and self.channel.process.poll() is None:
            self._set_status("游戏运行中请直接点击游戏日志下方的「重新生成」按钮，以保持游戏画面与记忆同步。")
            return
        self._set_status("游戏未运行时不直接修改已确认的历史记忆；请启动游戏后使用游戏内「重新生成」。")

    def toggle_mod(self):
        try:
            if self.hook:
                self.sync_log_mode(self.uses_api(self.api.settings() if self.api else None))
        except OSError as exc:
            self._set_status("游戏内开关更新失败：{error}", error=exc)
        self.select_event()

    def uses_api(self, settings):
        return settings is not None and (not self.allow_mock or settings.call_api)

    def sync_log_mode(self, call_api):
        mode = (self.mod_enabled.get(), call_api)
        if self._log_mode != mode:
            self.hook.set_log_mode(*mode)
            self._log_mode = mode

    def toggle_api(self):
        try:
            self.api.update(call_api=self.call_api.get())
            self.toggle_mod()
        except (OSError, ValueError) as exc:
            self._set_status(str(exc))

    def switch_save(self, _event=None):
        save_id = self.save_id.get().strip()
        if save_id == self.scheduler.save_id:
            return
        if self.channel and self.channel.process.poll() is None:
            self._set_status("请停止游戏后切换 Mod 配置。原作读档会自动切换对话记忆。")
            return
        try:
            scheduler = SavePromptScheduler(self.save_root, save_id, allow_mock=self.allow_mock, locale=self.locale)
            if self.hook:
                self.read_session()
        except (OSError, ValueError) as exc:
            self._set_status(str(exc))
            return
        self.scheduler = scheduler
        self.active_save.set(t("当前配置 {save}", self.locale, save=save_id))
        self.debug_workspace.refresh_all()

    def toggle_game(self):
        if self.channel and self.channel.process.poll() is None:
            self.channel.stop()
            self.read_session()
            return
        if self._api_turn or self._daily_work:
            self.read_session()
            if self._api_turn or self._daily_work:
                self._set_status("正在收尾上一次 API 请求，请稍后启动。")
                return
        try:
            if self.hook:
                self.scheduler.start_session()
            launch_profile = self.profile
            if launch_profile is not None:
                env = dict(launch_profile.environment)
                share = getattr(self, "share_original_save", None)
                if share is not None and share.get() and self._original_save_dir.is_dir():
                    env["LLM_MOD_SAVE_DIR"] = str(self._original_save_dir)
                debug_hypno = getattr(self, "debug_hypno", None)
                if self.allow_mock and debug_hypno is not None and debug_hypno.get():
                    env["LLM_MOD_DEBUG_HYPNO"] = "1"
                launch_profile = replace(launch_profile, environment=env)
            self.channel = start_test_game(launch_profile)
        except (OSError, ValueError, RuntimeError) as exc:
            self._set_status(str(exc))
            return
        self.hook = self.channel.event_hook()
        self._log_mode = None
        self.scheduler.bind(self.hook)
        self.records, self.turns, self.offset, self.ready = [], [], 0, False
        self.history.delete(0, "end")
        self.launch_button.configure(text=t("停止测试游戏", self.locale))
        self._set_status("正在启动并连接事件 Hook…")
        self.toggle_mod()

    def poll(self):
        try:
            if self.hook:
                self.read_session()
            else:
                self.refresh_token_usage()
        except (OSError, ValueError) as exc:
            self._set_status("读取 Hook 失败：{error}", error=exc)
        self.root.after(350, self.poll)

    def refresh_token_usage(self):
        usage = self.scheduler.token_usage()
        label = getattr(self, "token_label_var", None)
        if label is not None:
            action = usage["last_action_tokens"]
            text = t("本次行动：{last} tokens  |  累计总消耗：{total} tokens（主：{primary} / 次：{secondary}）",
                     self.locale, last=action if action is not None else "--", total=usage["total_tokens"],
                     primary=usage["primary_tokens"], secondary=usage["secondary_tokens"])
            if label.get() != text:
                label.set(text)
        hook = getattr(self, "hook", None)
        if hook is not None:
            state = (hook.directory, usage)
            if state != getattr(self, "_published_token_usage", None):
                hook.publish_token_usage(usage)
                self._published_token_usage = state

    def api_client(self, settings, locale=None):
        scheduler = self.scheduler

        def on_usage(usage):
            scope = "background" if usage["role"] == "secondary" else "foreground"
            scheduler.record_usage(usage, action_scope=scope)

        return APIClient(settings, on_usage=on_usage, locale=locale or scheduler.locale)

    def read_session(self):
        self._read_game_locale()
        self.refresh_token_usage()
        settings = None
        call_api = False
        if self.api:
            self.api.poll_game(self.hook)
            settings = self.api.settings()
            call_api = self.uses_api(settings)
            self.call_api.set(call_api)
            self.sync_log_mode(call_api)
        if self._bg_work and self._bg_work.done():
            try:
                bg_err = self._bg_work.result()
                if bg_err:
                    self._set_status("后台记忆 API 提示：{error}", error=bg_err)
                elif getattr(self, "debug_workspace", None):
                    self.debug_workspace.refresh_memory_if_clean()
            except Exception as exc:
                self._set_status("后台记忆生成失败：{error}", error=exc)
            self._bg_work = None
        if self._daily_work and self._daily_work.done():
            try:
                daily_err = self._daily_work.result()
                if daily_err:
                    self._set_status("每日总结提示：{error}", error=daily_err)
                elif getattr(self, "debug_workspace", None):
                    self.debug_workspace.refresh_memory_if_clean()
            except Exception as exc:
                self._set_status("每日总结失败：{error}", error=exc)
            self._daily_work = None
        finished = None
        if self._api_turn:
            future = self._api_turn
            if not future.done():
                return
            self._api_turn = None
            try:
                finished = future.result()
            except (OSError, ValueError) as exc:
                finished = {"error": str(exc)}
        if not self.ready and (self.hook.directory / "observer_ready.json").exists():
            self.ready = True
            show_json(self.stats_box, {"current": numeric_stats(self.hook.status()["baseline"]) or {}})
            if getattr(self, "debug_workspace", None):
                self.debug_workspace.refresh_all()
        records, self.offset = self.hook.read_timeline(self.offset)
        records = [*self._deferred, *records]
        self._deferred = ()
        if records:
            selected = self.history.curselection()
            follow = not selected or selected[0] == len(self.records) - 1
            for index, record in enumerate(records):
                if record.get("record_type") == "regenerate":
                    position = next((i for i in range(len(self.records) - 1, -1, -1)
                                     if self.records[i]["event_id"] == record["event_id"]), None)
                    turn = {"error": t("该回复已无法重新生成", self.game_locale)}
                    if position is not None:
                        original, previous = self.records[position], self.turns[position]
                        previous_result = previous if isinstance(previous, dict) else previous.result
                        valid = (original.get("replace_requested") and original.get("player_input", "").strip()
                                 and original["sequence"] == record["sequence"]
                                 and int(original["state_after"].get("day", 0)) > self.scheduler.closed_through
                                 and record["attempt"] > previous_result.get("attempt", 0))
                        if valid:
                            enabled = self.mod_enabled.get() and self.channel.process.poll() is None
                            try:
                                if index == 0 and finished is not None:
                                    turn = finished
                                elif enabled and call_api:
                                    self._api_turn = self.api.pool.submit(self.scheduler.regenerate, original, previous,
                                                                          record, api_client=self.api_client(
                                                                              settings, record.get("language") or original.get("language")))
                                    self._deferred = records[index:]
                                    self._set_status("正在重新生成回复…")
                                    break
                                else:
                                    turn = self.scheduler.regenerate(original, previous, record, enabled=enabled)
                            except (OSError, ValueError) as exc:
                                turn = {"error": str(exc)}
                            if isinstance(turn, dict):
                                turn = {**turn, "attempt": record["attempt"]}
                                if not isinstance(previous, dict):
                                    turn = replace(previous, response=None, result=turn)
                            self.turns[position] = turn
                            if selected == (position,):
                                self.select_event()
                    publish_turn(self.hook, record, turn, record["attempt"])
                    continue
                if "record_type" in record:
                    self.scheduler.control(record)
                    if record["record_type"] == "restore":
                        self.records, self.turns = [], []
                        self.history.delete(0, "end")
                        self.select_event()
                        show_json(self.stats_box, {"current": numeric_stats(record["state"]) or {}})
                        if getattr(self, "debug_workspace", None):
                            self.debug_workspace.refresh_all(sync_presets=False)
                        follow = True
                    continue
                requested = record.get("replace_requested", False)
                enabled = requested and self.mod_enabled.get() and self.channel.process.poll() is None
                try:
                    input_text = record.get("player_input", "")
                    if index == 0 and finished is not None:
                        turn = finished
                    elif (call_api and self.channel.process.poll() is None
                          and ((enabled and input_text.strip()) or self.scheduler.summary_due(record))):
                        self._api_turn = self.api.pool.submit(self.scheduler.capture, record, enabled=enabled,
                                                              raw_input=input_text, api_client=self.api_client(settings, record.get("language")))
                        self._deferred = records[index:]
                        self._set_status("正在等待 API 回复…")
                        break
                    else:
                        turn = self.scheduler.capture(record, enabled=enabled, raw_input=input_text)
                except (OSError, ValueError) as exc:
                    turn = {"error": str(exc)}
                if requested:
                    try:
                        publish_turn(self.hook, record, turn)
                    except OSError as exc:
                        turn = {"error": t("游戏日志回传失败：{error}", self.game_locale, error=exc)}
                self.turns.append(turn)
                self.records.append(record)
                self.history.insert("end", self._history_row(record))
            if follow and self.records:
                self.history.selection_clear(0, "end")
                self.history.selection_set("end")
                self.history.see("end")
                self.select_event()
        if self._api_turn is None and self._daily_work is None and getattr(self, "debug_workspace", None):
            self.scheduler.sync_active_presets(self.hook)
            self._refresh_workspace_locale()
        if self.api and self._api_turn is None and self.api.poll_game(self.hook, self.scheduler):
            if getattr(self, "debug_workspace", None):
                self.debug_workspace.refresh_clean()
        code = self.channel.process.poll()
        if (code is None and call_api and self._api_turn is None
                and self._daily_work is None and self.scheduler.summary_due()):
            self._daily_work = self.api.pool.submit(self.scheduler.summarize_days, self.api_client(settings))
        if (code is None and call_api and self._api_turn is None and self._bg_work is None
                and hasattr(self.scheduler, "drain_background_queue")):
            batch = self.scheduler.drain_background_queue()
            if batch:
                self._bg_work = self.api.pool.submit(
                    self.scheduler.enrich_background_batch, batch, self.api_client(settings)
                )
        if code is not None:
            self.launch_button.configure(text=t("启动测试游戏", self.locale))
            if self.ready:
                self._set_status("游戏已停止（{code}） · {count} 条记录", code=code, count=len(self.records))
            else:
                self._set_status("Hook 未连接。查看 {path}", path=self.channel.directory / "stdout.log")
        elif self.ready and self._api_turn is None:
            mode = ("API 回复" if call_api else "固定测试回复（仅调试器）") if self.mod_enabled.get() else "Mod 已关闭"
            self._set_status("Hook 已连接 · {count} 次推进 · {mode}", count=len(self.records), mode=mode)

    def select_event(self, _event=None):
        selected = self.history.curselection()
        parts, payload, response, result = None, "", None, None
        title = "Prompt JSON（等待游戏推进）"
        if selected:
            index = selected[0]
            turn = self.turns[index]
            if isinstance(turn, dict):
                parts, result = split_event(self.records[index]), turn
                title = "Prompt JSON（处理失败）"
            else:
                parts, payload = turn.parts, turn.payload
                if self.mod_enabled.get() and turn.response is not None:
                    response, result = turn.response, turn.result
                    title = "Prompt JSON（已收到 API 回复）" if turn.result.get("api") else "Prompt JSON（已生成固定回复）"
                else:
                    result = {**turn.result, "mod_enabled": False, "rendered_log": parts["event"]["log_segments"]}
                    result.pop("log_output", None)
                    result.pop("system_dispatch", None)
                    title = "Prompt JSON（回复失败）" if turn.result.get("error") else "Prompt JSON（预览 · 本事件无回复）"
        self.prompt_title.set(t(title, self.locale))
        show_json(self.event_box, parts["event"] if parts else None)
        if parts or not self.ready:
            show_json(self.stats_box, parts["stats"] if parts else None)
        show_text(self.prompt_box, payload)
        show_json(self.response_box, response)
        show_json(self.decoded_box, result)

    def close(self):
        if self.channel:
            self.channel.stop()
        try:
            if self.hook:
                self.read_session()
        finally:
            if self.api:
                self.api.pool.shutdown(wait=False, cancel_futures=True)
            self.root.destroy()

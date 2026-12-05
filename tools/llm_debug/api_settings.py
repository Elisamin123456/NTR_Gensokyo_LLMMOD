"""Share settings and asynchronous API tests between Tk and the game settings menu."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import re
import tkinter as tk
from tkinter import ttk

from .api_client import API_PATH, APIClient, APISettings
from .i18n import LocalizedLabels, normalize_locale, t


CUSTOM_OPERATIONS = ("custom_status", "custom_save", "custom_reset", "custom_generate_rival")
REMOTE_OPERATIONS = ("connect", "test", "secondary_connect", "secondary_test")
FOLLOW_PRIMARY = "跟随主模型"


class SettingsBridge:
    def __init__(self, path=API_PATH):
        self.path = path
        self.pool = ThreadPoolExecutor(max_workers=3)
        self.game_request = None

    def settings(self):
        return APISettings.load(self.path)

    def update(self, **fields):
        settings = replace(self.settings(), **fields)
        settings.save(self.path)
        return settings

    def form_settings(self, form, *, secondary=False):
        current = self.settings()
        if secondary:
            address = form.get("secondary_address", form.get("address", "")).strip()
            key = form.get("secondary_api_key", form.get("api_key", "")).strip()
            model = form.get("secondary_model", form.get("model", "")).strip()
            same_address = address == current.secondary_address.strip()
            return replace(current, secondary_address=address,
                           secondary_api_key=(key or (current.secondary_api_key if same_address else "")) if address else "",
                           secondary_model=model, secondary_models=current.secondary_models if same_address else ())
        address, key = form["address"].strip(), form["api_key"].strip()
        return replace(current, address=address, api_key=key or (current.api_key if address == current.address else ""),
                       model=form["model"], models=() if address != current.address else current.models)

    def select_model(self, model, *, secondary=False):
        settings = self.settings()
        if secondary:
            if model == "" or model in settings.for_secondary().models:
                return self.update(secondary_model=model)
        elif model in settings.models:
            return self.update(model=model)
        return settings

    def remote(self, operation, form, locale="zh_CN"):
        secondary = operation.startswith("secondary_")
        settings = self.form_settings(form, secondary=secondary)
        client = APIClient(settings, locale=locale)
        if secondary:
            client = client.secondary_client()
        if operation in ("connect", "secondary_connect"):
            return self.pool.submit(client.connect)
        message = form["message"].strip()
        if not message:
            raise ValueError(t("请输入测试消息", locale))
        return self.pool.submit(client.chat, [{"role": "user", "content": message}])

    def finish(self, operation, future, locale="zh_CN"):
        result = future.result()
        if operation == "connect":
            current = self.settings()
            models = current.secondary_models
            sec_model = current.secondary_model
            if not current.secondary_address.strip():
                if result.address != current.address:
                    models = ()
                if sec_model and sec_model not in result.models:
                    sec_model = ""
            result = self.update(address=result.address, api_key=result.api_key, model=result.model,
                                 models=result.models, call_api=True, secondary_model=sec_model,
                                 secondary_models=models)
            return t("已连接，获取到 {count} 个模型。", locale, count=len(result.models)), result
        if operation == "secondary_connect":
            model = result.secondary_model if result.secondary_model in result.models else ""
            settings = self.update(secondary_address=result.secondary_address,
                                   secondary_api_key=result.secondary_api_key,
                                   secondary_model=model, secondary_models=result.models)
            return t("次要接口已连接，获取到 {count} 个模型。", locale, count=len(result.models)), settings
        return result, None

    def generate_rival(self, context, *, on_usage=None, locale="zh_CN"):
        client = APIClient(self.settings(), on_usage=on_usage, locale=locale).secondary_client()
        client._validate_chat_settings()
        if normalize_locale(locale) == "en":
            return self.pool.submit(client.generate_rival_persona, context, locale="en")
        return self.pool.submit(client.generate_rival_persona, context)

    def poll_game(self, hook, scheduler=None):
        if self.game_request:
            directory, token, operation, locale, future = self.game_request
            if not future.done():
                return False
            self.game_request = None
            try:
                if operation == "custom_generate_rival":
                    generated = future.result()
                    if directory == hook.directory:
                        hook._write_json(f"api_settings_{token}.json", {
                            "message": t("AI 已生成人设。请检查内容后保存。", locale),
                            "generated": generated,
                        })
                else:
                    message, settings = self.finish(operation, future, locale)
                    if directory == hook.directory:
                        self._respond(hook, token, message, settings)
            except (OSError, ValueError) as exc:
                if directory == hook.directory:
                    self._respond(hook, token, t(str(exc), locale), None)
        path = hook.directory / "api_settings_request.json"
        if not path.is_file():
            return False
        request = json.loads(path.read_text(encoding="utf-8"))
        token, operation = request.get("id", ""), request.get("operation", "")
        requested_language = request.get("language")
        locale = normalize_locale(requested_language or getattr(scheduler, "locale", None))
        if operation in CUSTOM_OPERATIONS and scheduler is None:
            return False
        path.unlink()
        if not isinstance(token, str) or not re.fullmatch(r"\d{1,24}", token):
            return False
        try:
            if operation in CUSTOM_OPERATIONS:
                scheduler.sync_active_presets(hook)
                if requested_language and scheduler.locale != locale:
                    try:
                        latest_language = hook.state().get("language")
                    except (OSError, ValueError):
                        latest_language = None
                    if latest_language and normalize_locale(latest_language) != locale:
                        self._respond(hook, token, "", None)
                        return False
                    scheduler.set_locale(locale)
                locale = scheduler.locale
                if operation == "custom_generate_rival":
                    if request["actor"] != "rival":
                        raise ValueError(t("仅对手页可生成对手人设", locale))
                    context = request.get("rival_context") or {"性格": "温柔", "强度": "强", "真命": "未定", "目标": "未定"}
                    future = self.generate_rival(context, on_usage=scheduler.record_usage, locale=locale)
                    self.game_request = (hook.directory, token, operation, locale, future)
                    return False
                if operation == "custom_save":
                    message, custom = t("已保存", locale), scheduler.save_custom(request)
                elif operation == "custom_reset":
                    message, custom = t("已恢复默认", locale), scheduler.reset_custom(request)
                else:
                    message, custom = "", scheduler.custom_values(request["actor"])
                hook._write_json(f"api_settings_{token}.json", {"message": message, "custom": custom})
                return operation != "custom_status"
            if operation in REMOTE_OPERATIONS:
                self.game_request = (hook.directory, token, operation, locale, self.remote(operation, request, locale))
                return False
            if operation == "secondary_select":
                settings = self.select_model(request.get("secondary_model", request.get("model")), secondary=True)
            elif operation == "select":
                settings = self.select_model(request.get("model"))
            else:
                settings = self.settings()
            self._respond(hook, token, "", settings)
        except (OSError, ValueError, KeyError) as exc:
            self._respond(hook, token, t(str(exc), locale), None)
        return False

    @staticmethod
    def _respond(hook, token, message, settings):
        data = {"message": message}
        if settings is not None:
            data["settings"] = {
                "address": settings.address, "model": settings.model, "models": settings.models,
                "has_key": bool(settings.api_key), "secondary_address": settings.secondary_address,
                "secondary_has_key": bool(settings.secondary_api_key), "secondary_model": settings.secondary_model,
                "secondary_models": settings.secondary_models,
            }
        hook._write_json(f"api_settings_{token}.json", data)


def show_settings(root, bridge, locale="zh_CN"):
    dialog = tk.Toplevel(root)
    captions = LocalizedLabels(locale)
    captions.title(dialog, "LLM API 设置")
    refresh_sections = []
    settings = bridge.settings()

    def build_section(title, *, secondary=False):
        frame = captions.widget(ttk.LabelFrame(dialog, text=title, padding=4))
        frame.pack(fill="x", expand=True, padx=8, pady=6)
        frame.columnconfigure(1, weight=1)
        address, key, model, message, feedback = (tk.StringVar(master=dialog) for _ in range(5))
        model_list = ttk.Combobox(frame, textvariable=model, state="readonly")
        fields = (("接口地址", ttk.Entry(frame, textvariable=address, width=54)),
                  ("API Key", ttk.Entry(frame, textvariable=key, show="*")),
                  ("模型", model_list),
                  ("测试对话", ttk.Entry(frame, textvariable=message)))
        for index, (label, widget) in enumerate(fields):
            captions.widget(ttk.Label(frame, text=label)).grid(row=index, column=0, sticky="w", padx=8, pady=4)
            widget.grid(row=index, column=1, columnspan=2, sticky="ew", padx=8, pady=4)

        def populate(saved):
            address.set(saved.secondary_address if secondary else saved.address)
            key.set("")
            if secondary:
                options = saved.for_secondary().models
                model_list.configure(values=(captions.translate(FOLLOW_PRIMARY), *options))
                model.set(saved.secondary_model or captions.translate(FOLLOW_PRIMARY))
            else:
                model_list.configure(values=saved.models)
                model.set(saved.model)

        def selected_model():
            return "" if secondary and model_list.current() == 0 else model.get()

        def select(_event):
            try:
                bridge.select_model(selected_model(), secondary=secondary)
            except (OSError, ValueError) as exc:
                feedback.set(captions.translate(str(exc)))

        def submit(operation):
            try:
                form = {"address": address.get(), "api_key": key.get(), "model": selected_model(),
                        "message": message.get()}
                future = bridge.remote(operation, form, captions.locale)
            except (OSError, ValueError) as exc:
                feedback.set(captions.translate(str(exc)))
                return
            feedback.set(captions.translate("正在处理…"))
            for button in buttons:
                button.state(["disabled"])

            def receive():
                if not future.done():
                    dialog.after(75, receive)
                    return
                for button in buttons:
                    button.state(["!disabled"])
                try:
                    text, saved = bridge.finish(operation, future, captions.locale)
                    if saved is not None:
                        populate(saved)
                    feedback.set(text)
                except (OSError, ValueError) as exc:
                    feedback.set(captions.translate(str(exc)))

            receive()

        prefix = "secondary_" if secondary else ""
        buttons = [captions.widget(ttk.Button(frame, text=label, command=lambda op=op: submit(prefix + op)))
                   for label, op in (("连接并获取模型", "connect"), ("发送测试", "test"))]
        for index, button in enumerate(buttons, 1):
            button.grid(row=4, column=index, sticky="e", padx=8, pady=4)
        ttk.Label(frame, textvariable=feedback, wraplength=480).grid(row=5, column=0, columnspan=3,
                                                                  sticky="ew", padx=8, pady=8)
        populate(settings)
        model_list.bind("<<ComboboxSelected>>", select)
        saved_key = settings.secondary_api_key if secondary else settings.api_key
        if saved_key:
            feedback.set(captions.translate("API Key 已保存，留空沿用。"))

        def refresh(previous):
            if secondary:
                follow = model_list.current() == 0
                model_list.configure(values=(captions.translate(FOLLOW_PRIMARY), *model_list.cget("values")[1:]))
                if follow:
                    model_list.current(0)
            for key in ("API Key 已保存，留空沿用。", "正在处理…"):
                if feedback.get() == t(key, previous):
                    feedback.set(captions.translate(key))
                    break

        refresh_sections.append(refresh)

    build_section("主模型（前台对话）")
    build_section("次要模型（后台行动 / 日结 / 总结，留空复用主接口或主模型）", secondary=True)
    def set_locale(value):
        previous = captions.locale
        captions.set_locale(value)
        for refresh in refresh_sections:
            refresh(previous)

    dialog.set_locale = set_locale
    dialog.transient(root)
    return dialog

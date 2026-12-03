"""Share settings and asynchronous API tests between Tk and the game settings menu."""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
import re
import tkinter as tk
from tkinter import ttk

from .api_client import API_PATH, APIClient, APISettings


CUSTOM_OPERATIONS = ("custom_status", "custom_save", "custom_reset", "custom_generate_rival")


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

    def form_settings(self, form):
        current = self.settings()
        address, key = form["address"].strip(), form["api_key"].strip()
        return replace(current, address=address, api_key=key or (current.api_key if address == current.address else ""),
                       model=form["model"], models=() if address != current.address else current.models)

    def remote(self, operation, form):
        settings = self.form_settings(form)
        client = APIClient(settings)
        if operation == "connect":
            return self.pool.submit(client.connect)
        message = form["message"].strip()
        if not message:
            raise ValueError("请输入测试消息")
        return self.pool.submit(client.chat, [{"role": "user", "content": message}])

    def finish(self, operation, future):
        result = future.result()
        if operation == "connect":
            result = replace(result, call_api=True)
            result.save(self.path)
            return f"已连接，获取到 {len(result.models)} 个模型。", result
        return result, None

    def generate_rival(self, context):
        settings = self.settings()
        if not settings.address.strip() or not settings.model.strip():
            raise ValueError("请先在「API 设置」中连接并选择模型。")
        return self.pool.submit(APIClient(settings).generate_rival_persona, context)

    def poll_game(self, hook, scheduler=None):
        if self.game_request:
            directory, token, operation, future = self.game_request
            if not future.done():
                return False
            self.game_request = None
            try:
                if operation == "custom_generate_rival":
                    generated = future.result()
                    if directory == hook.directory:
                        hook._write_json(f"api_settings_{token}.json", {
                            "message": "AI 已生成人设。请检查内容后保存。",
                            "generated": generated,
                        })
                else:
                    message, settings = self.finish(operation, future)
                    if directory == hook.directory:
                        self._respond(hook, token, message, settings)
            except (OSError, ValueError) as exc:
                if directory == hook.directory:
                    self._respond(hook, token, str(exc), None)
        path = hook.directory / "api_settings_request.json"
        if not path.is_file():
            return False
        request = json.loads(path.read_text(encoding="utf-8"))
        token, operation = request.get("id", ""), request.get("operation", "")
        if operation in CUSTOM_OPERATIONS and scheduler is None:
            return False
        path.unlink()
        if not isinstance(token, str) or not re.fullmatch(r"\d{1,24}", token):
            return False
        try:
            if operation in CUSTOM_OPERATIONS:
                if operation == "custom_generate_rival":
                    if request["actor"] != "rival":
                        raise ValueError("仅对手页可生成对手人设")
                    context = request.get("rival_context") or {"性格": "温柔", "强度": "强", "真命": "未定", "目标": "未定"}
                    self.game_request = (hook.directory, token, operation, self.generate_rival(context))
                    return False
                scheduler.sync_active_presets(hook)
                if operation == "custom_save":
                    message, custom = "已保存", scheduler.save_custom(request)
                elif operation == "custom_reset":
                    message, custom = "已恢复默认", scheduler.reset_custom(request)
                else:
                    message, custom = "", scheduler.custom_values(request["actor"])
                hook._write_json(f"api_settings_{token}.json", {"message": message, "custom": custom})
                return operation != "custom_status"
            if operation in ("connect", "test"):
                self.game_request = (hook.directory, token, operation, self.remote(operation, request))
                return False
            settings = self.settings()
            if operation == "select" and request.get("model") in settings.models:
                settings = self.update(model=request["model"])
            self._respond(hook, token, "", settings)
        except (OSError, ValueError, KeyError) as exc:
            self._respond(hook, token, str(exc), None)
        return False

    @staticmethod
    def _respond(hook, token, message, settings):
        data = {"message": message}
        if settings is not None:
            data["settings"] = {"address": settings.address, "model": settings.model, "models": settings.models,
                                "has_key": bool(settings.api_key)}
        hook._write_json(f"api_settings_{token}.json", data)


def show_settings(root, bridge):
    dialog = tk.Toplevel(root)
    dialog.title("LLM API 设置")
    dialog.columnconfigure(1, weight=1)
    address, key, model, message, feedback = (tk.StringVar(master=dialog) for _ in range(5))
    model_list = ttk.Combobox(dialog, textvariable=model, state="readonly")
    fields = (("接口地址", ttk.Entry(dialog, textvariable=address, width=54)),
              ("API Key", ttk.Entry(dialog, textvariable=key, show="*")),
              ("模型", model_list),
              ("测试对话", ttk.Entry(dialog, textvariable=message)))
    for index, (label, widget) in enumerate(fields):
        ttk.Label(dialog, text=label).grid(row=index, column=0, sticky="w", padx=8, pady=4)
        widget.grid(row=index, column=1, columnspan=2, sticky="ew", padx=8, pady=4)

    def populate(settings):
        address.set(settings.address)
        key.set("")
        model_list.configure(values=settings.models)
        model.set(settings.model)

    settings = bridge.settings()
    populate(settings)
    if settings.api_key:
        feedback.set("API Key 已保存，留空沿用。")

    def select(_event):
        bridge.update(model=model.get())

    model_list.bind("<<ComboboxSelected>>", select)

    def submit(operation):
        try:
            form = {name: value.get() for name, value in
                    (("address", address), ("api_key", key), ("model", model), ("message", message))}
            future = bridge.remote(operation, form)
        except (OSError, ValueError) as exc:
            feedback.set(str(exc))
            return
        feedback.set("正在处理…")
        for button in buttons:
            button.state(["disabled"])

        def receive():
            if not future.done():
                dialog.after(75, receive)
                return
            for button in buttons:
                button.state(["!disabled"])
            try:
                text, settings = bridge.finish(operation, future)
                if settings is not None:
                    populate(settings)
                feedback.set(text)
            except (OSError, ValueError) as exc:
                feedback.set(str(exc))

        receive()

    buttons = [ttk.Button(dialog, text=label, command=lambda op=op: submit(op))
               for label, op in (("连接并获取模型", "connect"), ("发送测试", "test"))]
    for index, button in enumerate(buttons):
        button.grid(row=4, column=index + 1, sticky="e", padx=8, pady=4)
    ttk.Label(dialog, textvariable=feedback, wraplength=480).grid(row=5, column=0, columnspan=3,
                                                                sticky="ew", padx=8, pady=8)
    dialog.transient(root)

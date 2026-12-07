"""Minimal calls to the Telegram Bot API (long polling, no public server)."""

from __future__ import annotations

import os

import requests


class Telegram:
    def __init__(self, token: str | None = None):
        self.token = token or os.environ["TELEGRAM_BOT_TOKEN"]
        self.base = f"https://api.telegram.org/bot{self.token}"

    def _post(self, method: str, timeout: int = 30, **data):
        r = requests.post(f"{self.base}/{method}", json=data, timeout=timeout)
        body = r.json()
        if not body.get("ok"):
            raise RuntimeError(f"Telegram {method}: {body.get('description')}")
        return body["result"]

    def me(self) -> dict:
        return self._post("getMe")

    def updates(self, offset: int | None, wait: int = 25) -> list[dict]:
        r = requests.post(f"{self.base}/getUpdates", timeout=wait + 10, json={
            "offset": offset, "timeout": wait, "allowed_updates": ["message", "callback_query"]})
        body = r.json()
        if not body.get("ok"):
            raise RuntimeError(f"Telegram getUpdates: {body.get('description')}")
        return body["result"]

    def send(self, chat_id, text: str, buttons: list[list[tuple[str, str]]] | None = None) -> dict:
        data = {"chat_id": chat_id, "text": text, "disable_web_page_preview": True}
        if buttons:
            data["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": c} for t, c in row]
                                                        for row in buttons]}
        return self._post("sendMessage", **data)

    def answer_button(self, callback_id: str, text: str = "") -> None:
        self._post("answerCallbackQuery", callback_query_id=callback_id, text=text)

    def remove_buttons(self, chat_id, message_id: int) -> None:
        try:
            self._post("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id,
                       reply_markup={"inline_keyboard": []})
        except RuntimeError:
            pass

    def download(self, file_id: str) -> tuple[bytes, str]:
        """Returns (content, path on Telegram)."""
        path = self._post("getFile", file_id=file_id)["file_path"]
        r = requests.get(f"https://api.telegram.org/file/bot{self.token}/{path}", timeout=120)
        r.raise_for_status()
        return r.content, path

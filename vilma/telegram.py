"""Chamadas mínimas à Bot API do Telegram (long polling, sem servidor público)."""

from __future__ import annotations

import os

import requests


class Telegram:
    def __init__(self, token: str | None = None):
        self.token = token or os.environ["TELEGRAM_BOT_TOKEN"]
        self.base = f"https://api.telegram.org/bot{self.token}"

    def _post(self, metodo: str, timeout: int = 30, **dados):
        r = requests.post(f"{self.base}/{metodo}", json=dados, timeout=timeout)
        corpo = r.json()
        if not corpo.get("ok"):
            raise RuntimeError(f"Telegram {metodo}: {corpo.get('description')}")
        return corpo["result"]

    def me(self) -> dict:
        return self._post("getMe")

    def atualizacoes(self, offset: int | None, espera: int = 25) -> list[dict]:
        r = requests.post(f"{self.base}/getUpdates", timeout=espera + 10, json={
            "offset": offset, "timeout": espera, "allowed_updates": ["message", "callback_query"]})
        corpo = r.json()
        if not corpo.get("ok"):
            raise RuntimeError(f"Telegram getUpdates: {corpo.get('description')}")
        return corpo["result"]

    def enviar(self, chat_id, texto: str, botoes: list[list[tuple[str, str]]] | None = None) -> dict:
        dados = {"chat_id": chat_id, "text": texto, "disable_web_page_preview": True}
        if botoes:
            dados["reply_markup"] = {"inline_keyboard": [[{"text": t, "callback_data": c} for t, c in linha]
                                                         for linha in botoes]}
        return self._post("sendMessage", **dados)

    def responder_botao(self, callback_id: str, texto: str = "") -> None:
        self._post("answerCallbackQuery", callback_query_id=callback_id, text=texto)

    def remover_botoes(self, chat_id, message_id: int) -> None:
        try:
            self._post("editMessageReplyMarkup", chat_id=chat_id, message_id=message_id,
                       reply_markup={"inline_keyboard": []})
        except RuntimeError:
            pass

    def baixar(self, file_id: str) -> tuple[bytes, str]:
        """Devolve (conteúdo, caminho no Telegram)."""
        caminho = self._post("getFile", file_id=file_id)["file_path"]
        r = requests.get(f"https://api.telegram.org/file/bot{self.token}/{caminho}", timeout=120)
        r.raise_for_status()
        return r.content, caminho

"""Telegram Bot API bilan aloqa: https://core.telegram.org/bots/api"""
import requests
from django.conf import settings


class TelegramError(Exception):
    """code=0 — Telegram'ga ulanib bo'lmadi. Matnda token bo'lmaydi: u so'rov manzilida turadi, requests xatosi esa manzilni yozib yuboradi."""

    def __init__(self, code, text="", retry_after=0):
        super().__init__(f"{code}: {text}" if code else text)
        self.code, self.text, self.retry_after = code, text, retry_after


def call(method, params=None, wait=15):
    try:
        response = requests.post(f"{settings.TELEGRAM_API_URL}/bot{settings.TELEGRAM_BOT_TOKEN}/{method}", json=params or {}, timeout=wait)
        data = response.json()
    except (requests.RequestException, ValueError) as e:
        raise TelegramError(0, f"Telegram javob bermadi ({type(e).__name__})") from None
    if not isinstance(data, dict) or not data.get("ok"):
        data = data if isinstance(data, dict) else {}
        raise TelegramError(data.get("error_code") or response.status_code, str(data.get("description", ""))[:200],
                            (data.get("parameters") or {}).get("retry_after", 0))
    return data["result"]


def send(chat_id, text, url="", button=""):
    params = {"chat_id": chat_id, "text": text[:4096], "link_preview_options": {"is_disabled": True}}
    if url:
        params["reply_markup"] = {"inline_keyboard": [[{"text": button or url, "url": url}]]}
    return call("sendMessage", params)

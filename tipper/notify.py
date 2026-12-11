"""Send messages via Telegram (main) and optionally WhatsApp through CallMeBot."""
from __future__ import annotations

import html
import re

import requests


def send_telegram(token: str, chat_ids: list[str], text_html: str) -> list[str]:
    errors = []
    for chat in chat_ids:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=30, json={
            "chat_id": chat, "text": text_html, "parse_mode": "HTML",
            "disable_web_page_preview": True})
        if not r.ok:
            errors.append(f"telegram {chat}: {r.status_code} {r.text[:200]}")
    return errors


def send_callmebot(recipients: list[tuple[str, str]], text_html: str) -> list[str]:
    """recipients: (phone like +4917..., callmebot apikey). Plain text only."""
    plain = html.unescape(re.sub(r"<[^>]+>", "", text_html))
    errors = []
    for phone, key in recipients:
        r = requests.get("https://api.callmebot.com/whatsapp.php", timeout=60,
                         params={"phone": phone, "text": plain, "apikey": key})
        if not r.ok:
            errors.append(f"callmebot {phone[:5]}…: {r.status_code}")
    return errors

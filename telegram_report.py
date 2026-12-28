"""Send a fresh Tripster observation to the explicitly configured Telegram chat."""
import json
import os
import re
import sys
from datetime import date, datetime, timedelta
from html import escape
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from monitor import GUIDES, ROOT, TZ, total, write_text
from delivery_policy import delivery_allowed

REPORT_URL = "https://github.com/AntonioSkin/tripster-visitors-monitor/blob/main/reports/latest.md"


def format_report(snapshot, previous):
    old = {r["id"]: r for r in previous["results"]} if previous else {}
    checked = datetime.fromisoformat(snapshot["checked_at"]).astimezone(TZ)
    parts = [
        "Tripster — посетители\n" + checked.strftime("%d.%m.%Y, %H:%M (Алматы)"),
        "<b>ККЧ</b>",
    ]
    groups = {None: [], **{guide: [] for guide in GUIDES}}
    for result in snapshot["results"]:
        before = old.get(result["id"], {})
        delta = "—"
        if result["status"] == before.get("status") == "ok":
            delta = f"{result['visitors'] - before['visitors']:+d}"
        value = str(result["visitors"]) if result["status"] == "ok" else "Ошибка сбора"
        name = escape(" ".join(result["name"].split())[:180], quote=False)
        groups[result.get("guide")].append(
            f"{name} [{result['id']}]\nПосетили: {value} · изменение: {delta}"
        )
    parts.extend(groups[None])
    for index, guide in enumerate(GUIDES):
        heading = f"<b>{guide}</b>"
        if index == 0:
            heading = "<b>Остальные экскурсии</b>\n" + heading
        entries = groups[guide] or ["Других экскурсий в профиле нет."]
        parts.append(heading + "\n\n" + entries[0])
        parts.extend(entries[1:])
    parts.append("Изменение — к замеру за вчера. «—» — нет сравнимого замера.\n" + REPORT_URL)

    messages = []
    message = ""
    for part in parts:
        candidate = f"{message}\n\n{part}" if message else part
        # Count UTF-16 units and include the markup for a conservative limit.
        if len(candidate.encode("utf-16-le")) // 2 > 4096:
            messages.append(message)
            message = part
        else:
            message = candidate
    messages.append(message)
    return messages


def send_message(token, chat_id, text):
    if not re.fullmatch(r"[0-9]+:[A-Za-z0-9_-]+", token):
        raise ValueError("Проверьте формат TELEGRAM_BOT_TOKEN")
    if not re.fullmatch(r"-?[0-9]+", chat_id):
        raise ValueError("TELEGRAM_CHAT_ID должен быть числовым ID чата")
    data = json.dumps({"chat_id": chat_id, "text": text, "parse_mode": "HTML",
                       "link_preview_options": {"is_disabled": True}}).encode("utf-8")
    request = Request(f"https://api.telegram.org/bot{token}/sendMessage",
                      data=data, headers={"Content-Type": "application/json"}, method="POST")
    try:
        with urlopen(request, timeout=30) as response:
            result = json.load(response)
    except HTTPError as exc:
        # Never print exception strings: their URLs contain the bot token.
        raise RuntimeError(f"Telegram HTTP {exc.code}; проверьте секреты и /start у бота") from None
    except Exception:
        # No automatic retries: a timeout might occur after Telegram accepted the message.
        raise RuntimeError("Не удалось подтвердить отправку в Telegram; проверьте чат перед повтором") from None
    if not isinstance(result, dict) or result.get("ok") is not True:
        raise RuntimeError("Telegram не подтвердил отправку")
    print("Отчёт отправлен в Telegram")


def main():
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token and not chat_id:
        print("Telegram не подключён: добавьте TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID в GitHub Secrets")
        return 0
    if not token or not chat_id:
        print("Ошибка настройки: нужны оба секрета TELEGRAM_BOT_TOKEN и TELEGRAM_CHAT_ID")
        return 1
    try:
        if len(sys.argv) != 2:
            raise ValueError("Нужен путь к снимку текущего запуска")
        snapshot = json.loads(Path(sys.argv[1]).read_text(encoding="utf-8"))
        yesterday = (date.fromisoformat(snapshot["date"]) - timedelta(days=1)).isoformat()
        previous_path = ROOT / f"data/daily/{yesterday}.json"
        previous = json.loads(previous_path.read_text(encoding="utf-8")) if previous_path.exists() else None
        # Recheck date and receipt immediately before sending.
        now = datetime.now(TZ)
        allowed, reason = delivery_allowed(os.environ.get("GITHUB_EVENT_NAME", ""), now, ROOT)
        if not allowed:
            print(reason)
            return 0
        if snapshot["date"] != now.date().isoformat():
            raise ValueError("Нельзя отправить устаревший снимок")
        if total(snapshot["results"]) is None:
            raise RuntimeError("Неполный сбор: данные сохранены, отправку повторит следующий запуск")
        for message in format_report(snapshot, previous):
            send_message(token, chat_id, message)
        write_text(ROOT / f"data/telegram/{snapshot['date']}.json",
                   json.dumps({"sent_at": datetime.now(TZ).isoformat(timespec="seconds"),
                               "snapshot": sys.argv[1]}, ensure_ascii=False) + "\n")
    except (RuntimeError, ValueError) as exc:
        print(str(exc))
        return 1
    except Exception:
        print("Не удалось подготовить Telegram-отчёт")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

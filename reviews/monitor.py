"""Send newly published reviews from the two public Tripster guide feeds."""
import hashlib
import json
import os
import re
from datetime import datetime
from html import escape

from monitor import GUIDES, ROOT, TZ, write_text
from telegram_report import send_message

STATE = ROOT / "data/reviews/state.json"
LIST = ".guide-reviews__list"
CARDS = f"{LIST} .review-card"
MORE = ".guide-reviews__pagination button"
READ_CARDS = """cards => cards.map(card => {
    const tour = card.querySelector('a[href*="/experience/"]');
    return {
        path: tour?.pathname,
        title: tour?.textContent.trim(),
        author: card.querySelector('.review-card-author__name')?.textContent.trim(),
        rating: card.querySelector('.review-card-meta [aria-label^="Рейтинг:"]')
            ?.getAttribute('aria-label'),
        text: card.querySelector('.review-card__text')?.textContent.trim() ?? "",
    };
})"""


def parse_review(card):
    path = card.get("path", "")
    rating = re.fullmatch(r"Рейтинг: ([1-5]) из 5", card.get("rating", ""))
    if not re.fullmatch(r"/experience/[1-9][0-9]*/", path) or not rating:
        raise ValueError("В карточке отзыва нет экскурсии или оценки")
    title = " ".join(card.get("title", "").split())
    author = " ".join(card.get("author", "").split())
    if not title or not author:
        raise ValueError("В карточке отзыва нет названия или автора")
    stars = int(rating[1])
    body = card["text"]
    # The guide feed has no stable review ID and uses relative date labels.
    identity = json.dumps([path, author, stars, " ".join(body.split())], ensure_ascii=False)
    key = hashlib.sha256(identity.encode("utf-8")).hexdigest()
    return {"key": key, "url": "https://experience.tripster.ru" + path,
            "title": title, "stars": stars, "text": body}


def collect(page, guide_id, anchor):
    url = f"https://experience.tripster.ru/guide/{guide_id}/"
    response = page.goto(url, wait_until="domcontentloaded", timeout=30000)
    if response is None or not response.ok or page.url.rstrip("/") != url.rstrip("/"):
        raise RuntimeError(f"Профиль Tripster {guide_id} недоступен")
    cards = page.locator(CARDS)
    cards.first.wait_for(state="attached", timeout=12000)
    anchors = set(anchor or [])
    reviews = {}
    head = []
    checked = 0
    while True:
        current = cards.evaluate_all(READ_CARDS)
        if not head:
            head = [parse_review(card)["key"] for card in current]
        for card in current[checked:]:
            review = parse_review(card)
            reviews[review["key"]] = review
        if anchor is None:
            return head, list(reviews.values())
        if reviews.keys() & anchors:
            ordered = list(reviews.values())
            last_known = max(i for i, review in enumerate(ordered) if review["key"] in anchors)
            return head, ordered[:last_known + 1]
        if not page.locator(MORE).is_visible():
            raise RuntimeError(f"Лента {guide_id} закончилась до предыдущих отзывов")
        checked = len(current)
        page.locator(MORE).click(timeout=10000)
        page.wait_for_function(
            "([selector, count]) => document.querySelectorAll(selector).length > count",
            arg=[CARDS, checked], timeout=15000,
        )


def messages(guide, review):
    title = escape(review["title"][:400], quote=False)
    stars = review["stars"]
    header = (f"<b>{title}</b>\nГид: {guide}\n"
              f"{'⭐' * stars} {stars}/5\n\n")
    body = review["text"] or "Отзыв без текста."
    # Two UTF-16 units per character at most, plus the heading and link.
    for offset in range(0, len(body), 1500):
        part = escape(body[offset:offset + 1500], quote=False)
        yield header + part + f'\n\n<a href="{review["url"]}">Экскурсия на Tripster</a>'


def save(state):
    write_text(STATE, json.dumps(state, ensure_ascii=False, indent=2) + "\n")


def process_guide(page, state, guide, guide_id, token, chat_id):
    key = str(guide_id)
    previous = state.get(key)
    head, fetched = collect(page, guide_id, previous["head"] if previous else None)
    if previous is None:
        state[key] = {"head": head, "seen": head,
                      "checked_at": datetime.now(TZ).isoformat(timespec="seconds")}
        save(state)
        print(f"{guide}: зафиксировано исходных отзывов — {len(head)}", flush=True)
        return
    seen = set(previous["seen"])
    new = [review for review in reversed(fetched) if review["key"] not in seen]
    for review in new:
        for message in messages(guide, review):
            send_message(token, chat_id, message)
        previous["seen"].append(review["key"])
        save(state)
    previous["head"] = head
    previous["checked_at"] = datetime.now(TZ).isoformat(timespec="seconds")
    save(state)
    print(f"{guide}: новых отзывов — {len(new)}", flush=True)


def main():
    from playwright.sync_api import sync_playwright

    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "").strip()
    if not token or not chat_id:
        raise RuntimeError("Для задачи 9 нужны настройки Telegram задачи 1")
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    failed = False
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        try:
            page = browser.new_page(locale="ru-RU", timezone_id="Asia/Almaty")
            for guide, guide_id in GUIDES.items():
                try:
                    process_guide(page, state, guide, guide_id, token, chat_id)
                except Exception as exc:
                    detail = str(exc) if type(exc) in (ValueError, RuntimeError) else type(exc).__name__
                    print(f"{guide}: проверка не завершена ({detail})", flush=True)
                    failed = True
        finally:
            browser.close()
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())

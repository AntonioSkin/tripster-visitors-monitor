"""Deliver approved task 8 reports using existing Telegram secrets.

Each message is reserved in GitHub before sending. Unknown delivery outcomes
require review instead of automatic resend. Credentials never enter logs.
"""
import base64
import hashlib
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen


def request_json(url, payload=None, headers=None):
    data = None if payload is None else json.dumps(payload).encode()
    with urlopen(Request(url, data=data, headers=headers or {}), timeout=30) as response:
        return json.load(response)


def validate(payload):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", payload["id"]):
        raise ValueError("Invalid delivery ID")
    messages = payload["messages"]
    if len(messages) != 2 or any(not isinstance(s, str) or not 1 <= len(s) <= 4000 for s in messages):
        raise ValueError("Expected two Telegram reports")
    return messages


def deliver(payload, read, write, send):
    messages = validate(payload)
    digest = hashlib.sha256(json.dumps(messages, ensure_ascii=False).encode()).hexdigest()
    receipt, sha = read()
    if receipt is None:
        receipt = {"id": payload["id"], "digest": digest, "messages": []}
    if receipt["digest"] != digest:
        raise ValueError("Delivery ID already used for different reports")
    for index, message in enumerate(messages):
        if index < len(receipt["messages"]):
            if receipt["messages"][index]["status"] == "sent":
                continue
            raise RuntimeError("Unknown delivery outcome; review before resending")
        receipt["messages"].append({"status": "reserved"})
        sha = write(receipt, sha)
        result = send(message)
        if not result.get("ok") or not isinstance(result.get("result", {}).get("message_id"), int):
            raise RuntimeError("Telegram did not confirm delivery")
        receipt["messages"][index] = {
            "status": "sent", "message_id": result["result"]["message_id"],
            "sent_at": datetime.now(timezone.utc).isoformat()}
        sha = write(receipt, sha)
    return receipt


def main():
    payload = json.loads(Path("data/monthly/request.json").read_text(encoding="utf-8"))
    validate(payload)
    repo = os.environ["GITHUB_REPOSITORY"]
    token = os.environ["GITHUB_TOKEN"]
    api = f"https://api.github.com/repos/{repo}/contents/data/monthly/deliveries/{payload['id']}.json"
    headers = {"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
               "Content-Type": "application/json"}
    def read():
        try:
            result = request_json(api + "?ref=main", headers=headers)
        except HTTPError as error:
            if error.code == 404:
                return None, None
            raise
        return json.loads(base64.b64decode(result["content"])), result["sha"]
    def write(receipt, sha):
        body = {"branch": "main", "message": f"Record task 8 delivery {payload['id']}",
                "content": base64.b64encode(json.dumps(receipt, ensure_ascii=False, indent=2).encode()).decode()}
        if sha:
            body["sha"] = sha
        # Contents API changes only this receipt, preserving concurrent task data.
        body_bytes = json.dumps(body).encode()
        req = Request(api, data=body_bytes, headers=headers, method="PUT")
        with urlopen(req, timeout=30) as response:
            return json.load(response)["content"]["sha"]
    def send(message):
        return request_json(
            "https://api.telegram.org/bot" + os.environ["TELEGRAM_BOT_TOKEN"] + "/sendMessage",
            {"chat_id": os.environ["TELEGRAM_CHAT_ID"], "text": message,
             "link_preview_options": {"is_disabled": True}},
            {"Content-Type": "application/json"})
    receipt = deliver(payload, read, write, send)
    print(json.dumps({"delivery_id": payload["id"], "messages": receipt["messages"]}))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("Task 8 delivery incomplete; inspect saved receipt. No automatic resend of uncertain messages.")
        raise SystemExit(1)


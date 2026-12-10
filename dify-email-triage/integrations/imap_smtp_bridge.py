#!/usr/bin/env python3
"""MWS Model Hub (clef-flash) + Dify — Универсальный IMAP/SMTP-мост для корпоративной почты.

Работает на чистой стандартной библиотеке Python 3.10+ (без сторонних зависимостей).
Подходит для Яндекс 360, Mail.ru для бизнеса, Microsoft Exchange (IMAP/SMTP), Postfix/Dovecot и Gmail (App Password).

Переменные окружения:
  DIFY_WORKFLOW_URL   — например, https://dify.yandry.ru/v1/workflows/run
  DIFY_API_KEY        — API-ключ расширенного приложения Dify (app-...)
  IMAP_HOST           — например, imap.yandex.ru / imap.gmail.com
  IMAP_PORT           — по умолчанию 993 (SSL)
  SMTP_HOST           — например, smtp.yandex.ru / smtp.gmail.com
  SMTP_PORT           — по умолчанию 465 (SSL)
  MAIL_USER           — логин почтового ящика (inbox@...)
  MAIL_PASSWORD       — пароль приложения (App Password)
  AUDIT_LOG_PATH      — путь к JSONL-журналу (по умолчанию triage_audit.jsonl)

Запуск:
  python3 imap_smtp_bridge.py --dry-run --once   # безопасный тестовый прогон
  python3 imap_smtp_bridge.py --once             # разовый боевой прогон (удобно для cron)
  python3 imap_smtp_bridge.py --interval 60      # постоянный опрос каждые 60 сек
"""
from __future__ import annotations

import argparse
import email
from email.header import decode_header
from email.message import EmailMessage
from email.policy import default as email_policy
import imaplib
import json
import os
from pathlib import Path
import smtplib
import ssl
import sys
import time
import urllib.error
import urllib.request


INTERESTING_HEADERS = (
    "Auto-Submitted",
    "Precedence",
    "X-Auto-Response-Suppress",
    "X-MWS-Triage-Routed",
    "List-Unsubscribe",
    "Reply-To",
)


def decode_mime_header(value: str | None) -> str:
    if not value:
        return ""
    parts = decode_header(value)
    chunks = []
    for text, enc in parts:
        if isinstance(text, bytes):
            chunks.append(text.decode(enc or "utf-8", errors="replace"))
        else:
            chunks.append(str(text))
    return "".join(chunks).strip()


def extract_body(msg: email.message.Message) -> str:
    if msg.is_multipart():
        plain_parts: list[str] = []
        html_parts: list[str] = []
        for part in msg.walk():
            ctype = part.get_content_type()
            disp = str(part.get("Content-Disposition") or "")
            if "attachment" in disp.lower():
                continue
            payload = part.get_payload(decode=True)
            if not payload:
                continue
            charset = part.get_content_charset() or "utf-8"
            decoded = payload.decode(charset, errors="replace")
            if ctype == "text/plain":
                plain_parts.append(decoded)
            elif ctype == "text/html":
                html_parts.append(decoded)
        if plain_parts:
            return "\n".join(plain_parts).strip()
        return "\n".join(html_parts).strip()
    payload = msg.get_payload(decode=True)
    if not payload:
        return ""
    charset = msg.get_content_charset() or "utf-8"
    return payload.decode(charset, errors="replace").strip()


def call_dify_workflow(
    dify_url: str,
    dify_api_key: str,
    from_email: str,
    subject: str,
    body: str,
    message_id: str,
    headers_dict: dict[str, str],
) -> dict:
    payload = {
        "inputs": {
            "from_email": from_email,
            "subject": subject,
            "body": body[:18000],
            "message_id": message_id,
            "headers_json": json.dumps(headers_dict, ensure_ascii=False),
        },
        "response_mode": "blocking",
        "user": "imap-smtp-bridge",
    }
    req = urllib.request.Request(
        dify_url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {dify_api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        data = json.loads(resp.read().decode("utf-8"))
    return (data.get("data") or {}).get("outputs") or {}


def send_smtp_forward(
    smtp_host: str,
    smtp_port: int,
    mail_user: str,
    mail_password: str,
    target_mailbox: str,
    reply_to: str,
    forward_subject: str,
    forward_body: str,
    route: str,
    priority: str,
) -> None:
    out = EmailMessage()
    out["From"] = mail_user
    out["To"] = target_mailbox
    if reply_to:
        out["Reply-To"] = reply_to
    out["Subject"] = forward_subject
    out["X-MWS-Triage-Routed"] = "true"
    out["X-MWS-Triage-Route"] = route
    out["X-MWS-Triage-Priority"] = priority
    out.set_content(forward_body, charset="utf-8")

    ctx = ssl.create_default_context()
    if smtp_port == 587:
        with smtplib.SMTP(smtp_host, smtp_port, timeout=30) as srv:
            srv.starttls(context=ctx)
            srv.login(mail_user, mail_password)
            srv.send_message(out)
    else:
        with smtplib.SMTP_SSL(smtp_host, smtp_port, context=ctx, timeout=30) as srv:
            srv.login(mail_user, mail_password)
            srv.send_message(out)


def append_audit(audit_path: Path, record: dict) -> None:
    with audit_path.open("a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def process_once(cfg: dict, dry_run: bool) -> int:
    processed = 0
    ctx = ssl.create_default_context()
    with imaplib.IMAP4_SSL(cfg["imap_host"], cfg["imap_port"], ssl_context=ctx) as imap:
        imap.login(cfg["mail_user"], cfg["mail_password"])
        imap.select("INBOX")
        status, data = imap.search(None, "UNSEEN")
        if status != "OK" or not data or not data[0]:
            print("Новых непрочитанных писем нет.")
            return 0

        msg_nums = data[0].split()[: cfg["max_batch"]]
        print(f"Найдено непрочитанных писем: {len(msg_nums)}")

        for num in msg_nums:
            # BODY.PEEK[] читает письмо, не ставя флаг \Seen преждевременно
            st, msg_data = imap.fetch(num, "(BODY.PEEK[])")
            if st != "OK" or not msg_data or not isinstance(msg_data[0], tuple):
                continue

            raw_bytes = msg_data[0][1]
            msg = email.message_from_bytes(raw_bytes, policy=email_policy)

            from_email = decode_mime_header(msg.get("From"))
            subject = decode_mime_header(msg.get("Subject")) or "(без темы)"
            message_id = (msg.get("Message-ID") or "").strip()
            body = extract_body(msg)
            headers_dict = {
                h: str(msg.get(h)) for h in INTERESTING_HEADERS if msg.get(h) is not None
            }

            try:
                outputs = call_dify_workflow(
                    cfg["dify_url"],
                    cfg["dify_api_key"],
                    from_email,
                    subject,
                    body,
                    message_id,
                    headers_dict,
                )
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as exc:
                print(f"[ERROR] Dify API сбой для {message_id}: {exc}", file=sys.stderr)
                continue

            route = outputs.get("route", "manual_review")
            priority = outputs.get("priority", "P2")
            target = outputs.get("target_mailbox", "")
            should_forward = str(outputs.get("should_forward", "no")).lower() == "yes"
            fwd_subj = outputs.get("forward_subject") or f"[{priority}] {subject}"
            fwd_body = outputs.get("forward_body") or body

            if should_forward and target:
                if dry_run:
                    print(f"[DRY-RUN] {route} ({priority}) -> {target} | {fwd_subj}")
                else:
                    send_smtp_forward(
                        cfg["smtp_host"],
                        cfg["smtp_port"],
                        cfg["mail_user"],
                        cfg["mail_password"],
                        target,
                        from_email,
                        fwd_subj,
                        fwd_body,
                        route,
                        priority,
                    )
                    print(f"[SENT] {route} ({priority}) -> {target} | {fwd_subj}")
            else:
                print(f"[NO-FORWARD] {route} | {subject}")

            if not dry_run:
                imap.store(num, "+FLAGS", "\\Seen")

            append_audit(
                Path(cfg["audit_log"]),
                {
                    "ts": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                    "dry_run": dry_run,
                    "message_id": message_id,
                    "from": from_email,
                    "subject": subject,
                    "route": route,
                    "priority": priority,
                    "target_mailbox": target,
                    "should_forward": should_forward,
                },
            )
            processed += 1

    return processed


def main() -> None:
    parser = argparse.ArgumentParser(description="IMAP/SMTP-мост к Dify + MWS clef-flash")
    parser.add_argument("--dry-run", action="store_true", help="Не отправлять письма и не помечать прочитанными")
    parser.add_argument("--once", action="store_true", help="Выполнить один цикл опроса и выйти")
    parser.add_argument("--interval", type=int, default=60, help="Интервал опроса в секундах (по умолчанию 60)")
    parser.add_argument("--max-batch", type=int, default=15, help="Максимум писем за один цикл")
    args = parser.parse_args()

    required = ("DIFY_WORKFLOW_URL", "DIFY_API_KEY", "IMAP_HOST", "SMTP_HOST", "MAIL_USER", "MAIL_PASSWORD")
    missing = [k for k in required if not os.environ.get(k)]
    if missing:
        print(f"Не заданы обязательные переменные окружения: {', '.join(missing)}", file=sys.stderr)
        sys.exit(2)

    cfg = {
        "dify_url": os.environ["DIFY_WORKFLOW_URL"],
        "dify_api_key": os.environ["DIFY_API_KEY"],
        "imap_host": os.environ["IMAP_HOST"],
        "imap_port": int(os.environ.get("IMAP_PORT", "993")),
        "smtp_host": os.environ["SMTP_HOST"],
        "smtp_port": int(os.environ.get("SMTP_PORT", "465")),
        "mail_user": os.environ["MAIL_USER"],
        "mail_password": os.environ["MAIL_PASSWORD"],
        "audit_log": os.environ.get("AUDIT_LOG_PATH", "triage_audit.jsonl"),
        "max_batch": args.max_batch,
    }

    if args.once:
        process_once(cfg, dry_run=args.dry_run)
        return

    print(f"Запущен опрос {cfg['imap_host']} каждые {args.interval} сек (dry_run={args.dry_run})...")
    while True:
        try:
            process_once(cfg, dry_run=args.dry_run)
        except Exception as exc:
            print(f"[WARN] Ошибка цикла: {exc}", file=sys.stderr)
        time.sleep(args.interval)


if __name__ == "__main__":
    main()

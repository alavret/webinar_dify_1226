#!/usr/bin/env python3
"""
Строит app_email_triage_extended.yml с IMAP-входом и SMTP-отправкой.

Изменения против исходного файла:
  1. start заменён на trigger_schedule (Schedule Trigger, cron */15 * * * *):
     Dify сам запускает workflow по расписанию (внутренний планировщик,
     celery-beat poller + очередь schedule_executor), внешний cron не нужен.
     imap_fetch (code) читает непрочитанные из IMAP (env-настройки),
     помечает прочитанным, отдаёт поля письма + imap_uid + message_id.
  2. if_imap_found: yes -> обработка, error -> end_imap_error, else -> end_noop.
  3. Все ссылки start.* ниже по потоку заменены на imap_fetch.*.
  4. http_dispatch (webhook) заменён на smtp_send (SMTP_SSL 465, env-настройки).
  5. Перед каждым конечным этапом добавлен imap_move_* (code): перемещает
     исходное письмо в dify-processed / dify-spam / dify-bad / dify-need-attention
     (по сохранённому UID с проверкой Message-ID, фолбэк — поиск).
  6. env: убраны MAIL_DISPATCH_WEBHOOK_URL/TOKEN, добавлены IMAP_*/SMTP_*;
     ящики отделов по умолчанию = landy33@yandex.ru (самодостаточный стенд).
"""
import copy
import os
import yaml

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(HERE, "app_email_triage_extended.yml")
BAK = os.path.join(HERE, "app_email_triage_extended.yml.bak-pre-imap")

IMAP_HOST = "imap.yandex.ru"
IMAP_PORT = "993"
SMTP_HOST = "smtp.yandex.ru"
SMTP_PORT = "465"
MAILBOX = "landy33@yandex.ru"
# Реальный clef-эндпоинт стенда (в исходном бэкапе — плейсхолдер <YOUR_PROJECT>)
CLEF_URL = "https://gpt.mwsapis.ru/projects/alavret/typesafe/v1/systemone"

# --------------------------------------------------------------------------
# Код нод (отлажен в dify-sandbox 0.2.15 стенда, см. сессию отладки)
# --------------------------------------------------------------------------

FETCH_CODE = '''import imaplib
import email
import email.policy
import json
from email.utils import parseaddr

MAX_BODY_CHARS = 20000
HEADER_KEYS = [
    "message-id", "in-reply-to", "references", "auto-submitted",
    "precedence", "x-mws-triage-routed", "return-path",
    "x-yandex-spam", "x-mailer", "date", "to", "cc",
]


def _extract_body(msg) -> str:
    plain, html = "", ""
    if msg.is_multipart():
        for part in msg.walk():
            if part.get_content_disposition() == "attachment":
                continue
            ctype = part.get_content_type()
            try:
                payload = part.get_content()
            except Exception:
                continue
            if isinstance(payload, str):
                if ctype == "text/plain" and not plain:
                    plain = payload
                elif ctype == "text/html" and not html:
                    html = payload
    else:
        try:
            payload = msg.get_content()
        except Exception:
            payload = ""
        if isinstance(payload, str):
            if msg.get_content_type() == "text/html":
                html = payload
            else:
                plain = payload
    return (plain or html or "")[:MAX_BODY_CHARS]


def _empty(err=""):
    return {
        "found": "no" if not err else "error",
        "error_message": err[:400],
        "from_email": "", "subject": "", "body": "",
        "message_id": "", "headers_json": "{}",
        "imap_uid": "", "source": "imap",
    }


def main(imap_host, imap_port, imap_user, imap_password):
    try:
        M = imaplib.IMAP4_SSL(imap_host, int(imap_port or 993), timeout=25)
    except Exception as exc:
        return _empty(f"IMAP connect: {type(exc).__name__}: {exc}")
    try:
        M.login(imap_user, imap_password)
        M.select("INBOX")
        typ, data = M.uid("search", None, "UNSEEN")
        uids = (data[0] or b"").split()
        if typ != "OK":
            return _empty(f"UID SEARCH UNSEEN: {typ}")
        if not uids:
            return _empty()
        uid = uids[0].decode()  # самое старое непрочитанное (FIFO)
        typ, msg_data = M.uid("fetch", uid, "(BODY.PEEK[])")
        raw = None
        for part in msg_data:
            if isinstance(part, tuple):
                raw = part[1]
                break
        if raw is None:
            return _empty("UID FETCH: пустый ответ")
        msg = email.message_from_bytes(raw, policy=email.policy.default)
        from_hdr = str(msg.get("from") or "")
        from_email = parseaddr(from_hdr)[1] or from_hdr
        headers = {}
        for key in HEADER_KEYS:
            val = msg.get(key)
            if val is not None:
                headers[key] = str(val)[:500]
        # Помечаем прочитанным: письмо не будет повторно взято при сбое workflow.
        M.uid("store", uid, "+FLAGS", "(\\\\Seen)")
        return {
            "found": "yes",
            "error_message": "",
            "from_email": from_email[:256],
            "subject": str(msg.get("subject") or "")[:512],
            "body": _extract_body(msg),
            "message_id": str(msg.get("message-id") or "")[:256],
            "headers_json": json.dumps(headers, ensure_ascii=False),
            "imap_uid": uid,
            "source": "imap",
        }
    except Exception as exc:
        return _empty(f"{type(exc).__name__}: {exc}")
    finally:
        try:
            M.logout()
        except Exception:
            pass
'''

SEND_CODE = '''import smtplib
from email.mime.text import MIMEText
from email.header import Header
from email.utils import formatdate, make_msgid


def main(smtp_host, smtp_port, smtp_user, smtp_password, to_email, subject, body):
    to = (to_email or "").strip()
    if not to:
        return {
            "send_status": "skipped",
            "send_error": "пустой адрес получателя",
            "sent_message_id": "",
            "move_folder_hint": "dify-need-attention",
        }
    msg = MIMEText(body or "", "plain", "utf-8")
    msg["Subject"] = Header(subject or "(без темы)", "utf-8")
    msg["From"] = smtp_user
    msg["To"] = to
    msg["Date"] = formatdate(localtime=True)
    domain = smtp_user.split("@")[-1] if "@" in smtp_user else "local"
    msg["Message-ID"] = make_msgid(domain=domain)
    # Защитный заголовок от почтовых петель (предфильтр проверяет его).
    msg["X-MWS-Triage-Routed"] = "true"
    try:
        with smtplib.SMTP_SSL(smtp_host, int(smtp_port or 465), timeout=25) as s:
            s.login(smtp_user, smtp_password)
            s.send_message(msg)
        return {
            "send_status": "ok",
            "send_error": "",
            "sent_message_id": msg["Message-ID"],
            "move_folder_hint": "dify-processed",
        }
    except Exception as exc:
        return {
            "send_status": "error",
            "send_error": f"{type(exc).__name__}: {exc}"[:500],
            "sent_message_id": "",
            "move_folder_hint": "dify-need-attention",
        }
'''


def move_code(default_folder: str, use_skip_reason: bool) -> str:
    skip_logic = '''    folder = (override_folder or "").strip()
    if not folder and (skip_reason or "").startswith("empty"):
        folder = "dify-bad"
    if not folder:
        folder = DEFAULT_FOLDER'''
    plain_logic = '''    folder = (override_folder or "").strip() or DEFAULT_FOLDER'''
    signature = (
        "def main(imap_host, imap_port, imap_user, imap_password,\n"
        "         message_id, imap_uid, override_folder, skip_reason):"
        if use_skip_reason else
        "def main(imap_host, imap_port, imap_user, imap_password,\n"
        "         message_id, imap_uid, override_folder):"
    )
    return f'''import imaplib

DEFAULT_FOLDER = "{default_folder}"


def _mid_of(M, uid):
    """Message-ID письма по UID (без проставления флага Seen)."""
    try:
        typ, d = M.uid("fetch", uid, "(BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])")
        if typ != "OK":
            return ""
        raw = b"".join(p[1] for p in d if isinstance(p, tuple))
        for line in raw.decode(errors="replace").splitlines():
            if line.lower().startswith("message-id:"):
                return line.split(":", 1)[1].strip()
    except Exception:
        pass
    return ""


{signature}
{skip_logic if use_skip_reason else plain_logic}
    mid = (message_id or "").strip()
    try:
        M = imaplib.IMAP4_SSL(imap_host, int(imap_port or 993), timeout=25)
    except Exception as exc:
        return {{"move_status": "error", "move_folder": folder, "move_uid": "",
                "move_note": f"connect: {{type(exc).__name__}}"[:400]}}
    try:
        M.login(imap_user, imap_password)
        try:
            M.create(folder)  # уже существует -> NO, не страшно
        except Exception:
            pass
        M.select("INBOX")
        target = ""
        # 1) по сохранённому UID (надёжно в рамках одного прогона workflow)
        uid = (imap_uid or "").strip()
        if uid and uid.isdigit():
            if not mid or _mid_of(M, uid) == mid:
                target = uid
        # 2) фолбэк: поиск по заголовку Message-ID
        #    (у Яндекса UID SEARCH HEADER Message-ID может отдавать backend error)
        if not target and mid and mid != "n/a":
            try:
                typ, d = M.uid("search", None, f'(HEADER Message-ID "{{mid}}")')
                if typ == "OK":
                    found = (d[0] or b"").split()
                    if found:
                        target = found[0].decode()
            except Exception:
                pass
        if not target:
            return {{"move_status": "not_found", "move_folder": folder, "move_uid": "",
                    "move_note": "письмо не найдено (ни по UID, ни по Message-ID)"}}
        try:
            typ, _ = M.uid("move", target, folder)
            if typ != "OK":
                raise RuntimeError("MOVE not OK")
            method = "UID MOVE"
        except Exception:
            typ, _ = M.uid("copy", target, folder)
            if typ != "OK":
                return {{"move_status": "error", "move_folder": folder, "move_uid": target,
                        "move_note": "UID COPY failed"}}
            M.uid("store", target, "+FLAGS.SILENT", "(\\\\Deleted)")
            M.expunge()
            method = "COPY+DELETE"
        return {{"move_status": "ok", "move_folder": folder, "move_uid": target,
                "move_note": method}}
    except Exception as exc:
        return {{"move_status": "error", "move_folder": folder, "move_uid": "",
                "move_note": f"{{type(exc).__name__}}: {{exc}}"[:400]}}
    finally:
        try:
            M.logout()
        except Exception:
            pass
'''


# --------------------------------------------------------------------------
# Хелперы для сборки графа
# --------------------------------------------------------------------------

def code_node(node_id, title, desc, code, variables, outputs, x, y):
    return {
        "id": node_id,
        "type": "custom",
        "position": {"x": x, "y": y},
        "positionAbsolute": {"x": x, "y": y},
        "width": 244,
        "height": 120,
        "selected": False,
        "sourcePosition": "right",
        "targetPosition": "left",
        "zIndex": 0,
        "data": {
            "selected": False,
            "type": "code",
            "title": title,
            "desc": desc,
            "code_language": "python3",
            "variables": [
                {"variable": var, "value_selector": selector}
                for var, selector in variables
            ],
            "code": code,
            "outputs": {
                name: {"type": ttype, "children": None}
                for name, ttype in outputs
            },
        },
    }


def ifelse_node(node_id, title, desc, case_id, var_selector, value, x, y, operator="is"):
    return {
        "id": node_id,
        "type": "custom",
        "position": {"x": x, "y": y},
        "positionAbsolute": {"x": x, "y": y},
        "width": 244,
        "height": 130,
        "selected": False,
        "sourcePosition": "right",
        "targetPosition": "left",
        "zIndex": 0,
        "data": {
            "selected": False,
            "type": "if-else",
            "title": title,
            "desc": desc,
            "cases": [{
                "case_id": case_id,
                "id": case_id,
                "logical_operator": "and",
                "conditions": [{
                    "id": f"cond-{case_id}",
                    "varType": "string",
                    "variable_selector": var_selector,
                    "comparison_operator": operator,
                    "value": value,
                }],
            }],
        },
    }


def end_node(node_id, title, desc, outputs, x, y, width=260):
    return {
        "id": node_id,
        "type": "custom",
        "position": {"x": x, "y": y},
        "positionAbsolute": {"x": x, "y": y},
        "width": width,
        "height": 120,
        "selected": False,
        "sourcePosition": "right",
        "targetPosition": "left",
        "zIndex": 0,
        "data": {
            "selected": False,
            "type": "end",
            "title": title,
            "desc": desc,
            "outputs": [
                {"variable": var, "value_selector": selector, "value_type": vtype}
                for var, selector, vtype in outputs
            ],
        },
    }


def edge(edge_id, source, target, source_handle, source_type, target_type):
    return {
        "id": edge_id,
        "source": source,
        "sourceHandle": source_handle,
        "target": target,
        "targetHandle": "target",
        "type": "custom",
        "zIndex": 0,
        "data": {
            "isInIteration": False,
            "sourceType": source_type,
            "targetType": target_type,
        },
    }


def out(name, ttype="string"):
    return name, ttype


# --------------------------------------------------------------------------
# Сборка
# --------------------------------------------------------------------------

def main():
    with open(SRC, "r", encoding="utf-8") as f:
        doc = yaml.safe_load(f)

    wf = doc["workflow"]
    graph = wf["graph"]
    nodes = graph["nodes"]
    edges = graph["edges"]

    # --- 0. бэкап исходника -------------------------------------------------
    if not os.path.exists(BAK):
        with open(BAK, "w", encoding="utf-8") as f:
            yaml.safe_dump(doc, f, allow_unicode=True, sort_keys=False, width=10000)
        print(f"backup: {BAK}")

    # --- 1. описание приложения ---------------------------------------------
    doc["app"]["description"] = (
        "Production-ready маршрутизатор входящей почты на MWS Model Hub: запуск по расписанию "
        "Schedule Trigger (каждые 15 мин) → IMAP-поллер "
        "(непрочитанные из Яндекс-ящика, по одному письму за запуск) → guard на prompt injection "
        "(fail-closed на отправку) → предфильтр петель/автоответчиков → 3-вопросный clef-flash → "
        "Confidence Gate (manual_review для сомнительных/смешанных) → LLM-сводка только для рабочих "
        "писем → отправка пересылки по SMTP SSL (465) → перемещение исходного письма в папку "
        "dify-processed / dify-spam / dify-bad / dify-need-attention."
    )

    # --- 2. переменные окружения --------------------------------------------
    env_vars = wf["environment_variables"]
    # clef-эндпоинт: в исходнике плейсхолдер — подставляем реальный URL стенда
    for v in env_vars:
        if v["name"] == "MWS_CLEF_URL":
            v["value"] = CLEF_URL
    env_vars = [v for v in env_vars if v["name"] not in
                ("MAIL_DISPATCH_WEBHOOK_URL", "MAIL_DISPATCH_TOKEN")]
    for v in env_vars:
        if v["name"] in ("SALES_EMAIL", "SUPPORT_EMAIL", "QUALITY_EMAIL", "TRIAGE_EMAIL"):
            v["value"] = MAILBOX

    def add_env(vid, name, value, vtype, description):
        env_vars.append({
            "id": vid, "name": name, "value": value, "value_type": vtype,
            "description": description, "selector": ["env", name],
        })

    add_env("env-ext-imap-host", "IMAP_HOST", IMAP_HOST, "string",
            "IMAP-сервер ящика-приёмника (входящие письма)")
    add_env("env-ext-imap-port", "IMAP_PORT", IMAP_PORT, "string",
            "Порт IMAP over SSL")
    add_env("env-ext-imap-user", "IMAP_USER", MAILBOX, "string",
            "Логин (полный адрес) ящика-приёмника")
    add_env("env-ext-imap-password", "IMAP_PASSWORD", "buxdvshaegfwvwbf", "secret",
            "App-password Яндекса для IMAP")
    add_env("env-ext-smtp-host", "SMTP_HOST", SMTP_HOST, "string",
            "SMTP-сервер для отправки пересылки (SSL)")
    add_env("env-ext-smtp-port", "SMTP_PORT", SMTP_PORT, "string",
            "Порт SMTP over SSL (465); порт 25 в облаке закрыт, 465/587 доступны")
    add_env("env-ext-smtp-user", "SMTP_USER", MAILBOX, "string",
            "Логин (полный адрес) для SMTP-отправки")
    add_env("env-ext-smtp-password", "SMTP_PASSWORD", "buxdvshaegfwvwbf", "secret",
            "App-password Яндекса для SMTP")
    wf["environment_variables"] = env_vars

    # --- 3. сдвиг существующих нод (кроме start) вправо на 620 ---------------
    for n in nodes:
        if n["id"] != "start":
            n["position"]["x"] += 620
            n["positionAbsolute"]["x"] += 620

    # --- 4. start -> trigger_schedule (Schedule Trigger, cron */15) ----------
    start = next(n for n in nodes if n["id"] == "start")
    trigger_schedule = {
        "id": "trigger_schedule",
        "type": "custom",
        "position": dict(start["position"]),
        "positionAbsolute": dict(start["positionAbsolute"]),
        "width": 244,
        "height": 100,
        "selected": False,
        "sourcePosition": "right",
        "targetPosition": "left",
        "zIndex": 0,
        "data": {
            "selected": False,
            "type": "trigger-schedule",
            "title": "Расписание: каждые 15 минут",
            "desc": (
                "Внутренний планировщик Dify запускает workflow по cron-расписанию "
                "*/15 * * * * (Europe/Moscow). За один запуск обрабатывается одно "
                "письмо; нет непрочитанных — тихое завершение."
            ),
            "version": "1",
            "mode": "cron",
            "cron_expression": "*/15 * * * *",
            "timezone": "Europe/Moscow",
        },
    }
    nodes = [n for n in nodes if n["id"] != "start"] + [trigger_schedule]

    # --- 5. замена ссылок start.* -> imap_fetch.* ---------------------------
    def rewire(node_id):
        node = next(n for n in nodes if n["id"] == node_id)
        for var in node["data"].get("variables", []):
            if var["value_selector"] and var["value_selector"][0] == "start":
                var["value_selector"] = ["imap_fetch", var["value_selector"][1]]

    for nid in ("ext_guard_prep", "prefilter", "confidence_gate", "build_dispatch"):
        rewire(nid)

    llm = next(n for n in nodes if n["id"] == "llm_extract")
    for pt in llm["data"]["prompt_template"]:
        pt["text"] = (pt["text"]
                      .replace("{{#start.from_email#}}", "{{#imap_fetch.from_email#}}")
                      .replace("{{#start.subject#}}", "{{#imap_fetch.subject#}}"))

    # --- 6. build_dispatch: SMTP вместо webhook -----------------------------
    bd = next(n for n in nodes if n["id"] == "build_dispatch")
    bd["data"]["desc"] = (
        "Формирует письмо с тегом приоритета и заголовком X-MWS-Triage-Routed; "
        "далее отправка по SMTP SSL из code-node."
    )
    bd["data"]["variables"] = [v for v in bd["data"]["variables"]
                               if v["variable"] != "webhook_url"]
    code = bd["data"]["code"]
    old_sig = "    message_id: str,\n    webhook_url: str,\n    guard_zone: str = \"allow\",\n"
    new_sig = "    message_id: str,\n    guard_zone: str = \"allow\",\n"
    assert old_sig in code, "build_dispatch: signature not found"
    code = code.replace(old_sig, new_sig)
    old_disp = """    url_clean = (webhook_url or "").strip()
    dispatch_enabled = (
        "yes"
        if (url_clean.startswith("http://") or url_clean.startswith("https://"))
        and "<" not in url_clean
        and not guard_review
        else "no"
    )

    audit_status = "ready_to_dispatch" if dispatch_enabled == "yes" else (
        "review_hold" if guard_review else "dry_run_preview")"""
    new_disp = """    # Отправка выполняется по SMTP SSL напрямую из code-node;
    # блокирует только зона review guard (нужно подтверждение человеком).
    dispatch_enabled = "no" if guard_review else "yes"

    audit_status = "ready_to_dispatch" if dispatch_enabled == "yes" else "review_hold\""""
    assert old_disp in code, "build_dispatch: dispatch_enabled block not found"
    code = code.replace(old_disp, new_disp)
    # target_mailbox нужен как output: по нему smtp_send выбирает получателя
    old_ret = '    return {\n        "forward_subject": forward_subject,'
    new_ret = '    return {\n        "forward_subject": forward_subject,\n        "target_mailbox": target_mailbox,'
    assert old_ret in code, "build_dispatch: return dict not found"
    code = code.replace(old_ret, new_ret)
    bd["data"]["code"] = code
    bd["data"]["outputs"]["target_mailbox"] = {"type": "string", "children": None}

    # --- 7. if_webhook: обновить подписи ------------------------------------
    iw = next(n for n in nodes if n["id"] == "if_webhook")
    iw["data"]["title"] = "8. Отправка разрешена?"
    iw["data"]["desc"] = ("Зона review guard запрещает автоматическую пересылку; "
                          "иначе — SMTP-отправка ответственному отделу.")

    # --- 8. удалить http_dispatch и ненужные рёбра ---------------------------
    nodes = [n for n in nodes if n["id"] != "http_dispatch"]
    drop_edges = {
        "e-start-ext_guard_prep-source",
        "e-ext_guard_router-end_injection-case_block",
        "e-if_skip-end_skip-case_skip",
        "e-if_spam-end_spam-case_spam",
        "e-if_webhook-http_dispatch-case_webhook",
        "e-http_dispatch-end_dispatched-source",
        "e-if_webhook-end_dryrun-false",
    }
    edges = [e for e in edges if e["id"] not in drop_edges]

    # --- 9. новые ноды --------------------------------------------------------

    imap_env = [
        ("imap_host", ["env", "IMAP_HOST"]),
        ("imap_port", ["env", "IMAP_PORT"]),
        ("imap_user", ["env", "IMAP_USER"]),
        ("imap_password", ["env", "IMAP_PASSWORD"]),
    ]
    fetch_vars = list(imap_env)
    fetch_outs = [out("found"), out("error_message"), out("from_email"),
                  out("subject"), out("body"), out("message_id"),
                  out("headers_json"), out("imap_uid"), out("source")]
    nodes.append(code_node(
        "imap_fetch", "0. IMAP: взять новое письмо",
        "Подключается к IMAP (env), берёт самое старое непрочитанное письмо INBOX, "
        "помечает его прочитанным и отдаёт поля + message_id + UID.",
        FETCH_CODE, fetch_vars, fetch_outs, 340, 320))

    nodes.append(ifelse_node(
        "if_imap_found", "0b. Есть письмо?",
        "yes — в обработку; error — конец с ошибкой; нет — тихое завершение "
        "(для периодического запуска по расписанию).",
        "case_found", ["imap_fetch", "found"], "yes", 640, 320))

    nodes.append(end_node(
        "end_noop", "0c. Нет новых писем",
        "Непрочитанных писем нет — запуск по расписанию завершается без работы.",
        [("found", ["imap_fetch", "found"], "string"),
         ("source", ["imap_fetch", "source"], "string")],
        940, 620))

    nodes.append(end_node(
        "end_imap_error", "0d. Ошибка IMAP",
        "Не удалось подключиться/прочитать ящик — проверить учётные данные и доступ "
        "почтовых программ в настройках Яндекса.",
        [("found", ["imap_fetch", "found"], "string"),
         ("error_message", ["imap_fetch", "error_message"], "string")],
        940, 780))

    smtp_vars = [
        ("smtp_host", ["env", "SMTP_HOST"]),
        ("smtp_port", ["env", "SMTP_PORT"]),
        ("smtp_user", ["env", "SMTP_USER"]),
        ("smtp_password", ["env", "SMTP_PASSWORD"]),
        ("to_email", ["build_dispatch", "target_mailbox"]),
        ("subject", ["build_dispatch", "forward_subject"]),
        ("body", ["build_dispatch", "forward_body"]),
    ]
    nodes.append(code_node(
        "smtp_send", "9. Отправка пересылки (SMTP SSL)",
        "Отправляет письмо ответственному отделу через SMTP_SSL (порт 465; 25 в облаке "
        "закрыт). Заголовок X-MWS-Triage-Routed защищает от почтовых петель. "
        "move_folder_hint: dify-processed при успехе, dify-need-attention при ошибке.",
        SEND_CODE, smtp_vars,
        [out("send_status"), out("send_error"), out("sent_message_id"),
         out("move_folder_hint")],
        4260, 260))

    move_common = [
        ("imap_host", ["env", "IMAP_HOST"]),
        ("imap_port", ["env", "IMAP_PORT"]),
        ("imap_user", ["env", "IMAP_USER"]),
        ("imap_password", ["env", "IMAP_PASSWORD"]),
        ("message_id", ["imap_fetch", "message_id"]),
        ("imap_uid", ["imap_fetch", "imap_uid"]),
    ]
    move_outs = [out("move_status"), out("move_folder"), out("move_uid"), out("move_note")]

    nodes.append(code_node(
        "imap_move_bad", "0e. IMAP: в dify-bad",
        "Перемещает исходное письмо (по UID с проверкой Message-ID) в папку dify-bad.",
        move_code("dify-bad", False),
        move_common + [("override_folder", ["ext_guard_parse", "empty"])],
        move_outs, 1560, 620))

    nodes.append(code_node(
        "imap_move_skip", "2c. IMAP: dify-processed / dify-bad",
        "Перемещает пропущенное письмо в dify-processed; пустые/битые письма — в dify-bad.",
        move_code("dify-processed", True),
        move_common + [("override_folder", ["ext_guard_parse", "empty"]),
                       ("skip_reason", ["prefilter", "skip_reason"])],
        move_outs, 2460, 120))

    nodes.append(code_node(
        "imap_move_spam", "5c. IMAP: в dify-spam",
        "Перемещает уверенный спам в папку dify-spam.",
        move_code("dify-spam", False),
        move_common + [("override_folder", ["ext_guard_parse", "empty"])],
        move_outs, 3360, 150))

    nodes.append(code_node(
        "imap_move_processed", "10c. IMAP: dify-processed / dify-need-attention",
        "После SMTP-отправки: успех — dify-processed, ошибка отправки — dify-need-attention.",
        move_code("dify-processed", False),
        move_common + [("override_folder", ["smtp_send", "move_folder_hint"])],
        move_outs, 4560, 260))

    nodes.append(code_node(
        "imap_move_attention", "10d. IMAP: в dify-need-attention",
        "Письмо разобрано, но автоматическая отправка запрещена (зона review) — "
        "перемещается в dify-need-attention для ручного решения.",
        move_code("dify-need-attention", False),
        move_common + [("override_folder", ["ext_guard_parse", "empty"])],
        move_outs, 4260, 500))

    # --- 10. новые рёбра ------------------------------------------------------
    new_edges = [
        edge("e-trigger_schedule-imap_fetch-source", "trigger_schedule", "imap_fetch", "source", "trigger-schedule", "code"),
        edge("e-imap_fetch-if_imap_found-source", "imap_fetch", "if_imap_found", "source", "code", "if-else"),
        edge("e-if_imap_found-ext_guard_prep-case_found", "if_imap_found", "ext_guard_prep", "case_found", "if-else", "code"),
        edge("e-if_imap_found-end_noop-false", "if_imap_found", "end_noop", "false", "if-else", "end"),
        edge("e-if_imap_found-end_imap_error-case_error", "if_imap_found", "end_imap_error", "case_error", "if-else", "end"),
        edge("e-ext_guard_router-imap_move_bad-case_block", "ext_guard_router", "imap_move_bad", "case_block", "if-else", "code"),
        edge("e-imap_move_bad-end_injection-source", "imap_move_bad", "end_injection", "source", "code", "end"),
        edge("e-if_skip-imap_move_skip-case_skip", "if_skip", "imap_move_skip", "case_skip", "if-else", "code"),
        edge("e-imap_move_skip-end_skip-source", "imap_move_skip", "end_skip", "source", "code", "end"),
        edge("e-if_spam-imap_move_spam-case_spam", "if_spam", "imap_move_spam", "case_spam", "if-else", "code"),
        edge("e-imap_move_spam-end_spam-source", "imap_move_spam", "end_spam", "source", "code", "end"),
        edge("e-if_webhook-smtp_send-case_webhook", "if_webhook", "smtp_send", "case_webhook", "if-else", "code"),
        edge("e-smtp_send-imap_move_processed-source", "smtp_send", "imap_move_processed", "source", "code", "code"),
        edge("e-imap_move_processed-end_dispatched-source", "imap_move_processed", "end_dispatched", "source", "code", "end"),
        edge("e-if_webhook-imap_move_attention-false", "if_webhook", "imap_move_attention", "false", "if-else", "code"),
        edge("e-imap_move_attention-end_dryrun-source", "imap_move_attention", "end_dryrun", "source", "code", "end"),
    ]
    edges.extend(new_edges)

    # --- 11. if_imap_found: добавить case_error -------------------------------
    iif = next(n for n in nodes if n["id"] == "if_imap_found")
    iif["data"]["cases"].append({
        "case_id": "case_error",
        "id": "case_error",
        "logical_operator": "and",
        "conditions": [{
            "id": "cond-case-error",
            "varType": "string",
            "variable_selector": ["imap_fetch", "found"],
            "comparison_operator": "is",
            "value": "error",
        }],
    })

    # --- 12. конечные ноды: добавить результаты move/send ---------------------
    def add_end_outputs(node_id, extra):
        node = next(n for n in nodes if n["id"] == node_id)
        existing = {o["variable"] for o in node["data"]["outputs"]}
        for var, sel, vtype in extra:
            if var not in existing:
                node["data"]["outputs"].append(
                    {"variable": var, "value_selector": sel, "value_type": vtype})

    move_sel = [("move_status", ["imap_move_bad", "move_status"], "string"),
                ("move_folder", ["imap_move_bad", "move_folder"], "string")]
    add_end_outputs("end_injection", move_sel)

    move_sel = [("move_status", ["imap_move_skip", "move_status"], "string"),
                ("move_folder", ["imap_move_skip", "move_folder"], "string")]
    add_end_outputs("end_skip", move_sel)

    move_sel = [("move_status", ["imap_move_spam", "move_status"], "string"),
                ("move_folder", ["imap_move_spam", "move_folder"], "string")]
    add_end_outputs("end_spam", move_sel)

    # end_dispatched: http_dispatch.status_code -> smtp_send.send_status
    ed = next(n for n in nodes if n["id"] == "end_dispatched")
    for o in ed["data"]["outputs"]:
        if o["value_selector"][0] == "http_dispatch":
            o["value_selector"] = ["smtp_send", "send_status"]
            o["value_type"] = "string"
    add_end_outputs("end_dispatched", [
        ("send_error", ["smtp_send", "send_error"], "string"),
        ("move_status", ["imap_move_processed", "move_status"], "string"),
        ("move_folder", ["imap_move_processed", "move_folder"], "string"),
        ("imap_uid", ["imap_fetch", "imap_uid"], "string"),
    ])

    add_end_outputs("end_dryrun", [
        ("move_status", ["imap_move_attention", "move_status"], "string"),
        ("move_folder", ["imap_move_attention", "move_folder"], "string"),
        ("imap_uid", ["imap_fetch", "imap_uid"], "string"),
    ])

    graph["nodes"] = nodes
    graph["edges"] = edges

    # --- 13. сохранить ---------------------------------------------------------
    with open(SRC, "w", encoding="utf-8") as f:
        yaml.safe_dump(doc, f, allow_unicode=True, sort_keys=False, width=10000,
                       default_flow_style=False)
    print(f"written: {SRC} (nodes={len(nodes)}, edges={len(edges)})")


if __name__ == "__main__":
    main()

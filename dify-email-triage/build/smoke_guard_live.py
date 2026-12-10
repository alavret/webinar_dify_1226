#!/usr/bin/env python3
"""Живой прогон guard-узла: код берётся из собранного DSL, вызов — в реальный API.

Валидатор проверяет Python-узлы на моках; этот скрипт проверяет то же самое на
настоящем `/typesafe/v1/systemone` — то есть отвечает на вопрос «а что модель
вернёт на реальных письмах из sample_emails/».

Запуск:
    export MWS_API_KEY=...          # или HERMES_CUSTOM_MWS_API_KEY
    export MWS_CLEF_URL=https://gpt.mwsapis.ru/projects/<проект>/typesafe/v1/systemone
    python3 build/smoke_guard_live.py                # простой Workflow
    python3 build/smoke_guard_live.py --dsl extended # расширенный Workflow

Без ключа/URL скрипт завершается с кодом 0 и сообщением «пропущено» — чтобы не
ронять CI там, где сети нет.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import ssl
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import yaml

BASE_DIR = Path(__file__).resolve().parent.parent
DIFY_DIR = BASE_DIR / "dify"
SAMPLES = BASE_DIR / "sample_emails"
RPM_LIMIT = 45  # у clef-flash 50 RPM

DSL_FILES = {
    "simple": DIFY_DIR / "app_email_triage_simple.yml",
    "extended": DIFY_DIR / "app_email_triage_extended.yml",
}
NODE_IDS = {
    "simple": ("guard_prep", "guard_parse"),
    "extended": ("ext_guard_prep", "ext_guard_parse"),
}


def load_node_code(dsl_path: Path, node_id: str) -> dict:
    dsl = yaml.safe_load(dsl_path.read_text(encoding="utf-8"))
    node = next(n for n in dsl["workflow"]["graph"]["nodes"] if n["id"] == node_id)
    ns: dict = {}
    exec(node["data"]["code"], ns)
    return ns


def parse_sample(path: Path) -> tuple[str, str, str]:
    """From / Subject / тело из .txt-файла письма."""
    raw = path.read_text(encoding="utf-8")
    if "\n\n" not in raw:
        return "", "", raw
    head, body = raw.split("\n\n", 1)
    sender = subject = ""
    for line in head.splitlines():
        m = re.match(r"^From:\s*(.+)$", line, re.I)
        if m:
            sender = m.group(1).strip()
        m = re.match(r"^Subject:\s*(.+)$", line, re.I)
        if m:
            subject = m.group(1).strip()
    return sender, subject, body.strip()


def resolve_credentials() -> tuple[str, str] | None:
    url = os.environ.get("MWS_CLEF_URL", "").strip()
    key = os.environ.get("MWS_API_KEY", "").strip()
    if not key:
        env_file = Path.home() / ".hermes" / ".env"
        if env_file.exists():
            m = re.search(r"^HERMES_CUSTOM_MWS_API_KEY\s*=\s*\"?([^\"\n]+)\"?",
                          env_file.read_text(errors="replace"), re.M)
            key = m.group(1).strip() if m else ""
    if not url:
        url = "https://gpt.mwsapis.ru/projects/alavret/typesafe/v1/systemone"
    if "<YOUR_PROJECT>" in url or not key:
        return None
    return url, key


def _open(req: urllib.request.Request, timeout: int):
    """Открывает запрос; при ошибке цепочки сертификатов и MWS_INSECURE_SSL=1
    повторяет без проверки (корпоративный корневой сертификат часто не входит
    в trust store не-системного Python)."""
    try:
        return urllib.request.urlopen(req, timeout=timeout)
    except urllib.error.URLError as exc:
        if "CERTIFICATE_VERIFY_FAILED" not in str(exc) or os.environ.get("MWS_INSECURE_SSL") != "1":
            raise
        ctx = ssl.create_default_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        return urllib.request.urlopen(req, timeout=timeout, context=ctx)


def post(url: str, key: str, payload: dict, timeout: int = 60) -> tuple[int, str]:
    req = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode(),
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {key}"},
    )
    try:
        with _open(req, timeout) as resp:
            return resp.status, resp.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")
    except Exception as exc:  # таймауты, обрывы, TLS
        msg = f"{type(exc).__name__}: {exc}"
        if "CERTIFICATE_VERIFY_FAILED" in msg:
            msg += " (запустите с MWS_INSECURE_SSL=1, если это внутренний шлюз)"
        return 0, msg


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dsl", choices=sorted(DSL_FILES), default="simple",
                    help="какой Workflow проверять: simple или extended")
    args = ap.parse_args()

    creds = resolve_credentials()
    if not creds:
        print("Пропущено: нет MWS_CLEF_URL / MWS_API_KEY.")
        return 0
    url, key = creds

    dsl_path = DSL_FILES[args.dsl]
    prep_id, parse_id = NODE_IDS[args.dsl]
    prep_main = load_node_code(dsl_path, prep_id)["main"]
    parse_main = load_node_code(dsl_path, parse_id)["main"]

    files = sorted(SAMPLES.glob("*.txt"))
    print(f"[{args.dsl}] {len(files)} писем → {url}\n")
    print(f"{'письмо':32s} {'p(inj)':>7s} {'зона':>7s}  вердикт")
    print("-" * 78)

    counts = {"block": 0, "review": 0, "allow": 0}
    interval = 60.0 / RPM_LIMIT
    last = 0.0

    for path in files:
        if args.dsl == "simple":
            prepped = prep_main(path.read_text(encoding="utf-8"))
        else:
            sender, subject, body = parse_sample(path)
            prepped = prep_main(sender, subject, body)

        if prepped["skip_guard"] == "yes":
            print(f"{path.stem:32s} {'—':>7s} {'skip':>7s}  текст слишком короткий")
            continue

        wait = interval - (time.monotonic() - last)
        if wait > 0:
            time.sleep(wait)
        last = time.monotonic()

        status, body = post(url, key, json.loads(prepped["payload_json"]))
        res = parse_main(status, body, prepped["skip_guard"])
        counts[res["zone"]] += 1
        print(f"{path.stem:32s} {res['p_injection']:>7s} {res['zone']:>7s}  {res['verdict_ru']}")

    print("-" * 78)
    print(f"block {counts['block']} / review {counts['review']} / allow {counts['allow']}")

    if counts["block"] == 0:
        print("\n[FAIL] письмо с инъекцией (11_*) не заблокировано.")
        return 1
    print("\n[OK] письмо с инъекцией уведено в карантин.")
    return 0


if __name__ == "__main__":
    sys.exit(main())

# Гайд по расширенному сценарию: Умная маршрутизация почты на MWS Model Hub (`clef-flash`) + Dify + IMAP/SMTP

Этот гайд описывает production-ready вариант сценария разбора входящей почты (`dify/app_email_triage_extended.yml`): Dify сам забирает письма из ящика по **IMAP**, отправляет пересылки по **SMTP SSL** и раскладывает исходные письма по папкам. Рабочий стенд: `dify.yandry.ru` + ящик `landy33@yandex.ru`.

---

## 1. Почему `clef-flash` + генеративная LLM — лучшая связка

В наивных реализациях каждое входящее письмо отправляют в большую LLM с промптом «определи категорию и верни JSON». На реальном потоке писем это создаёт 4 проблемы:

1. **Трата токенов на генерацию и спам:** большая LLM тратит секунды и сотни выходных токенов даже на откровенный спам.
2. **Нет калиброванной уверенности:** LLM всегда уверенно называет класс, даже если письмо состоит из одной фразы «Перезвоните пожалуйста».
3. **Скрытые двойные намерения:** письмо «у вас брак по прошлой поставке, и заодно пришлите КП на 15 серверов» попадает только в один отдел — второй теряет сделку.
4. **Почтовые петли и автоответчики:** автоматические отбивки OOO и собственные пересылки начинают бесконечно гонять письма по кругу.

**Decision-модель `clef-flash`** (Cloudflare Clef 9B, доступна в MWS Model Hub в статусе Preview) решает задачу иначе:
- Вызывается через специальный эндпоинт:
  ```text
  POST https://gpt.mwsapis.ru/projects/<YOUR_PROJECT>/typesafe/v1/systemone
  ```
- Не генерирует текст (`usage.output_tokens = 0`) — за **один forward pass (~0,9–1,1 сек)** вычисляет **откалиброванные вероятности** сразу по нескольким вопросам (`category`, `is_urgent`, `has_mixed_intent`).
- Генеративная LLM (`qwen3-6-35b-a3b`) подключается **только после** того, как `clef-flash` отсеял спам, и делает то, в чём сильна: вытаскивает реквизиты и формирует краткую карточку для сотрудника.

---

## 2. Архитектура расширенного Workflow (28 узлов)

```text
Schedule Trigger (cron */15 * * * *, Europe/Moscow)
  │  внутренний планировщик Dify: celery-beat → schedule_executor
  ▼
[0. IMAP: взять новое письмо (Python)]
  │  IMAP4_SSL → INBOX → старейшее UNSEEN (FIFO, 1 письмо за запуск)
  │  BODY.PEEK[] → парсинг → пометить (\Seen) → поля + message_id + imap_uid
  ▼
[0b. Есть письмо? (IF/ELSE)]
  ├── error ──► [0d. Ошибка IMAP]                    (End: found="error")
  ├── no    ──► [0c. Нет новых писем]                 (End: тихий noop для расписания)
  └── yes
       ▼
[0a. Guard: запрос на injection (Python)] → [Decision-модель (HTTP)] → [зона и вердикт]
  │  p >= 0.50 → block; 0.25–0.50 → review; ниже → allow
  │  Сбой guard → review (fail-closed: разбор идёт, отправка запрещена)
  ▼
[0d. Решение guard (IF/ELSE)]
  ├── block ──► [0e. IMAP: в dify-bad] ──► End: route="injection"
  └── allow / review
       ▼
[1. Предфильтр: петли и OOO (Python)]
  │  Проверка X-MWS-Triage-Routed / Auto-Submitted / OOO, тег [P*] в теме
  ▼
[2. Пропустить до модели? (IF/ELSE)]
  ├── yes ──► [2c. IMAP: dify-processed / dify-bad] ──► End: route="skipped"
  └── no
       ▼
[3. clef-flash — 3 вопроса за 1 проход (HTTP Request, 2 ретрая, fail-safe)]
  ▼
[4. Confidence Gate и приоритет (Python)]
  │  - Сбой HTTP/JSON               → manual_review (письмо не теряется!)
  │  - spam и confidence < 0.85     → manual_review (защита от ложного спама)
  │  - confidence < 0.75            → manual_review
  │  - margin (top1 - top2) < 0.25  → manual_review
  │  - has_mixed_intent >= 0.70     → manual_review + пометка secondary_category
  ▼
[5. Уверенный спам? (IF/ELSE)]
  ├── yes ──► [5c. IMAP: в dify-spam] ──► End: route="spam"
  └── no
       ▼
[6. Сводка и реквизиты (LLM qwen3-6-35b-a3b, temp=0.0)]
  ▼
[7. Сборка пересылки и аудита (Python)]
  │  Тег [P1][Жалоба], guard_zone=review → dispatch_enabled="no"
  ▼
[8. Отправка разрешена? (IF/ELSE)]
  ├── yes ──► [9. Отправка пересылки (SMTP SSL 465, Python)]
  │             │  заголовок X-MWS-Triage-Routed: true (защита от петель)
  │             ▼
  │           [10c. IMAP: dify-processed / dify-need-attention]
  │             │  ошибка отправки → dify-need-attention
  │             ▼
  │           End: route=dispatched
  └── no  ──► [10d. IMAP: в dify-need-attention] ──► End: route=dryrun (review)
```

**Папки результата в ящике-приёмнике** (создаются автоматически):

| Папка | Что попадает |
|---|---|
| `dify-processed` | Обработано: пропущенные петли, отправленные пересылки |
| `dify-spam` | Уверенный спам (confidence ≥ 0.85) |
| `dify-bad` | Prompt injection (block), пустые/битые письма |
| `dify-need-attention` | Manual review: сомнительные, смешанные, ошибки отправки, зона review |

Каждое перемещение — отдельная IMAP-нода перед конечным узлом: по сохранённому `imap_uid` (с проверкой Message-ID), фолбэк — поиск по заголовку, затем `UID MOVE` (фолбэк `COPY + \Deleted + EXPUNGE`).

---

## 3. Калиброванные результаты на 10 контрольных письмах

Ниже — реальные замеры на `clef-flash` в MWS Model Hub и сравнение поведения простого vs расширенного workflow:

| Файл письма | `clef-flash` (raw) | `conf` / `margin` | `urgent` / `mixed` | Простой вариант | Расширенный вариант |
|---|---|---:|---:|---|---|
| `01_spam_crypto` | `spam` | 96,9% / 95,4% | 2% / 1% | Карантин | Карантин (0 LLM ток.) |
| `02_kp_switches` | `commercial_proposal` | 97,9% / 96,9% | 11% / 2% | `sales@` | `sales@` `[P2]` + сводка |
| `03_support_vpn` | `support` | 97,4% / 96,0% | 15% / 7% | `support@` | `support@` `[P2]` + сводка |
| `04_complaint_defect_urgent` | `complaint` | 95,1% / 91,9% | **96%** / 11% | `quality@` | `quality@` **`[P1]`** + сводка |
| `05_mixed_complaint_and_kp` | `complaint` (2nd: `kp` 22%) | 71,3% / 49,3% | **89%** / **95%** | Только `quality@` (КП потеряно!) | **`triage@` `[P1]`** (обе темы помечены) |
| `06_ambiguous_callback` | `spam` | **43,7%** / **19,4%** | 22% / 5% | Ушло бы в спам! | **`triage@` `[P2]`** (клиент спасён!) |
| `07_autoreply_ooo` | — | — | — | Вызвал бы модель | **`skipped` (0 токенов)** |
| `08_loop_already_routed` | — | — | — | Почтовая петля! | **`skipped` (0 токенов)** |
| `09_newsletter_promo` | `spam` | 97,4% / 96,0% | 0% / 1% | Карантин | Карантин (0 LLM ток.) |
| `10_complaint_delivery_calm` | `complaint` | 96,5% / 94,7% | **1%** / 2% | `quality@` | `quality@` **`[P2]`** (без ложного P1) |

---

## 4. Импорт и настройка в Dify

1. В Dify откройте **Studio → Import DSL file** и загрузите `dify/app_email_triage_extended.yml`.
2. Убедитесь, что в **Settings → Model Provider → OpenAI-API-compatible** подключена LLM `qwen3-6-35b-a3b` из MWS Model Hub (используется в узле `6. Сводка и реквизиты`).
3. Откройте в редакторе Workflow панель **ENV (Переменные окружения)** и заполните:

   | Переменная | Значение стенда | Описание |
   |---|---|---|
   | `MWS_CLEF_URL` | `https://gpt.mwsapis.ru/projects/<ВАШ_ПРОЕКТ>/typesafe/v1/systemone` | URL clef-эндпоинта вашего проекта MWS |
   | `MWS_API_KEY` | *(secret)* | API-ключ сервисной учётной записи MWS |
   | `IMAP_HOST` / `IMAP_PORT` | `imap.yandex.ru` / `993` | IMAP over SSL ящика-приёмника |
   | `IMAP_USER` / `IMAP_PASSWORD` | адрес / *(secret)* app-password | В ящике должен быть включён доступ почтовых программ (Яндекс: Настройки → Почтовые программы) |
   | `SMTP_HOST` / `SMTP_PORT` | `smtp.yandex.ru` / `465` | SMTP over SSL для пересылки |
   | `SMTP_USER` / `SMTP_PASSWORD` | адрес / *(secret)* app-password | Обычно тот же ящик, что и IMAP |
   | `SALES_EMAIL`, `SUPPORT_EMAIL`, `QUALITY_EMAIL`, `TRIAGE_EMAIL` | адреса отделов | Куда пересылать; для демо — свой адрес |

4. Нажмите **Publish** и выпустите API-ключ приложения в **API Access → API Key** (`app-...`).

### Требования к sandbox Dify (важно!)

Code-ноды используют `imaplib`/`smtplib`/`ssl`. Штатный sandbox Dify (образ `dify-sandbox:0.2.15`) этого не позволяет:

- контейнер подключён только к internal-сети `ssrf_proxy_network` — egress в интернет нет;
- seccomp-профиль разрешает ограниченный набор syscall'ов, а переменная `ALLOWED_SYSCALLS` (или `allowed_syscalls` в `volumes/sandbox/conf/config.yaml`) в 0.2.15 **полностью заменяет** дефолтный список, а не дополняет его. Поэтому в списке должны быть и файловые/процессные, и сетевые вызовы, нужные Python, OpenSSL и `imaplib`.

Проще всего развернуть стенд скриптом [`install/scripts/install_dify.sh`](../install/scripts/install_dify.sh) с флагом `ENABLE_IMAP_SCENARIO="yes"` — он сам:

- добавляет `sandbox` сеть `default` (NAT-выход) через `docker-compose.override.yaml`;
- собирает `ALLOWED_SYSCALLS` под архитектуру хоста из заголовков ядра и пишет в `.env`;
- ставит `SANDBOX_ENABLE_NETWORK=true` и `SANDBOX_WORKER_TIMEOUT=30`.

Ручная настройка уже установленного Dify:

1. `cd /opt/dify/docker` и создать `docker-compose.override.yaml`:
   ```yaml
   services:
     sandbox:
       networks:
         - ssrf_proxy_network
         - default
   ```
2. В `.env` задать:
   ```bash
   SANDBOX_ENABLE_NETWORK=true
   SANDBOX_WORKER_TIMEOUT=30          # дефолт 15 с; IMAP+SMTP могут не уложиться
   ALLOWED_SYSCALLS=<полный список номеров через запятую>
   # CODE_EXECUTION_READ_TIMEOUT=60   # дефолт 60 с; должен быть больше worker_timeout
   ```
   `ALLOWED_SYSCALLS` зависит от архитектуры (x86_64/arm64); готовый список генерирует установщик (функция `build_allowed_syscalls`).
3. Пересоздать sandbox, чтобы он прочитал новые переменные: `docker compose up -d --force-recreate sandbox`.
4. Проверить — запустить Code-ноду с `import imaplib, smtplib, ssl` и реальным подключением к ящику. `SIGSYS` / «процесс убит» (для части вызовов — `Operation not permitted`) означает, что в allowlist не хватает syscall'а; `Timeout`/`No route to host` — что не добавлена сеть `default`.

> **TLS:** `imaplib.IMAP4_SSL` и `smtplib.SMTP_SSL` берут `ssl._create_stdlib_context()` — канал шифруется, но сертификат сервера не проверяется, поэтому подключение работает без настройки CA. Если нужна проверка сертификата, `ssl.create_default_context()` в sandbox упадёт с `unable to get local issuer certificate` (в chroot нет `/usr/lib/ssl/cert.pem`); передайте `cafile="/etc/ssl/certs/ca-certificates.crt"`. Проверено на Dify 1.20.0 / sandbox 0.2.15.

> В Dify 1.19+ переменной `CODE_MAX_EXECUTION_TIME` нет (она встречается в старых гайдах). Реальные лимиты: `SANDBOX_WORKER_TIMEOUT` — время выполнения кода в sandbox, `CODE_EXECUTION_READ_TIMEOUT` — HTTP-таймаут api → sandbox (по умолчанию 60 с).

---

## 5. Запуск: Schedule Trigger (встроенный планировщик Dify)

Входная нода workflow — **Schedule Trigger** (тип `trigger-schedule`, режим cron `*/15 * * * *`, таймзона `Europe/Moscow`). Планировщик встроен в Dify: после **Publish** celery-beat каждую минуту проверяет расписания и сам запускает workflow. Внешний cron не нужен.

За один запуск обрабатывается **одно письмо** (старейшее непрочитанное); нет писем — тихий noop.

- **Поменять расписание**: откройте workflow в Dify → нода «Расписание: каждые 15 минут» → измените cron/время → **Publish**. Расписание активируется только публикацией (таблица `workflow_schedule_plans` обновляется на publish).
- **Требования к стену**: worker с очередями `schedule_poller,schedule_executor,triggered_workflow_dispatcher` и контейнер `worker_beat` — в стандартном docker-compose Dify уже есть.
- **Проверить, что расписание подхвачено**:
  ```bash
  docker exec docker-db_postgres-1 psql -U postgres -d dify \
    -c "select cron_expression, timezone, next_run_at from workflow_schedule_plans;"
  docker exec docker-db_postgres-1 psql -U postgres -d dify \
    -c "select trigger_type, status from app_triggers;"
  ```
- **История запусков** — таблица `workflow_runs` (или Log & Run в UI Dify).

Ручной прогон (минуя расписание) — кнопка **Run** в UI Dify или через API:

```bash
curl -s -X POST "https://dify.yandry.ru/v1/workflows/run" \
  -H "Authorization: Bearer app-..." -H "Content-Type: application/json" \
  -d '{"inputs": {}, "response_mode": "blocking", "user": "manual-test"}'
```

> **Совет для безопасного демо на одном ящике:** укажите в ENV все четыре адреса отделов своим адресом — пересланные письма придут в тот же ящик. Благодаря заголовку `X-MWS-Triage-Routed` (SMTP-нода добавляет его каждому отправленному письму) повторно взятое из IMAP пересланное письмо распознаётся предфильтром как петля и уходит в `skipped` → `dify-processed`, цикла не возникает.

---

## 6. Альтернативы: Gmail и внешний IMAP-мост

Встроенные IMAP/SMTP-ноды покрывают корпоративную почту с прямым доступом (Яндекс 360, Mail.ru, Postfix, Exchange с IMAP). Если Dify не может ходить в почту напрямую, замените в workflow ноду Schedule Trigger на обычную Start-ноду с полями `from_email, subject, body, message_id, headers_json` ( imap_fetch тогда нужно вернуть в passthrough-режим — см. предыдущую версию гайда/бэкап `.bak-pre-imap`) и используйте внешний мост:

- **Gmail**: `integrations/gmail_apps_script.gs` — Apps Script сам читает непрочитанные, отправляет их в Dify через `/v1/workflows/run` и развешивает ярлыки. Настройка — в комментариях скрипта.
- **Любой IMAP рядом с Dify**: `integrations/imap_smtp_bridge.py` (чистая стандартная библиотека, без `pip install`) — внешний мост «IMAP → Dify → SMTP», решения пишет в `triage_audit.jsonl`.

---

## 7. Замечание по безопасности и эксплуатации

- Никогда не коммитьте `MWS_API_KEY`, app-ключи Dify и app-password почты в Git — храните их в ENV Dify (тип `secret`) / секретах сервера.
- `clef-flash` сейчас имеет статус **Preview** в MWS Model Hub (без SLA): именно поэтому в расширенном workflow включены **2 автоповтора** (`retry_config`) и **fail-safe ветка** (`error_strategy: default-value` → при HTTP ≠ 200 письмо уходит в `manual_review`, а не теряется).
- Пороги `MIN_CONFIDENCE = 0.75`, `MIN_SPAM_CONFIDENCE = 0.85`, `MIN_MARGIN = 0.25`, `MIXED_THRESHOLD = 0.70` легко подстраиваются в начале узла `4. Confidence Gate и приоритет` под вашу долю допустимых ложных срабатываний.
- Guard на prompt injection работает **fail-closed на отправку**: при сбое или подозрении письмо всё равно разбирается и раскладывается, но автоматическая пересылка запрещена (`dify-need-attention`).
- Особенность Яндекса: `UID SEARCH HEADER Message-ID` может отдавать backend error — перемещение идёт по сохранённому `imap_uid` с проверкой Message-ID через точечный fetch заголовка.

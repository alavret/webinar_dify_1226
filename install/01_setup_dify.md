# 01. Установка Dify в Docker + публикация через nginx и Let's Encrypt

Гайд по развёртыванию [Dify](https://docs.dify.ai) — платформы для построения LLM-приложений (чат-боты, агенты, workflows, RAG) — **в Docker** на Ubuntu 24.04, с публикацией наружу по домену через **nginx + сертификат Let's Encrypt**.

Гайд подготовлен по мотивам серии гайдов для LiteLLM (см. [`../litellm/`](../litellm/), прежде всего [`../litellm/docker_01_setup_litellm.md`](../litellm/docker_01_setup_litellm.md) и [`../litellm/docker_05_nginx.md`](../litellm/docker_05_nginx.md)), но использует «родные» механизмы Dify: в её docker-compose уже входят nginx и certbot, отдельный nginx-контейнер не нужен.

Схема:

```text
Браузер / клиенты
    →  https://dify.mydomain.ru            (nginx-контейнер Dify, :443, TLS Let's Encrypt)
    →  api:5001 / web:3000 / ...         (контейнеры Dify, внутренняя Docker-сеть)
```

После выполнения инструкции:

- веб-интерфейс Dify доступен по `https://dify.mydomain.ru`
- сертификат выпускается и продлевается автоматически (certbot-контейнер + cron)
- вход в консоль: e-mail `admin@mydomain.ru` (создаётся в разделе 9)

Проверено на: Ubuntu 26.04 LTS, Docker Engine 29.10.1, Docker Compose v2.35+ (обязателен — см. ниже), Dify 1.20.0 (клон репозитория `langgenius/dify`, ветка `main`, декабрь 2026).

> **Автоматическая установка.** Вместо ручного прохождения этого гайда можно запустить скрипт [`scripts/install_dify.sh`](scripts/install_dify.sh): он ставит Docker, полностью очищает предыдущую установку, разворачивает все контейнеры, выпускает сертификат (Let's Encrypt для DNS-имени, самоподписанный для IP или HTTP без сертификата), включает HTTPS, создаёт администратора и настраивает автопродление. Данные (DNS-имя или IP, логин, пароль) задаются переменными в начале скрипта. Дополнительно флаг `ENABLE_IMAP_SCENARIO="yes"` готовит sandbox Dify к сценарию разбора почты по IMAP/SMTP (см. конец раздела 1). Гайд ниже описывает те же шаги вручную и нужен для понимания и диагностики.

---

## 1. Что понадобится

- сервер Ubuntu 24.04, ресурсы зависят от состава установки:

  | Состав | vCPU | RAM | Диск |
  |---|---|---|---|
  | только Dify | 4 | 8 GB | ~20 GB |
  | Dify + Firecrawl (см. [`02-firecrawl.md`](02-firecrawl.md)) | 4 | 16 GB (в 2 раза больше) | ~30 GB |

- домен `dify.mydomain.ru` с A-записью на внешний IP сервера
- **открытые наружу (inbound) TCP-порты `80` и `443`** — без них установка не завершится:
  - `443` — работа самого Dify (HTTPS);
  - `80` — выпуск и продление сертификата Let's Encrypt (HTTP-01 challenge: certbot отвечает на запрос с серверов Let's Encrypt по адресу `/.well-known/acme-challenge/...`).

  Порты должны быть открыты на всех уровнях: фаервол облака/провайдера (правила безопасности сети — обычно главное препятствие), фаервол ОС (ufw/iptables), и Docker не должен занимать 80/443 другим сервисом. Если порт 80 закрыт — выпуск сертификата молча истощит лимиты Let's Encrypt (5 неудач на домен в час), и скрипт установки упадёт на этом шаге.

  Проверка снаружи (не с самой VM — изнутри порт может выглядеть открытым):

  ```bash
  curl -sI http://dify.mydomain.ru/ | head -1     # 307/200 — порт 80 доступен
  curl -skI https://dify.mydomain.ru/ | head -1   # после включения HTTPS — 200
  ```

Проверка DNS с машины, откуда будете ходить:

```bash
dig +short dify.mydomain.ru
# должен вернуться внешний IP сервера
```

### Вариант без DNS-имени: подключение по IP

Если домена/A-записи нет и подключаться планируется по адресу `http(s)://<IP>`, инструкция меняется только в части сертификата. **Let's Encrypt не выпускает обычные сертификаты для голых IP-адресов** (только экспериментальные короткоживующие ~6 дней, требующие продления каждые ~5 дней — с недельным cron непрактично). Два варианта:

| | Вариант A: HTTP | Вариант B: самоподписанный сертификат (рекомендуется из двух) |
|---|---|---|
| Адрес | `http://<IP>` | `https://<IP>` |
| Шифрование | нет — пароли/токены ходят открытым текстом | есть, но сертификат не доверенный: браузер предупреждает, нужно подтвердить исключение; API-клиенты — `curl -k` / `verify=False` |
| Порт 443 | не нужен снаружи; на хосте должен быть свободен (compose публикует его всегда) | нужен |
| Для чего | быстрые тесты, закрытые сети | тесты/внутренние среды, где домен завести нельзя |

Что меняется в `.env` относительно основного пути (раздел 4):

| Параметр | Вариант A (HTTP) | Вариант B (самоподписанный) |
|---|---|---|
| `CONSOLE_*_URL`, `APP_*_URL`, `SERVICE_API_URL` | `http://<IP>` | `https://<IP>` |
| `COMPOSE_PROFILES` | без `certbot` | без `certbot` |
| `NGINX_HTTPS_ENABLED` | `false` | `true` — после генерации сертификата |
| `NGINX_SSL_CERT_FILENAME` / `..._KEY_FILENAME` | — | `fullchain.pem` / `privkey.pem` |
| `CERTBOT_DOMAIN` | — | `<IP>` — **используется только как путь**, по которому nginx ищет сертификат (`/etc/letsencrypt/live/$CERTBOT_DOMAIN/...`); certbot-контейнер не запускается |
| `NGINX_ENABLE_CERTBOT_CHALLENGE` | — | `false` |
| `CERTBOT_EMAIL` | — | — |

Генерация самоподписанного сертификата (вариант B) — nginx Dify ищет файлы в `volumes/certbot/conf/live/<домен>/`, кладём туда же:

```bash
cd /opt/dify/docker
CERT_DIR="volumes/certbot/conf/live/<IP>"
mkdir -p "$CERT_DIR"
openssl req -x509 -newkey rsa:2048 -sha256 -days 3650 -nodes \
  -keyout "$CERT_DIR/privkey.pem" -out "$CERT_DIR/fullchain.pem" \
  -subj "/CN=<IP>" -addext "subjectAltName=IP:<IP>"
chmod 600 "$CERT_DIR/privkey.pem" "$CERT_DIR/fullchain.pem"
# затем NGINX_HTTPS_ENABLED=true и docker compose up -d (раздел 8)
```

Разделы 6 (выпуск LE), 10 (автопродление) в обоих вариантах пропускаются; сертификат из варианта B живёт 10 лет и не требует продления. Шаги 5, 8, 9 (запуск, HTTPS-проверка, админ) — без изменений, но URL начинается с `https://<IP>` (вариант B) или `http://<IP>` (вариант A), а проверках curl добавьте `-k` (вариант B).

**Скрипт**: `scripts/install_dify.sh` делает всё сам — задайте `DIFY_HOST="<IP>"` и `SELF_SIGNED_CERT="yes"` (вариант B) или `SELF_SIGNED_CERT=""` (вариант A).

> **Предупреждение.** Самоподписанный сертификат защищает от пассивного прослушивания, но не подтверждает подлинность сервера (кто угодно может подсунуть свой). Для рабочих окружений используйте DNS-имя + Let's Encrypt по основному пути гайда.

### Опция: подготовка Dify к сценарию «разбор почты по IMAP/SMTP»

Для демо [`dify-email-triage`](../dify-email-triage/) (сценарий 3) Code-нодам Dify нужно открывать TCP к IMAP/SMTP-серверу. Штатный sandbox Dify изолирован: он подключён только к internal-сети `ssrf_proxy_network` (без выхода наружу) и ограничивает системные вызовы через seccomp. Поэтому «из коробки» `imaplib`/`smtplib` в Code-ноде не работают.

В скрипте установки это включает переменная:

```bash
ENABLE_IMAP_SCENARIO="yes"   # по умолчанию "no"
```

Что меняет скрипт при `yes`:

- создаёт `docker-compose.override.yaml`, который добавляет контейнеру `sandbox` сеть `default` — NAT-выход в интернет (штатная internal-сеть `ssrf_proxy_network` остаётся);
- собирает `ALLOWED_SYSCALLS` под архитектуру хоста из заголовков ядра (`linux-libc-dev`) и пишет список в `.env`. Важно: sandbox 0.2.15 трактует этот список как **полную замену** дефолтному, а не дополнение, поэтому в нём и файловые, и сетевые, и процессные вызовы;
- ставит `SANDBOX_ENABLE_NETWORK=true` и `SANDBOX_WORKER_TIMEOUT=30` (дефолт 15 с: логин IMAP + выборка писем + отправка через SMTP могут не уложиться).

Ручной эквивалент для уже установленного Dify:

```bash
cd /opt/dify/docker

cat > docker-compose.override.yaml <<'YAML'
services:
  sandbox:
    networks:
      - ssrf_proxy_network
      - default
YAML

# в .env:
#   SANDBOX_ENABLE_NETWORK=true
#   SANDBOX_WORKER_TIMEOUT=30
#   ALLOWED_SYSCALLS=<полный список номеров через запятую>
docker compose up -d --force-recreate sandbox
```

`ALLOWED_SYSCALLS` зависит от архитектуры (x86_64/arm64) — готовый список генерирует установщик (функция `build_allowed_syscalls`), проще всего развернуть стенд сразу с `ENABLE_IMAP_SCENARIO="yes"`. Проверка — запустить в Dify Code-ноду с `import imaplib, smtplib, ssl` и реальным подключением к ящику: ошибка вида `SIGSYS` / «процесс убит» (для части вызовов — `Operation not permitted`) означает, что в allowlist не хватает syscall'а.

> **Особенность TLS в sandbox.** `imaplib.IMAP4_SSL` и `smtplib.SMTP_SSL` используют `ssl._create_stdlib_context()`, т.е. шифруют канал, но **не проверяют сертификат сервера**, и работают без доустановки CA. Если в коде нужна именно проверка сертификата (`ssl.create_default_context()`), в chroot sandbox нет пути OpenSSL по умолчанию (`/usr/lib/ssl/cert.pem`), поэтому передайте файл явно: `ssl.create_default_context(cafile="/etc/ssl/certs/ca-certificates.crt")`. Проверено на Dify 1.20.0 / sandbox 0.2.15.

> Опция расширяет сетевые возможности sandbox: код приложений получает прямой выход в интернет. Включайте её только на стенде, где это действительно нужно. Подробности сценария — в [`dify-email-triage/GUIDE_EXTENDED.md`](../dify-email-triage/GUIDE_EXTENDED.md), раздел 4.

> **Важно про версию Docker Compose.** Актуальный Dify требует **Compose v2.35.0+**: значения из корневого `.env` должны перекрывать дефолты из `envs/*.defaults` (это фича интерполяции env-файлов новых версий Compose). Проверьте после установки: `docker compose version`.

---

## 2. Установка Docker

Если Docker уже установлен — проверьте `docker version` и `docker compose version` и переходите к разделу 3.

Ставим из официального репозитория Docker (не из `docker.io` Ubuntu — там старые версии):

```bash
# удалить старые пакеты, если были
sudo apt remove -y docker docker-engine docker.io containerd runc 2>/dev/null || true

# зависимости и GPG-ключ
sudo apt update
sudo apt install -y ca-certificates curl gnupg git
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg

# репозиторий
echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
  $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

# движок + CLI + compose-плагин
sudo apt update
sudo apt install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
sudo systemctl enable --now docker

# работа без sudo
sudo usermod -aG docker $USER
# перелогиньтесь или выполните newgrp docker, затем:
docker run --rm hello-world && docker compose version
```

---

## 3. Клонирование Dify

Официальный способ self-host установки — клонировать репозиторий и запускать compose из каталога `docker/`:

```bash
sudo mkdir -p /opt/dify
sudo chown $USER:$USER /opt/dify /opt    # /opt тоже нужен для записи, либо клонируйте под sudo
cd /opt
git clone --depth 1 https://github.com/langgenius/dify.git dify
cd dify/docker
```

Что лежит в `/opt/dify/docker` (важное):

| Путь | Назначение |
|---|---|
| `docker-compose.yaml` | описание всего стека (~17 контейнеров) |
| `.env.example` | минимальный шаблон корневого `.env` |
| `envs/` | дефолты и опциональные override-файлы по сервисам (`*/…*.defaults` + `…*.env`) |
| `nginx/` | шаблоны конфига nginx (генерируются при старте контейнера) |
| `certbot/` | скрипт выпуска/продления сертификата (`update-cert.sh`) |
| `volumes/` | данные (БД, weaviate, redis, сертификаты) |

---

## 4. Файл `.env` — секреты и домен

```bash
cd /opt/dify/docker
cp .env.example .env
openssl rand -hex 32   # повторите для каждого секрета отдельно
```

Отредактируйте `.env`:

```bash
nano .env
```

Итоговое содержимое (секреты сгенерируйте свои):

```bash
# Профили compose: БД, векторное хранилище, websocket-сервис и certbot.
# certbot добавлен к дефолтному списку — иначе контейнер certbot не стартует.
COMPOSE_PROFILES=weaviate,postgresql,collaboration,certbot

# ==== Секреты (сгенерировать: openssl rand -hex 32) ====
DIFY_AGENT_LOCAL_SANDBOX_AUTH_TOKEN=<openssl rand -hex 32>
PLUGIN_DAEMON_KEY=<openssl rand -hex 32>
PLUGIN_DIFY_INNER_API_KEY=<openssl rand -hex 32>
DB_PASSWORD=<openssl rand -hex 16>
REDIS_PASSWORD=<openssl rand -hex 16>

# ==== Публичные URL (без слэша на конце, без /console/api) ====
CONSOLE_API_URL=https://dify.mydomain.ru
CONSOLE_WEB_URL=https://dify.mydomain.ru
APP_API_URL=https://dify.mydomain.ru
APP_WEB_URL=https://dify.mydomain.ru
SERVICE_API_URL=https://dify.mydomain.ru

# ==== nginx / TLS (Let's Encrypt через встроенный certbot) ====
NGINX_SERVER_NAME=dify.mydomain.ru
NGINX_SSL_CERT_FILENAME=fullchain.pem
NGINX_SSL_CERT_KEY_FILENAME=privkey.pem
NGINX_ENABLE_CERTBOT_CHALLENGE=true
CERTBOT_DOMAIN=dify.mydomain.ru
CERTBOT_EMAIL=admin@mydomain.ru
```

Пояснения:

| Переменная | Зачем |
|---|---|
| `COMPOSE_PROFILES=…,certbot` | какие наборы сервисов запускать; `certbot` добавляет контейнер certbot |
| `DIFY_AGENT_LOCAL_SANDBOX_AUTH_TOKEN` | общий секрет Agent-бэкенда и его sandbox (обязателен) |
| `PLUGIN_DAEMON_KEY`, `PLUGIN_DIFY_INNER_API_KEY` | межсервисная аутентификация plugin daemon ↔ api/worker; **обязательно разные значения** |
| `DB_PASSWORD`, `REDIS_PASSWORD` | пароли PostgreSQL и Redis (дефолтные `difyai123456` менять обязательно — сервер публичный) |
| `CONSOLE_API_URL` и др. | публичные адреса, которые Dify подставляет в ссылки/редиректы; пустые значения означают «текущий origin» |
| `NGINX_SSL_CERT_FILENAME=fullchain.pem` / `…KEY…=privkey.pem` | имена файлов, которые создаёт certbot (дефолтные `dify.crt/dify.key` — для ручных сертификатов) |
| `NGINX_ENABLE_CERTBOT_CHALLENGE=true` | nginx отдаёт `/.well-known/acme-challenge/` из webroot — нужно для выпуска и продления |
| `CERTBOT_DOMAIN`, `CERTBOT_EMAIL` | домен сертификата и e-mail для уведомлений Let's Encrypt |

Права:

```bash
chmod 600 .env
```

> **Не задавайте `NGINX_HTTPS_ENABLED=true` сейчас** — сначала нужно выпустить сертификат, иначе nginx не стартует (сертификата ещё нет). Включим в разделе 8.

---

## 5. Первый запуск (HTTP)

```bash
cd /opt/dify/docker
docker compose up -d
```

Первый старт долгий (скачивается ~10 образов, несколько минут). Затем проверьте, что поднялись **все** контейнеры, включая `db_postgres` и `weaviate`:

```bash
docker compose ps -a
```

Ожидаемо: 17 контейнеров `Up` (у `api`, `db_postgres`, `redis`, `sandbox` — постепенно `healthy`), `init_permissions` — `Exited (0)` (это нормально, разовая задача).

> **Если `db_postgres`/`weaviate` не стартовали** (видно по `plugin_daemon` в статусе `Restarting` и ошибке `lookup db_postgres … server misbehaving` в логах) — профили из `.env` не применились. Запустите их явно, а в `.env` оставьте `certbot` в `COMPOSE_PROFILES`:
>
> ```bash
> docker compose up -d db_postgres weaviate
> docker compose up -d      # пересоздать зависимые
> ```

Проверка HTTP (пока без TLS):

```bash
curl -sS -o /dev/null -w "%{http_code}\n" http://127.0.0.1/
# 307 — редирект на /install, это норма
```

---

## 6. Выпуск сертификата Let's Encrypt

Контейнер certbot уже запущен (профиль `certbot`). В нём скрипт `/update-cert.sh`, который сам решает: выпуска ещё нет — выпустить, есть — продлить (webroot через `/.well-known/acme-challenge/`, который nginx отдаёт благодаря `NGINX_ENABLE_CERTBOT_CHALLENGE=true`):

```bash
cd /opt/dify/docker
docker compose exec -T certbot /bin/sh /update-cert.sh
```

Успешный выпуск заканчивается `Certificate operation successful`, сертификат живёт 90 дней и лежит на хосте в `volumes/certbot/live/dify.mydomain.ru/`.

Если certbot ругается на DNS — A-запись ещё не разошлась или указывает не на этот сервер (`dig +short dify.mydomain.ru`).

---

## 7. (Справочно) Как устроен HTTPS в Dify

Чтобы не удивляться механике:

- nginx-контейнер Dify при старте прогоняет шаблоны из `nginx/*.template` через `envsubst` и собирает конфиг: один `server`-блок слушает и `:80`, и `:443 ssl` (если `NGINX_HTTPS_ENABLED=true`).
- Секция 443 подставляется из `nginx/https.conf.template`, пути к сертификатам — из `NGINX_SSL_CERT_FILENAME` / `NGINX_SSL_CERT_KEY_FILENAME`; entrypoint сначала ищет файлы в `/etc/letsencrypt/live/<CERTBOT_DOMAIN>/` (том certbot), потом в `nginx/ssl/`.
- Порт 80 **не редиректит** на HTTPS (особенность штатного шаблона): приложение отвечает и по HTTP, и по HTTPS. Порт 80 закрывать нельзя — по нему certbot продлевает сертификат.

---

## 8. Включение HTTPS

Добавьте в `.env` (в самый конец):

```bash
echo "
# ==== HTTPS: включается ПОСЛЕ выпуска сертификата (раздел 6) ====
NGINX_HTTPS_ENABLED=true" >> /opt/dify/docker/.env
```

И пересоздайте только nginx:

```bash
cd /opt/dify/docker
docker compose up -d --no-deps --force-recreate nginx
docker compose exec -T nginx nginx -t     # конфиг должен быть валиден
```

Проверка с сервера и снаружи:

```bash
curl -sS -o /dev/null -w "%{http_code}\n" https://dify.mydomain.ru/signin
# 200 — всё работает
```

---

## 9. Создание администратора

Откройте `https://dify.mydomain.ru` — вас перебросит на страницу первичной установки (`/install`): укажите e-mail, имя и пароль. Это и есть владелец-админ.

Либо то же самое через API (например, для автоматизации):

```bash
curl -sS -X POST https://dify.mydomain.ru/console/api/setup \
  -H "Content-Type: application/json" \
  -d '{"email":"admin@mydomain.ru","name":"admin","password":"<ПАРОЛЬ>"}'
# {"result":"success"} и HTTP 201
```

Проверка входа (пароль в API передаётся **base64-кодированным** — так делает веб-морда):

```bash
PASS_B64=$(printf '%s' '<ПАРОЛЬ>' | base64)
curl -sS -X POST https://dify.mydomain.ru/console/api/login \
  -H "Content-Type: application/json" \
  -d "{\"email\":\"admin@mydomain.ru\",\"password\":\"$PASS_B64\"}"
# {"result":"success"} и HTTP 200
```

> **Важно:** вход в Dify выполняется по **e-mail** (не по имени пользователя). Имя `admin` — отображаемое; логин — `admin@mydomain.ru`.

---

## 10. Автопродление сертификата

Сертификат живёт 90 дней. Certbot-контейнер не планирует продление сам — вешаем cron (по аналогии с гайдом [`../litellm/docker_05_nginx.md`](../litellm/docker_05_nginx.md)):

```bash
sudo tee /usr/local/bin/dify-cert-renew.sh > /dev/null <<'EOF'
#!/bin/sh
# Продление сертификата Let's Encrypt для dify.mydomain.ru (Dify, /opt/dify/docker)
cd /opt/dify/docker || exit 1
docker compose up -d certbot || exit 1
docker compose exec -T certbot /bin/sh /update-cert.sh || exit 1
docker compose exec -T nginx nginx -t && docker compose exec -T nginx nginx -s reload
EOF
sudo chmod +x /usr/local/bin/dify-cert-renew.sh

# cron: каждый понедельник в 04:00; certbot продлит только близкие к истечению
(sudo crontab -l 2>/dev/null; echo "0 4 * * 1 /usr/local/bin/dify-cert-renew.sh >> /var/log/dify-cert-renew.log 2>&1") | sudo crontab -

# разовая проверка
sudo /usr/local/bin/dify-cert-renew.sh
```

---

## 11. Обновление Dify (с сохранением ваших данных)

### Что сохраняется при обновлении

Всё, что вы сделали в Dify — приложения, workflow, базы знаний, установленные плагины и их креденшелов, учётные записи, API-ключи — живёт в томах Docker и в `.env`. Обновление заменяет только код и образы контейнеров, эти данные оно не трогает:

| Ваши данные в Dify | Где живут | Сохраняются при обновлении |
|---|---|---|
| Приложения, workflow, чаты, учётные записи, API-ключи | `volumes/db/data` (PostgreSQL) | да |
| Базы знаний: векторный индекс | `volumes/weaviate` | да |
| Базы знаний: загруженные файлы | `volumes/app/storage` | да |
| Установленные плагины и их креденшелов | `volumes/plugin_daemon` | да |
| Сертификаты Let's Encrypt | `volumes/certbot` | да |
| Секреты, URL, `SSRF_PROXY_ALLOW_PRIVATE_DOMAINS` (интеграция Firecrawl/SearXNG) | `.env` | да — файл не отслеживается git, `git pull` его не меняет |

### Процедура обновления

```bash
# 0. Бэкап (раздел 12) — обязательно перед мажорным обновлением
# 1. Текущая версия и release notes (https://github.com/langgenius/dify/releases)
cd /opt/dify && git log -1 --format='%h %d'
# 2. Обновить код и образы
git pull
cd docker
docker compose pull
docker compose up -d          # пересоздаёт контейнеры; тома НЕ трогает
docker image prune -f
# 3. Проверить
docker compose ps             # все Up / healthy
curl -sk https://dify.mydomain.ru/signin -o /dev/null -w '%{http_code}\n'   # 200
```

`docker compose down` без флагов безопасен (тома остаются). **Никогда не выполняйте `docker compose down -v`** — флаг `-v` удаляет тома вместе со всеми вашими данными.

### ⚠️ Скрипт `install_dify.sh` — НЕ способ обновления

`scripts/install_dify.sh` перед установкой полностью сносит предыдущую инсталляцию: `docker compose down -v --remove-orphans`, удаление томов и `/opt/dify`. Это инструмент чистой переустановки «с нуля». Для обновления используйте процедуру выше — иначе приложения, базы знаний, плагины и учётные записи будут удалены.

### Откат на предыдущую версию

Клон неглубокий (`--depth 1`), поэтому тег подтягивается явно:

```bash
cd /opt/dify
git fetch --depth 1 origin tag 1.20.0        # нужная версия
git checkout 1.20.0
cd docker && docker compose pull && docker compose up -d
```

Если откат не помог — восстановите бэкап раздела 12: распаковать архив в `/opt/dify/docker`, затем `docker compose down && docker compose up -d`.

Перед мажорными обновлениями читайте release notes Dify; `.env` при `git pull` не затрагивается (не отслеживается).

### Порядок обновления компонентов решения

Dify, Firecrawl и SearXNG обновляются независимо и в любом порядке — общих данных у них нет. Обновление Dify не сбрасывает интеграцию с Firecrawl/SearXNG: `SSRF_PROXY_ALLOW_PRIVATE_DOMAINS` в `.env` переживает `git pull` и `docker compose up -d`. Порядок «сначала Dify, потом остальное» нужен только если обновление Dify меняет формат данных плагинов (см. release notes).

## 12. Бэкап

Данные живут в `volumes/` и в `.env`:

```bash
sudo tar czf /root/dify-backup-$(date +%F).tar.gz \
  -C /opt/dify/docker .env volumes/certbot volumes/db/data volumes/weaviate volumes/redis/data
```

Полный набор каталогов для «тяжёлого» бэкапа смотрите в `docker compose config --volumes`. Для восстановления достаточно распаковать в `/opt/dify/docker` и `docker compose up -d`.

---

## 13. Типовые поломки

| Симптом | Причина / решение |
|---|---|
| `plugin_daemon` в `Restarting`, в логах `lookup db_postgres … server misbehaving` | не стартовал `db_postgres` (профили). `docker compose up -d db_postgres weaviate`, затем `docker compose up -d`; проверьте `COMPOSE_PROFILES` в `.env` (включая `certbot`) |
| nginx не стартует, в логах про `fullchain.pem` / `BIO_new_file() failed` | включён `NGINX_HTTPS_ENABLED=true` до выпуска сертификата. Сначала раздел 6 (выпуск), потом раздел 8 |
| certbot: `DNS problem` / `connection refused` | A-запись не разошлась/не на этот сервер (`dig +short`), или порт 80 закрыт в облаке/firewall |
| Логин через API: `Invalid encrypted data` | пароль нужно передавать **base64-кодированным** (см. раздел 9) |
| 502 Bad Gateway | смотрите `docker compose logs nginx api web`; обычно падение `api` (проверьте `docker compose ps`) |
| После правки `.env` ничего не изменилось | `docker compose up -d` (пересоздаёт контейнеры), не `restart` — env читается при создании контейнера |
| `docker compose config` ругается на `${…}` в env-файлах | Compose ниже v2.35 — обновите плагин (`docker-compose-plugin`) |
| Порт 80/443 занят на хосте | `ss -ltnp \| grep -E ':80\|:443'` — освободите (в контейнерах Dify публикуют их на хост) |
| Приложение доступно по HTTP без редиректа на HTTPS | штатное поведение шаблона Dify (один server-блок на 80+443). Порт 80 держите открытым — по нему идёт продление сертификата |

---

## 14. Итоговая архитектура

```text
Браузер / API-клиенты                Ubuntu-сервер (Docker, /opt/dify/docker)
┌──────────────┐   HTTPS :443   ┌─────────────────────────────────────────┐
│ Консоль Dify │ ─────────────▶ │ nginx (контейнер Dify, TLS Let's Encrypt│
│ /apps, /v1…  │                │ + ACME-challenge на :80)                │
└──────────────┘                │   ↓ внутренняя Docker-сеть              │
                                │ web:3000 (консоль) / api:5001 (API)     │
                                │ worker / plugin_daemon / sandbox / …    │
                                │ db_postgres / redis / weaviate          │
                                │ certbot (контейнер, продление по cron)  │
                                └─────────────────────────────────────────┘
```

- Единственная точка входа — `https://dify.mydomain.ru`.
- Сертификат выпускается встроенным certbot-контейнером и продлевается cron-заданием (`/usr/local/bin/dify-cert-renew.sh`).
- Все данные — в `/opt/dify/docker/volumes/`, секреты — в `/opt/dify/docker/.env`.

---

## Короткий чеклист

1. Установить Docker Engine + Compose v2.35+.
2. Открыть наружу TCP 80 и 443 (облачный фаервол + ОС) — без 80 не выпустится сертификат. (При подключении по IP без DNS — см. раздел 1 «Вариант без DNS-имени»: наружу 443 не нужен для HTTP, для самоподписанного — нужен; локально на хосте 443 должен быть свободен в любом варианте, compose публикует его всегда.)
3. `git clone --depth 1 https://github.com/langgenius/dify.git /opt/dify`.
4. `cp .env.example .env`, сгенерировать секреты, прописать URL и параметры certbot (раздел 4).
5. `docker compose up -d` — дождаться healthy у всех контейнеров.
6. `docker compose exec -T certbot /bin/sh /update-cert.sh` — выпустить сертификат. (IP-режим: пропустить — самоподписанный генерируется на хосте, раздел 1.)
7. Добавить `NGINX_HTTPS_ENABLED=true`, пересоздать nginx (раздел 8).
8. Создать администратора на `https://dify.mydomain.ru/install` или через API (раздел 9).
9. Настроить cron автопродления (раздел 10). (IP-режим: пропустить — самоподписанный сертификат живёт 10 лет.)
10. (Опционально) для сценария IMAP/SMTP — `ENABLE_IMAP_SCENARIO="yes"` в скрипте установки или ручная настройка sandbox: см. раздел 1 «Опция: подготовка Dify к сценарию “разбор почты по IMAP/SMTP”».

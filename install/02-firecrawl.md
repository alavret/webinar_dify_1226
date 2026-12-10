# 02. Firecrawl self-host рядом с Dify: скрейпер для инструментов Dify

Гайд по развёртыванию [Firecrawl](https://github.com/firecrawl/firecrawl) — сервиса скрейпинга веб-страниц (scrape / crawl / map / search) — **в Docker на том же сервере, что и Dify** (см. [`01_setup_dify.md`](01_setup_dify.md)).

Зачем: инструменты Dify (плагин **Firecrawl** из Marketplace и datasource **Firecrawl** для синхронизации сайтов в базу знаний) по умолчанию ходят в облако `api.firecrawl.dev` с платными кредитами. Self-host инстанс снимает лимиты и не отправляет данные наружу.

Схема:

```text
Dify (plugin_daemon, docker_default)
    →  http://firecrawl:3002            (api-контейнер Firecrawl, alias в сети docker_default)
        →  playwright-service :3000     (рендеринг JS-страниц, Chromium)
        →  redis / rabbitmq / nuq-postgres / foundationdb   (очереди, внутренняя сеть backend)

Хост (localhost)
    →  http://127.0.0.1:3002            (api-контейнер, опубликован ТОЛЬКО на localhost)

Интернет → :3002                        (ЗАКРЫТО — порт не слушает внешний интерфейс)
```

После выполнения инструкции:

- Firecrawl работает на `http://127.0.0.1:3002` (только localhost) и доступен контейнерам Dify как `http://firecrawl:3002`
- инструменты Dify «Firecrawl» (tools) и «Firecrawl» (datasource) авторизованы и работают с локальным инстансом
- API-токен для Dify лежит в `/opt/firecrawl/.env` (`TEST_API_KEY`)

Проверено на: Ubuntu 24.04.5 LTS, Docker Engine 29.x, Docker Compose v2.35+, Firecrawl `main` (клон репозитория `mendableai/firecrawl` → `firecrawl/firecrawl`, образы `ghcr.io/firecrawl/*:latest`, 2026-11).

> **Автоматическая установка.** Вместо ручного прохождения этого гайда можно запустить скрипт [`scripts/install_firecrawl.sh`](scripts/install_firecrawl.sh) (после `install_dify.sh`): он ставит Docker, полностью очищает предыдущую установку Firecrawl, разворачивает контейнеры с уже внесёнными правками (образы ghcr.io, сеть Dify, alias `firecrawl`, автостарт, ограничение параллелизма), разрешает Firecrawl в ssrf-прокси Dify и выводит URL + токен для плагинов. Гайд ниже описывает те же шаги вручную и нужен для понимания и диагностики.

---

## 1. Что понадобится

- сервер с уже развёрнутым Dify по гайду [`01_setup_dify.md`](01_setup_dify.md) (сетевой алиас подключается к сети `docker_default`)
- **ресурсы VM: при установке Firecrawl рядом с Dify RAM нужно поднять вдвое** относительно «только Dify» (4 vCPU / 8 GB), итого **4 vCPU / 16 GB RAM**:
  - сам стек Firecrawl (api + playwright/Chromium + redis + rabbitmq + postgres) занимает ~2.5–3 GB RAM в простое;
  - главную нагрузку создают не сервисы, а **краулы**: каждый параллельный запрос поднимает Chromium-процесс (сотни МБ RAM и до ядра CPU каждый). На 4 vCPU / 8 GB большой crawl сотен страниц кладёт машину (load 60+ на 4 ядрах) и роняет api-контейнер Dify и Firecrawl;
  - если поднять ресурсы нельзя — ограничивайте параллелизм (`CRAWL_CONCURRENT_REQUESTS`, см. раздел 3) и объём (`Maximum pages to crawl` в Dify), но полный запас — именно 4 vCPU / 16 GB.
- наружу ничего публиковать не нужно — сервис остаётся локальным (порты 80/443 требуются только самому Dify, см. [`01_setup_dify.md`](01_setup_dify.md), раздел 1)

## 2. Клонирование репозитория

```bash
sudo mkdir -p /opt && sudo chown $USER /opt   # если /opt ещё не ваш
cd /opt
git clone --depth 1 https://github.com/firecrawl/firecrawl.git
cd firecrawl
```

> Официальная инструкция self-host — `SELF_HOST.md` в корне репозитория и https://docs.firecrawl.dev/contributing/self-host. Compose-файл в корне (`docker-compose.yaml`) — «контракт» self-host: правки делаются в нём.

## 3. Файл `.env`

Создаём `/opt/firecrawl/.env` (права 600 — там токен и пароль БД):

```bash
cd /opt/firecrawl
FC_TOKEN="fc-$(openssl rand -hex 24)"
PG_PASS="$(openssl rand -hex 16)"

cat > .env <<EOF
# ==== Firecrawl self-host (см. dify/02-firecrawl.md) ====
# Публикация только на localhost хоста; наружу закрыто
PORT=127.0.0.1:3002

# Без DB-аутентификации: ключ не проверяется сервером (приватная сеть + localhost),
# TEST_API_KEY используется как формальный токен для клиентов (Dify)
USE_DB_AUTHENTICATION=false
TEST_API_KEY=$FC_TOKEN

# Пароль встроенного PostgreSQL (очередь NuQ)
POSTGRES_PASSWORD=$PG_PASS

# Локальный режим
ENV=local

# Однозначное имя Redis (в сети docker_default у Dify свой redis с паролем)
REDIS_URL=redis://firecrawl-redis:6379
REDIS_RATE_LIMIT_URL=redis://firecrawl-redis:6379

# AI-функции Firecrawl (/v1/extract, llmstxt) выключены: endpoint-заглушка.
# Для включения укажите реальный OpenAI-compatible endpoint и ключ (см. раздел 8).
OPENAI_BASE_URL=http://127.0.0.1:9/v1

# Ресурсы: дефолты (10 параллельных запросов, 8 воркеров) велики для сервера 7.7GB, где рядом работает Dify
NUM_WORKERS_PER_QUEUE=4
CRAWL_CONCURRENT_REQUESTS=5
EOF

chmod 600 .env
echo "TOKEN=$FC_TOKEN"   # выпишите токен — он нужен для авторизации в Dify
```

Параметры:

| Параметр | Значение | Зачем |
|---|---|---|
| `PORT` | `127.0.0.1:3002` | опубликовать api-контейнер **только на localhost** хоста (compose-строка `"${PORT:-3002}:${INTERNAL_PORT:-3002}"`) |
| `USE_DB_AUTHENTICATION` | `false` | режим без DB-аутентификации (рекомендация `SELF_HOST.md` для первого запуска): сервер **не проверяет** ключ, безопасность обеспечивается привязкой к localhost + приватной Docker-сети |
| `TEST_API_KEY` | `fc-...` | формальный токен для клиентов — его вводим в Dify |
| `POSTGRES_PASSWORD` | случайный | пароль встроенного PostgreSQL (очередь NuQ) |
| `OPENAI_BASE_URL` | `http://127.0.0.1:9/v1` | **обязателен непустой** валидный URL, иначе воркеры падают (см. раздел 9); заглушка = AI-функции выключены |
| `REDIS_URL`, `REDIS_RATE_LIMIT_URL` | `redis://firecrawl-redis:6379` | **однозначное** имя Redis: api-контейнер состоит в двух сетях, а в сети Dify уже есть свой `redis` с паролем — без этого crawl падает с NOAUTH (см. раздел 9) |
| `NUM_WORKERS_PER_QUEUE` | `4` | меньше памяти, чем дефолтные 8 воркеров |
| `CRAWL_CONCURRENT_REQUESTS` | `5` | **рекомендация для сервера, где рядом работает Dify**: сколько страниц краулер качает параллельно (дефолт 10). Каждая страница с JS-рендерингом = отдельный Chromium-процесс: при 10 параллельных на 4 vCPU load average уходит в 40–60 и валит api-контейнер. `5` — рабочий компромисс; для совсем слабых машин — `2–3` |

## 4. Правка `docker-compose.yaml`

Три правки (файл в корне репозитория — это штатный способ, сами правки закомментированы прямо в нём):

**4.1. Готовые образы вместо локальной сборки** — раскомментируем `image:`, комментируем `build:` в трёх местах (`x-common-service`, `playwright-service`, `nuq-postgres`):

```yaml
x-common-service: &common-service
  image: ghcr.io/firecrawl/firecrawl:latest
  # build: apps/api
```

```yaml
  playwright-service:
    image: ghcr.io/firecrawl/playwright-service:latest
    # build: apps/playwright-service-ts
```

```yaml
  nuq-postgres:
    image: ghcr.io/firecrawl/nuq-postgres:latest
    # build: apps/nuq-postgres
```

> Сборка из исходников (`build: apps/api`) тоже работает, но занимает 10+ минут и требует RAM; готовые образы `ghcr.io/firecrawl/*` публикуются проектом официально.

**4.2. Сеть Dify для api-контейнера** — чтобы контейнеры Dify (plugin daemon) видели Firecrawl по имени `firecrawl`, добавляем сервису `api` вторую сеть с алиасом:

```yaml
  api:
    <<: *common-service
    # дополнительная сеть Dify (docker_default): контейнеры Dify видят api как http://firecrawl:3002
    networks:
      backend:
      dify:
        aliases:
          - firecrawl
    environment:
      ...
```

> Алиас нужен, потому что в сети Dify уже есть свой сервис `api` (Dify) — без алиаса имена конфликтуют.

**4.3. Однозначный алиас Redis** — api-контейнер после шага 4.2 состоит в двух сетях (`backend` и `docker_default`), а у Dify в своей сети уже есть сервис `redis` (с паролем). Имя `redis` становится неоднозначным, и воркеры Firecrawl попадают на Redis Dify → `NOAUTH Authentication required`. Поэтому даём своему Redis однозначный алиас и указываем его в `.env` (шаг 3):

```yaml
  redis:
    image: redis:alpine
    # image: valkey/valkey:alpine

    networks:
      backend:
        aliases:
          - firecrawl-redis   # однозначное имя: в сети Dify (docker_default) есть свой redis
    command: redis-server --bind 0.0.0.0
```

**4.4. Объявление внешней сети** внизу файла:

```yaml
networks:
  backend:
    driver: bridge
  dify:
    name: docker_default
    external: true   # сеть docker-compose Dify (/opt/dify/docker)
```

Проверка, что сеть Dify действительно называется `docker_default` (имя = имя каталога compose-проекта Dify):

```bash
docker network ls | grep default
# docker_default   bridge   local
```

**4.5. Автостарт после перезагрузки сервера** — в апстримном compose у сервисов `restart: "no"`, поэтому после reboot VM контейнеры Firecrawl не поднимаются, а Dify при попытке crawl получает 503 с ошибкой squid `ERR_DNS_FAIL: Unable to determine IP address from host name "firecrawl"` (имени больше нет в сети Docker). Добавьте `restart: unless-stopped` каждому сервису — `api` (в якоре `x-common-service`), `playwright-service`, `redis`, `rabbitmq`, `nuq-postgres`, `foundationdb`; одноразовый `foundationdb-init` оставьте с `restart: "no"`:

```yaml
x-common-service: &common-service
  image: ghcr.io/firecrawl/firecrawl:latest
  restart: unless-stopped   # автостарт после перезагрузки VM
  ...

  playwright-service:
    image: ghcr.io/firecrawl/playwright-service:latest
    restart: unless-stopped
  ...
```

Проверка, что политика применилась:

```bash
docker inspect firecrawl-api-1 --format '{{.HostConfig.RestartPolicy.Name}}'   # unless-stopped
```

Валидация файла:

```bash
docker compose config --quiet && echo OK   # предупреждения "variable is not set" — норма
```

## 5. Запуск и проверка

```bash
cd /opt/firecrawl
docker compose up -d
docker compose ps --format "table {{.Name}}\t{{.Status}}"
```

Ожидаемо: `api` Up, `nuq-postgres` и `rabbitmq` healthy, `foundationdb-init` Exited (0) — это одноразовый init-контейнер, так и должно быть.

Проверка API (на localhost, с токеном из `.env`):

```bash
source .env
curl -sS -X POST http://127.0.0.1:3002/v1/scrape \
  -H "Authorization: Bearer $TEST_API_KEY" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://example.com","formats":["markdown"]}' | head -c 300
# {"success":true,"data":{"markdown":"This domain is for use in documentation...
```

Проверка, что порт не торчит наружу:

```bash
ss -ltn | grep 3002
# LISTEN 0 4096 127.0.0.1:3002 ...     — только localhost
```

Проверка доступности из сети Dify (алиас `firecrawl`) — включая запрос, которым плагин Dify валидирует креденшелы (`/v2/crawl`):

```bash
docker run --rm --network docker_default curlimages/curl:latest \
  -sS -X POST http://firecrawl:3002/v2/crawl \
  -H "Authorization: Bearer fc-ВАШ_ТОКЕН" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://example.com","includePaths":[],"excludePaths":[],"limit":1,"scrapeOptions":{"onlyMainContent":true}}' \
  -w "\n%{http_code}\n"
# {"success":true,"id":"...","url":"http://firecrawl:3002/v2/crawl/..."} 200
```

## 6. Подключение к Dify

В Dify два плагина Firecrawl, оба подключаются к одному инстансу.

### 6.1. Разрешить Firecrawl в SSRF-прокси Dify (обязательно)

Исходящие HTTP-запросы плагинов Dify идут через встроенный ssrf-прокси (squid-контейнер `ssrf_proxy`), который по умолчанию **блокирует приватные адреса** — а `http://firecrawl:3002` как раз такой. Без этого шага авторизация плагина падает с `Access to 'http://firecrawl:3002/...' was blocked by SSRF protection`.

Разрешаем точечно — только домен `firecrawl` (не всю подсеть, чтобы не открывать плагинам доступ ко всем контейнерам Dify):

```bash
cd /opt/dify/docker
cat >> .env <<EOF

# Firecrawl self-host: разрешить ssrf_proxy доступ к внутреннему домену firecrawl (см. dify/02-firecrawl.md)
SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=firecrawl
EOF
docker compose up -d ssrf_proxy
```

Проверка, что правило применилось, и сквозной запрос через прокси (как это делает плагин):

```bash
docker compose exec -T ssrf_proxy cat /etc/squid/dify_allow_private.conf
# acl dify_allowed_private_domains dstdomain firecrawl
# http_access allow client_localnet dify_allowed_private_domains

docker run --rm --network docker_ssrf_proxy_network curlimages/curl:latest \
  -x http://ssrf_proxy:3128 -sS -X POST http://firecrawl:3002/v2/crawl \
  -H "Authorization: Bearer fc-ВАШ_ТОКЕН" -H "Content-Type: application/json" \
  -d '{"url":"https://example.com","includePaths":[],"excludePaths":[],"limit":1,"scrapeOptions":{"onlyMainContent":true}}' \
  -w "\n%{http_code}\n"
# {"success":true,"id":"..."} 200
```

> Альтернатива для произвольных внутренних endpoints — `SSRF_PROXY_ALLOW_PRIVATE_IPS=172.20.0.0/16` (подсеть `docker_default`), но это шире: разрешает плагинам доступ ко **всем** контейнерам сети Dify.

### 6.2. Инструмент «Firecrawl» (tools — для агентов и workflow)

1. `https://dify.mydomain.ru` → **Инструменты / Plugins → Marketplace** → найти **Firecrawl** (автор langgenius) → **Установить**.
2. Открыть плагин → **Авторизовать / To Authorize** и заполнить:

| Поле | Значение |
|---|---|
| **Firecrawl server's Base URL** (`base_url`) | `http://firecrawl:3002` |
| **Firecrawl API Key** (`firecrawl_api_key`) | токен `fc-...` из `/opt/firecrawl/.env` (`TEST_API_KEY`) |

3. Сохранить. Проверка: в любом агенте/чате добавить инструмент Firecrawl → действие **Scrape** → любой URL → должен вернуться markdown страницы.

> `base_url` — необязательное поле, по умолчанию ведёт в облако `api.firecrawl.dev`; для self-host обязательно указываем `http://firecrawl:3002` — этот адрес резолвится внутри сети `docker_default` (plugin daemon Dify и api-контейнер Firecrawl в одной сети).

### 6.3. Datasource «Firecrawl» (синхронизация сайтов в базу знаний)

1. **Marketplace → Firecrawl Datasource** (langgenius) → **Установить**.
2. **Инструменты → Firecrawl (datasource) → Авторизовать** — те же два поля: Base URL `http://firecrawl:3002`, API Key `fc-...`.
3. Использование: **База знаний → Создать → Синхронизация с веб-сайта → Firecrawl**, указать URL, глубину/лимиты — страницы будут скрейпиться локальным инстансом.

### 6.4. Напрямую через API (без Dify)

```bash
curl -X POST http://127.0.0.1:3002/v1/scrape \
  -H "Authorization: Bearer fc-ВАШ_ТОКЕН" \
  -H "Content-Type: application/json" \
  -d '{"url":"https://example.com","formats":["markdown"]}'
```

Изнутри Docker-сети Dify базовый URL — `http://firecrawl:3002`, с самого хоста — `http://127.0.0.1:3002`.

## 7. Безопасность

- порт `3002` слушает **только 127.0.0.1** — из интернета сервис недоступен (проверено `ss -ltn` и извне)
- до сервиса доходят лишь: процессы хоста и контейнеры сети `docker_default` (Dify)
- при `USE_DB_AUTHENTICATION=false` сервер **не проверяет** значение ключа — токен нужен формально (поле API Key в Dify обязательное). Это штатный режим self-host; полноценная аутентификация требует Supabase/DB-схемы и в этой конфигурации не нужна, пока сервис не покидает приватную сеть
- если позже опубликуете Firecrawl наружу — сначала включите DB-аутентификацию и TLS (см. `SELF_HOST.md`, раздел «Before production»)

## 8. Включение AI-функций (опционально)

`/v1/extract` (структурированная выборка) и `generate-llmstxt` требуют LLM-провайдера. По умолчанию здесь они выключены заглушкой `OPENAI_BASE_URL=http://127.0.0.1:9/v1`. Чтобы включить, укажите в `.env` любой OpenAI-compatible endpoint, например ваш LiteLLM:

```env
OPENAI_BASE_URL=https://litellm.mydomain.ru/v1   # или другой endpoint
OPENAI_API_KEY=sk-...
MODEL_NAME=gpt-4o-mini                          # модель для extract
```

и перезапустите: `docker compose up -d`. Скрейпинг/crawl/map работают и без этого.

## 9. Типовые поломки

| Симптом | Причина | Лечение |
|---|---|---|
| Dify-плагин: `Access to 'http://firecrawl:3002/...' was blocked by SSRF protection` | ssrf-прокси Dify по умолчанию блокирует приватные адреса | `SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=firecrawl` в `/opt/dify/docker/.env` + `docker compose up -d ssrf_proxy` (раздел 6.1) |
| Dify-плагин при авторизации пишет «An error occurred…» / `Failed to validate credentials`, а `/v2/crawl` из сети Dify отвечает 500 | имя `redis` разрешилось в Redis **Dify** (у того пароль) — api-контейнер Firecrawl в двух сетях, в `docker_default` уже есть свой `redis` | алиас `firecrawl-redis` (раздел 4.3) + `REDIS_URL`/`REDIS_RATE_LIMIT_URL` в `.env` (раздел 3), `docker compose up -d`; проверка: `docker compose exec -T api getent hosts firecrawl-redis` и POST `/v2/crawl` → 200 |
| Сервер сильно тормозит при синхронизации большого сайта (load average 40–60+ при 4 vCPU) | crawl сотен страниц: параллельные Chromium-рендеры + воркеры; api может упасть (WORKER STALLED → Exited 1) | `docker compose stop` (раздел 10); при возобновлении — ограничить `limit`/глубину в настройках синхронизации Dify, снизить `CRAWL_CONCURRENT_REQUESTS` (рекомендуется 5, дефолт 10) и `NUM_WORKERS_PER_QUEUE` (4) |
| `api` падает с `InvalidArgumentError: baseURL must be a non-empty string` (extract-worker / nuq-worker) | compose передаёт пустой `OPENAI_BASE_URL`, а ai-sdk создаёт провайдера на старте и требует непустой URL | задать в `.env` валидный URL (заглушку `http://127.0.0.1:9/v1` или реальный endpoint), `docker compose up -d` |
| `docker compose up` не стартует api, ждёт rabbitmq/postgres | healthcheck зависимостей | подождать ~30–60 с; если дольше — `docker compose logs rabbitmq nuq-postgres` |
| OOM / своп на сервере 8 GB: Chromium + 8 воркеров | дефолтные лимиты рассчитаны на отдельную машину | `NUM_WORKERS_PER_QUEUE=4` (или 2), при необходимости уменьшить `CRAWL_CONCURRENT_REQUESTS`, `BROWSER_POOL_SIZE` |
| Dify-плагин пишет «Failed to scrape» / timeout | неверный `base_url` (облако вместо self-host) или плагин не в сети `docker_default` | проверить `base_url=http://firecrawl:3002`; `docker network inspect docker_default` — api-контейнер Firecrawl должен быть в списке |
| `firecrawl-foundationdb-init-1 Exited (0)` | это одноразовый init-контейнер | не поломка; `Exited (0)` — норма |
| После перезагрузки VM Dify получает 503, squid пишет `ERR_DNS_FAIL: Unable to determine IP address from host name "firecrawl"` | у сервисов Firecrawl в апстримном compose `restart: "no"` — контейнеры не поднялись, имени `firecrawl` нет в сети Docker | `restart: unless-stopped` в compose (раздел 4.5) + `docker compose up -d`; проверка: `docker exec docker-ssrf_proxy-1 getent hosts firecrawl` |
| api-контейнер упал (`WORKER STALLED` → Exited 1), в логах перед этим `ConnectTimeoutError ... mws.ru:443` и/или `getaddrinfo ENOTFOUND nuq-postgres` | сетевой сбой: целевой сайт таймаутит соединения (троттлинг после сотен запросов) или Docker-DNS дрогнул под нагрузкой; сторожевой таймер воркеров убивает процесс | `docker compose up -d api` — очередь пережила падение (rabbitmq/postgres/redis живы), crawl возобновится сам; упавшая задача синхронизации в Dify не возобновляется — перезапустите её вручную |
| Предупреждения `The "XXX" variable is not set` при каждой команде | compose ругается на незаданные опциональные переменные | игнорировать; убрать можно, задав их пустыми в `.env` |

Логи:

```bash
docker compose logs -f api --tail 50
docker compose logs playwright-service --tail 20
```

## 10. Остановка, пауза и очистка очереди

Полная остановка стека (краул прерывается, Chromium-процессы умирают):

```bash
cd /opt/firecrawl
docker compose stop
```

**Важно про незавершённые crawl-задачи:** они хранятся в очередях (rabbitmq / nuq-postgres / redis) внутри контейнеров. После `docker compose start` (или `up -d`) незавершённый crawl **возобновится** и снова нагрузит сервер. Для чистого старта без старых задач:

```bash
docker compose down     # удаляет контейнеры → очередь стирается (тома foundationdb остаются, но fdb не используется по умолчанию)
docker compose up -d
```

Проверка, что нагрузка ушла:

```bash
uptime                                     # load average падает до ~0–1
pgrep -fc "chrome-headless[-]shell"        # 0 — Chromium-рендеров нет
```

**Мягкая отмена одного crawl без остановки стека** (если задача в Dify всё равно упала и результаты никто не заберёт):

```bash
CRAWL_ID="<id из ошибки/логов>"
curl -X DELETE -H "Authorization: Bearer fc-..." http://127.0.0.1:3002/v2/crawl/$CRAWL_ID
# {"status":"cancelled"} — задания в очереди помечаются cancelled, летящие страницы дорисуются и остановятся
```

Текущий статус crawl (сколько страниц готово из скольких):

```bash
curl -H "Authorization: Bearer fc-..." http://127.0.0.1:3002/v2/crawl/$CRAWL_ID | head -c 300
# {"success":true,"status":"scraping","completed":122,"total":500,...}
```

> **Рекомендация по параллелизму.** На сервере 4 vCPU / 7.7 GB, где рядом работает Dify, crawl большого сайта (сотни страниц, например вся документация) при дефолтных настройках поднимает load average до 40–60 и валит api-контейнер (WORKER STALLED): каждая страница с JS-рендерингом — отдельный Chromium-процесс. Рабочие значения для такого сервера: `CRAWL_CONCURRENT_REQUESTS=5` (дефолт 10) и `NUM_WORKERS_PER_QUEUE=4` (дефолт 8) в `.env`; для более слабых машин — `2–3` и `2`. Дополнительно ограничивайте «Maximum pages to crawl» в настройках datasource Dify.

> **Повторная синхронизация качает сайт заново.** Firecrawl не хранит скачанные страницы: результат краула отдаётся вызывающему (Dify) и нигде не сохраняется — ни кэша, ни базы документов. При повторной настройке выгрузки того же сайта Dify запустит новый crawl с нуля, и все страницы будут скачаны из интернета повторно. Страницы, которые Dify успел проиндексировать до прерывания, хранятся в базе знаний Dify (PostgreSQL/Weaviate) — перед повторной синхронизацией проверьте базу и удалите недогруженные документы, чтобы не получить дубли.

## 11. Обновление

```bash
cd /opt/firecrawl
git pull                      # обновит docker-compose.yaml (наши правки — см. git diff)
docker compose pull           # новые образы ghcr.io/firecrawl/*
docker compose up -d
```

> `git pull` может конфликтовать с нашими правками `docker-compose.yaml` (образы вместо build, сеть dify). Тогда: `git stash && git pull && git stash pop`, при конфликте повторить правки раздела 4. Оригинал сохранён рядом: `docker-compose.yaml.orig`.

> **Данные Dify не затрагиваются.** Обновление Firecrawl ничего не меняет в Dify: приложения, базы знаний и плагины Dify живут в его собственных томах (`/opt/dify/docker/volumes/`), Firecrawl их не трогает. У самого Firecrawl постоянных томов нет — очередь и результаты краулов живут в контейнерах и сбрасываются при пересоздании (раздел 10); скачанные страницы он не хранит, так что терять нечего. Токен `TEST_API_KEY` в `.env` при обновлении не меняется — креденшелов плагинов в Dify перенастраивать не нужно. После обновления проверьте: `curl` scrape на `127.0.0.1:3002` → `success:true` и путь из Dify (раздел 6.1).

## 12. Короткий чеклист

```text
[ ] git clone https://github.com/firecrawl/firecrawl.git /opt/firecrawl
[ ] .env: PORT=127.0.0.1:3002, USE_DB_AUTHENTICATION=false, TEST_API_KEY=fc-..., POSTGRES_PASSWORD, OPENAI_BASE_URL=заглушка, REDIS_URL=redis://firecrawl-redis:6379, NUM_WORKERS_PER_QUEUE=4, CRAWL_CONCURRENT_REQUESTS=5
[ ] docker-compose.yaml: image ghcr вместо build (x3) + сеть dify (alias firecrawl) + alias firecrawl-redis у redis + external docker_default + restart: unless-stopped всем сервисам (кроме foundationdb-init)
[ ] docker compose up -d → api Up, postgres/rabbitmq healthy
[ ] curl scrape на 127.0.0.1:3002 → success:true
[ ] ss -ltn: 3002 только на 127.0.0.1
[ ] из сети docker_default: http://firecrawl:3002 → 200
[ ] Dify: SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=firecrawl в /opt/dify/docker/.env + restart ssrf_proxy
[ ] Dify: плагин Firecrawl + Firecrawl Datasource, base_url=http://firecrawl:3002, API key=fc-...
[ ] проверка инструмента Scrape в агенте Dify
```

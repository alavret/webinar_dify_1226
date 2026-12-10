# 03. SearXNG self-host рядом с Dify: метапоиск для инструментов Dify

Гайд по развёртыванию [SearXNG](https://docs.searxng.org/) — метапоисковика (агрегирует результаты Google, Bing, DuckDuckGo, Wikipedia и десятков других движков, не отправляя запросы от имени пользователей) — **в Docker на том же сервере, что и Dify** (см. [`01_setup_dify.md`](01_setup_dify.md)).

Зачем: плагин **SearXNG** из Dify Marketplace даёт агентам и workflow поиск в интернете. Self-host инстанс не отправляет запросы в чужие облака и не зависит от внешних SaaS-поисковиков.

Схема:

```text
Dify (plugin_daemon, docker_default)
    →  http://searxng:8080             (контейнер SearXNG, alias в сети docker_default)

Хост (localhost)
    →  http://127.0.0.1:8080           (опубликован ТОЛЬКО на localhost)

SearXNG → интернет :443               (запросы к поисковым движкам — исходящие)

Интернет → :8080                      (ЗАКРЫТО — порт не слушает внешний интерфейс)
```

После выполнения инструкции:

- SearXNG работает на `http://127.0.0.1:8080` (только localhost) и доступен контейнерам Dify как `http://searxng:8080`
- JSON-формат поиска включён (обязателен для плагина Dify), лимитер выключен — токен не нужен
- плагин Dify «SearXNG» авторизован и работает с локальным инстансом

Проверено на: Ubuntu 24.04.5 LTS, Docker Engine 29.x, образ `searxng/searxng:latest` (2026-11), Dify 1.19.0, плагин `langgenius/searxng` 0.0.5+.

> **Автоматическая установка.** Вместо ручного прохождения этого гайда можно запустить скрипт [`scripts/install_searxng.sh`](scripts/install_searxng.sh) (после `install_dify.sh`): он ставит Docker, полностью очищает предыдущую установку SearXNG, разворачивает контейнер с готовым `settings.yml` (JSON-формат, лимитер off, автостарт), разрешает `searxng` в ssrf-прокси Dify и выводит URL для плагина. Гайд ниже описывает те же шаги вручную и нужен для понимания и диагностики.

---

## 1. Что понадобится

- сервер с уже развёрнутым Dify по гайду [`01_setup_dify.md`](01_setup_dify.md) (контейнер подключается к сети `docker_default`)
- ресурсы: SearXNG лёгкий — **один контейнер, ~200–300 MB RAM**, без БД и redis; отдельного увеличения ресурсов VM не требует (в простое хватает «только Dify»-конфигурации 4 vCPU / 8 GB)
- наружу ничего публиковать не нужно — сервис остаётся локальным (порты 80/443 требуются только самому Dify, см. [`01_setup_dify.md`](01_setup_dify.md), раздел 1)
- **исходящий доступ в интернет с сервера** — SearXNG сам ходит к поисковым движкам; какие движки реально работают из вашей сети, см. раздел 5

## 2. Каталог и compose-файл

В отличие от Firecrawl, репозиторий клонировать не нужно: SearXNG — это один официальный образ `searxng/searxng` + один конфиг `settings.yml`.

```bash
sudo mkdir -p /opt/searxng
```

`/opt/searxng/docker-compose.yaml`:

```yaml
name: searxng

services:
  searxng:
    image: searxng/searxng:latest
    container_name: searxng
    restart: unless-stopped   # автостарт после перезагрузки сервера
    ports:
      # публикация ТОЛЬКО на localhost хоста; наружу закрыт
      - "127.0.0.1:8080:8080"
    volumes:
      - ./settings.yml:/etc/searxng/settings.yml:ro
    cap_drop:
      - ALL
    cap_add:
      - CHOWN
      - SETGID
      - SETUID
    networks:
      dify:
        aliases:
          - searxng   # контейнеры Dify обращаются по имени http://searxng:8080
    logging:
      driver: "json-file"
      options:
        max-size: "5m"
        max-file: "2"
        compress: "true"

networks:
  dify:
    name: docker_default
    external: true   # сеть docker-compose Dify (/opt/dify/docker)
```

Ключевые моменты — те же, что у Firecrawl:

- `restart: unless-stopped` — автостарт после перезагрузки сервера (в апстримных примерах часто `restart: "no"` — после reboot контейнер останется лежать, а Dify получит 503/`ERR_DNS_FAIL`)
- сеть `docker_default` (external) с алиасом `searxng` — контейнеры Dify (plugin_daemon) разрешают имя через Docker DNS
- порт опубликован только на `127.0.0.1` — снаружи сервис недоступен

## 3. Файл `settings.yml`

`/opt/searxng/settings.yml` (права 600 — там `secret_key`):

```yaml
use_default_settings: true

server:
  # подпись сессий; сгенерируйте свой:
  #   openssl rand -hex 32
  secret_key: "<openssl rand -hex 32>"
  # лимитер выключен: доступ только из приватной сети + localhost
  # (при limiter: true плагин Dify будет ловить 429 too many requests)
  limiter: false
  image_proxy: true

search:
  safe_search: 0
  formats:
    - html
    # json ОБЯЗАТЕЛЕН для API и плагина Dify (без него format=json -> 403)
    - json
```

| Параметр | Значение | Зачем |
|---|---|---|
| `use_default_settings` | `true` | наследуем дефолтный конфиг образца, переопределяя только нужное |
| `server.secret_key` | `openssl rand -hex 32` | подпись сессий; обязательный параметр |
| `server.limiter` | `false` | лимитер запросов (bot-detection). Выключен: сервис в приватной сети, токен не нужен. При `true` плагин Dify ловит 429 |
| `server.image_proxy` | `true` | картинки в результатах отдаются через прокси SearXNG (не светит IP клиента) |
| `search.formats` | `html`, `json` | **`json` обязателен** — плагин Dify запрашивает `format=json`; без него SearXNG отвечает 403 |
| `search.safe_search` | `0` | без фильтрации adult-контента (0–2) |

Redis не нужен: он требуется только лимитеру и дампам результатов, оба выключены.

## 4. Запуск и проверка

```bash
cd /opt/searxng
sudo docker compose up -d
sudo docker compose ps          # searxng Up

# JSON-поиск на localhost (главная проверка — формат json)
curl -s "http://127.0.0.1:8080/search?q=test&format=json" | head -c 300
# ожидание: {"query": "test", "results": [{"title": ... — HTTP 200

# снаружи порт закрыт (должен быть таймаут, не ответ)
curl -s --max-time 5 "http://<внешний-IP>:8080/" || echo "закрыто — правильно"
```

## 5. Поисковые движки

SearXNG агрегирует десятки движков; какие из них реально отвечают, зависит от сети сервера (из РФ часть движков недоступна или таймаутится — результаты просто не попадут в выдачу, ошибок не будет).

Проверка, какие движки отвечают:

```bash
curl -s "http://127.0.0.1:8080/search?q=test&format=json" | python3 -m json.tool | grep -o '"engine": "[^"]*"' | sort | uniq -c
```

Неинтересные/недоступные движки выключаются в `settings.yml` (пример):

```yaml
engines:
  - name: google
    disabled: true
  - name: bing
    disabled: false
```

Полный список движков и параметров — https://docs.searxng.org/admin/settings/settings_engine.html. После правки: `docker compose restart searxng`.

## 6. Разрешение в ssrf-прокси Dify

Плагины Dify ходят в интернет только через ssrf-прокси, который **блокирует приватные адреса**. `http://searxng:8080` — приватный адрес, поэтому домен нужно добавить в allowlist (как и для Firecrawl):

```bash
cd /opt/dify/docker
# добавить searxng к уже разрешённым (разделитель — запятая)
sudo sed -i 's/^SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=.*/SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=firecrawl,searxng/' .env
# если переменной нет: echo 'SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=searxng' | sudo tee -a .env

sudo docker compose up -d ssrf_proxy    # пересоздать прокси с новым allowlist

# проверка: прокси резолвит имя и пропускает запрос
sudo docker compose exec -T ssrf_proxy getent hosts searxng
# из plugin_daemon через прокси (как ходит плагин):
sudo docker compose exec -T plugin_daemon curl -s -o /dev/null -w '%{http_code}\n' \
  -x http://ssrf_proxy:3128 "http://searxng:8080/search?q=test&format=json"
# ожидание: 200
```

## 7. Подключение в Dify и обработка результатов

### 7.1 Плагин

Marketplace → **SearXNG** (автор langgenius) → Install → Tools → SearXNG → To Authorize:

| Параметр | Значение |
|---|---|
| SearXNG base URL (`searxng_base_url`) | `http://searxng:8080` |
| API-ключ | не требуется |

Параметры инструмента `searxng_search`: `query` (обязательно), `search_type` (general / news / images / videos / it / science / files / social_media), `time_range` (day / week / month / year).

> **Внимание, `time_range`**: в коде плагина дефолт — `day` (последние сутки). Если выдача подозрительно пустая или свежая — задайте `time_range` явно.

### 7.2 Структура выхода ноды Tool в workflow

Плагин делает один запрос `GET /search?q=...&format=json` и **каждый результат отдаёт отдельным JSON-сообщением**, поэтому на выходе ноды:

| Переменная | Тип | Содержимое |
|---|---|---|
| `json` | **массив объектов** | по одному элементу на результат: `url`, `title`, `content` (сниппет), `engine`, `score`, иногда `publishedDate` |
| `text` | string | пустой (текст появляется только при ошибке или нуле результатов) |

«Несколько вариантов ответов» — это массив; использовать несколько из них можно тремя паттернами.

### 7.3 Паттерн 1 — все результаты в LLM через Context

В ноде **LLM** укажите Context = переменная `json` ноды SearXNG. Dify сериализует массив в контекст, модель сама выбирает нужные результаты. Минус: нет контроля над объёмом (результатов может быть 20–30).

### 7.4 Паттерн 2 — Code-нода: топ-N результатов в текст (рекомендуется)

Нода **Code** (Python) сразу после Tool, вход — `json` ноды SearXNG:

```python
import json

def main(results) -> dict:
    # в некоторых версиях Dify массив приходит строкой — страхуемся
    if isinstance(results, str):
        results = json.loads(results)
    top = results[:5]  # сколько результатов использовать
    lines = []
    for i, r in enumerate(top, 1):
        lines.append(f"{i}. {r.get('title', '')}\nURL: {r.get('url', '')}\n{r.get('content', '')}")
    return {"text": "\n\n".join(lines), "count": len(results)}
```

Выход `text` → в промпт LLM. Явный контроль числа результатов и объёма контекста.

### 7.5 Паттерн 3 — Iteration: обработка каждого результата отдельно

Нода **Iteration** принимает массив — подключите `json` ноды SearXNG напрямую:

- внутри итерации доступны `item` (текущий результат: `item.url`, `item.title`, `item.content`) и `index`
- внутри можно, например, дёрнуть **Firecrawl scrape по `item.url`** (Tool-нода) и суммаризировать страницу LLM-нодой
- выход итерации — снова массив; склеить в текст — Code-нода `"\n".join(...)` или Template-нода `{{ items | join("\n") }}`
- режим **Parallel** — до 10 элементов одновременно; на сервере с Firecrawl лучше Sequential или параллель ≤ 5 (каждая итерация со scrape = Chromium-процесс)
- Error Handling → «Remove Failed Results»: битые URL выкидываются, итерация не падает

## 8. Обновление

```bash
cd /opt/searxng
sudo docker compose pull
sudo docker compose up -d    # пересоздаст контейнер с новым образом
```

`settings.yml` живёт на хосте — обновление образа конфигурацию не трогает. SearXNG не хранит состояние (метапоиск без БД) — даунгрейд/переустановка ничего не теряют. Данные Dify при обновлении SearXNG не затрагиваются (Dify хранит их в своих томах); `SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=...,searxng` в `.env` Dify остаётся — перенастройка не нужна. После обновления проверьте поиск: `curl 'http://127.0.0.1:8080/search?q=test&format=json'` → 200.

## 9. Типовые поломки

| Симптом | Причина | Лечение |
|---|---|---|
| `403` на `/search?...&format=json` | в `settings.yml` не включён формат `json` | добавить `- json` в `search.formats`, `docker compose restart searxng` |
| Плагин Dify: «blocked by SSRF protection» / ERR_DNS_FAIL | ssrf-прокси Dify блокирует приватные адреса, `searxng` нет в allowlist | `SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=...,searxng` в `/opt/dify/docker/.env` + `docker compose up -d ssrf_proxy` (раздел 6) |
| Плагин ловит `429 too many requests` | включён лимитер (`limiter: true`) | выключить в `settings.yml`, `docker compose restart searxng` |
| Результаты пустые / почти пустые | движки недоступны из сети сервера (таймауты); либо `time_range` плагина (`day` по умолчанию) отсеивает всё | проверить движки (раздел 5), включить доступные, задать `time_range` явно |
| После перезагрузки сервера Dify получает 503 по поиску | контейнер без `restart: unless-stopped` не поднялся | проверить `docker inspect searxng --format '{{.HostConfig.RestartPolicy.Name}}'` → должно быть `unless-stopped` |
| Плагин: «SearXNG api is required» | не заполнен `searxng_base_url` в авторизации плагина | Tools → SearXNG → Authorize → `http://searxng:8080` |

## 10. Короткий чеклист

- [ ] контейнер `searxng` Up, `restart: unless-stopped`
- [ ] `curl "http://127.0.0.1:8080/search?q=test&format=json"` → 200 с `"results"`
- [ ] снаружи порт 8080 закрыт (таймаут)
- [ ] `SSRF_PROXY_ALLOW_PRIVATE_DOMAINS` в `/opt/dify/docker/.env` содержит `searxng`, ssrf_proxy пересоздан
- [ ] из `plugin_daemon` через ssrf-прокси поиск → 200
- [ ] плагин SearXNG в Dify авторизован: base URL `http://searxng:8080`
- [ ] в workflow: обработка массива `json` (Context LLM / Code-нода топ-N / Iteration)

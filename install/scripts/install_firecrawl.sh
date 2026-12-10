#!/usr/bin/env bash
# =============================================================================
# install_firecrawl.sh — автоматическая установка Firecrawl (docker compose)
# и интеграция с Dify на том же сервере.
#
# Что делает:
#   1. Устанавливает Docker Engine + compose plugin (если ещё нет).
#   2. Полностью удаляет предыдущую установку Firecrawl (если была) и ставит заново:
#      образы ghcr.io/firecrawl/*, очередь (rabbitmq + nuq-postgres), redis,
#      playwright-service. Автостарт после перезагрузки (restart: unless-stopped).
#   3. Подключает Firecrawl к сети Dify (docker_default, alias "firecrawl")
#      и разрешает его в ssrf-прокси Dify (SSRF_PROXY_ALLOW_PRIVATE_DOMAINS).
#   4. Выводит итог: URL и токен для подключения в Dify.
#
# Требования:
#   - Сначала должен быть установлен Dify (dify/scripts/install_dify.sh):
#     нужна сеть docker_default и ssrf-прокси Dify.
#   - Ubuntu 20.04+, 4 vCPU, 7.7+ GB RAM (Dify + Firecrawl на одной машине).
#   - Запуск под root или пользователем с sudo (скрипт сам поднимет права).
#
# Повторный запуск: сначала ПОЛНОСТЬЮ удаляет предыдущую установку
# (docker compose down -v, тома, /opt/firecrawl), затем ставит с нуля.
# ВНИМАНИЕ: очередь задач и незавершённые crawl будут удалены.
#
# Руководство: dify/02-firecrawl.md
# =============================================================================
set -euo pipefail

#========================= ДАННЫЕ ОТ ПОЛЬЗОВАТЕЛЯ ============================
# Токен API Firecrawl. Оставьте пустым — сгенерируется автоматически.
FIRECRAWL_API_KEY=""
#=============================================================================

INSTALL_DIR="/opt/firecrawl"
DIFY_COMPOSE_DIR="/opt/dify/docker"   # compose-каталог Dify на этом сервере
DIFY_NETWORK="docker_default"         # сеть docker-compose Dify

# Ресурсы: значения по умолчанию велики для сервера 7.7 GB, где рядом Dify
CRAWL_CONCURRENT_REQUESTS=5           # параллельных загрузок (рекомендуется 5)
NUM_WORKERS_PER_QUEUE=4               # воркеров очереди

export DEBIAN_FRONTEND=noninteractive

# ------------------------------- helpers ------------------------------------
log() { echo -e "\033[1;32m[ $(date +%H:%M:%S) ]\033[0m $*"; }
err() { echo -e "\033[1;31m[ОШИБКА]\033[0m $*" >&2; }
die() { err "$*"; exit 1; }

fc() { (cd "$INSTALL_DIR" && docker compose "$@"); }

set_env() { # set_env VAR VALUE [FILE] — заменить или дописать переменную в .env
  local f="${3:-$INSTALL_DIR/.env}"
  if [ ! -f "$f" ]; then
    die "set_env: файл не найден: $f (переменная $1 не записана)"
  fi
  if grep -q "^${1}=" "$f"; then
    sed -i "s|^${1}=.*|${1}=${2}|" "$f"
  else
    echo "${1}=${2}" >> "$f"
  fi
}

# ------------------------- права root / sudo --------------------------------
if [ "$(id -u)" -ne 0 ]; then
  exec sudo bash "$0" "$@"
fi

# --------------------------- установка Docker -------------------------------
install_docker() {
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    log "Docker уже установлен: $(docker --version | cut -d, -f1), $(docker compose version --short)"
    return 0
  fi
  log "Установка Docker Engine + compose plugin..."
  apt-get update -qq
  apt-get install -y -qq ca-certificates curl openssl >/dev/null
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  . /etc/os-release
  local codename="${VERSION_CODENAME:-noble}"
  if ! curl -fsSI "https://download.docker.com/linux/ubuntu/dists/${codename}/Release" >/dev/null 2>&1; then
    log "Репозиторий Docker не имеет релиза '$codename' — использую noble."
    codename="noble"
  fi
  echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu ${codename} stable" \
    > /etc/apt/sources.list.d/docker.list
  apt-get update -qq
  apt-get install -y -qq docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin >/dev/null
  systemctl enable --now docker >/dev/null 2>&1 || true
  log "Docker установлен: $(docker --version | cut -d, -f1)"
}
install_docker

# ------------------- проверка зависимости от Dify ---------------------------
docker network inspect "$DIFY_NETWORK" >/dev/null 2>&1 \
  || die "Сеть $DIFY_NETWORK не найдена. Сначала установите Dify: dify/scripts/install_dify.sh"
[ -f "$DIFY_COMPOSE_DIR/.env" ] \
  || die "Не найден $DIFY_COMPOSE_DIR/.env — Dify не установлен. Запустите dify/scripts/install_dify.sh"
log "Сеть Dify ($DIFY_NETWORK) найдена."

# ------------------- очистка предыдущей установки ---------------------------
if [ -d "$INSTALL_DIR" ] || docker ps -a --format '{{.Names}}' 2>/dev/null | grep -q '^firecrawl-'; then
  log "Обнаружена предыдущая установка Firecrawl — полностью удаляю..."
  if [ -f "$INSTALL_DIR/docker-compose.yaml" ]; then
    fc down -v --remove-orphans --timeout 30 >/dev/null 2>&1 || true
  fi
  old_cids="$(docker ps -aq --filter 'label=com.docker.compose.project=firecrawl' 2>/dev/null || true)"
  [ -n "$old_cids" ] && docker rm -f $old_cids >/dev/null 2>&1 || true
  old_vols="$(docker volume ls -q --filter 'label=com.docker.compose.project=firecrawl' 2>/dev/null || true)"
  [ -n "$old_vols" ] && docker volume rm $old_vols >/dev/null 2>&1 || true
  rm -rf "$INSTALL_DIR"
  log "Предыдущая установка удалена."
fi

# ---------------------------- токен API --------------------------------------
if [ -z "$FIRECRAWL_API_KEY" ]; then
  FIRECRAWL_API_KEY="fc-$(openssl rand -hex 24)"
  log "Сгенерирован токен API: $FIRECRAWL_API_KEY"
fi
POSTGRES_PASSWORD="$(openssl rand -hex 16)"

# ---------------------------- файлы установки --------------------------------
log "Создание конфигурации в $INSTALL_DIR ..."
mkdir -p "$INSTALL_DIR"

# ---- .env ----
cat > "$INSTALL_DIR/.env" <<EOF
# ==== Firecrawl self-host (создано install_firecrawl.sh, см. dify/02-firecrawl.md) ====
# Публикация только на localhost хоста; наружу закрыт (доступ из Dify через сеть docker_default)
PORT=127.0.0.1:3002

# Без DB-аутентификации: ключ не проверяется сервером (штатный режим self-host),
# TEST_API_KEY используется как формальный токен для клиентов (Dify)
USE_DB_AUTHENTICATION=false
TEST_API_KEY=$FIRECRAWL_API_KEY

# Пароль встроенного PostgreSQL (очередь NuQ)
POSTGRES_PASSWORD=$POSTGRES_PASSWORD

# Локальный режим
ENV=local

# AI-функции Firecrawl (/v1/extract, llmstxt) выключены: endpoint-заглушка.
# Для включения укажите реальный OpenAI-compatible endpoint и ключ (см. гайд).
# ВАЖНО: пустой OPENAI_BASE_URL валит api-контейнер при старте
OPENAI_BASE_URL=http://127.0.0.1:9/v1

# Однозначное имя Redis: в сети docker_default у Dify есть свой redis с паролем
REDIS_URL=redis://firecrawl-redis:6379
REDIS_RATE_LIMIT_URL=redis://firecrawl-redis:6379

# Ресурсы: дефолты (10 запросов / 8 воркеров) велики для сервера, где рядом Dify
NUM_WORKERS_PER_QUEUE=$NUM_WORKERS_PER_QUEUE
CRAWL_CONCURRENT_REQUESTS=$CRAWL_CONCURRENT_REQUESTS

LOGGING_LEVEL=info
EOF
chmod 600 "$INSTALL_DIR/.env"

# ---- docker-compose.yaml (образы ghcr.io, сеть Dify, автостарт) ----
cat > "$INSTALL_DIR/docker-compose.yaml" <<'YAML'
name: firecrawl

x-common-service: &common-service
  image: ghcr.io/firecrawl/firecrawl:latest
  restart: unless-stopped   # автостарт после перезагрузки сервера
  ulimits:
    nofile:
      soft: 65535
      hard: 65535
  networks:
    - backend
  extra_hosts:
    - "host.docker.internal:host-gateway"
  logging:
    driver: "json-file"
    options:
      max-size: "10m"
      max-file: "3"
      compress: "true"

x-common-env: &common-env
  REDIS_URL: ${REDIS_URL:-redis://redis:6379}
  REDIS_RATE_LIMIT_URL: ${REDIS_RATE_LIMIT_URL:-${REDIS_URL:-redis://redis:6379}}
  PLAYWRIGHT_MICROSERVICE_URL: ${PLAYWRIGHT_MICROSERVICE_URL:-http://playwright-service:3000/scrape}
  POSTGRES_USER: ${POSTGRES_USER:-postgres}
  POSTGRES_PASSWORD: "${POSTGRES_PASSWORD:-postgres}"
  POSTGRES_DB: ${POSTGRES_DB:-postgres}
  POSTGRES_HOST: ${POSTGRES_HOST:-nuq-postgres}
  POSTGRES_PORT: ${POSTGRES_PORT:-5432}
  USE_DB_AUTHENTICATION: ${USE_DB_AUTHENTICATION:-false}
  NUM_WORKERS_PER_QUEUE: ${NUM_WORKERS_PER_QUEUE:-8}
  CRAWL_CONCURRENT_REQUESTS: ${CRAWL_CONCURRENT_REQUESTS:-10}
  MAX_CONCURRENT_JOBS: ${MAX_CONCURRENT_JOBS:-5}
  BROWSER_POOL_SIZE: ${BROWSER_POOL_SIZE:-5}
  OPENAI_API_KEY: ${OPENAI_API_KEY:-}
  OPENAI_BASE_URL: ${OPENAI_BASE_URL:-}
  MODEL_NAME: ${MODEL_NAME:-}
  TEST_API_KEY: ${TEST_API_KEY:-}
  LOGGING_LEVEL: ${LOGGING_LEVEL:-info}
  PROXY_SERVER: ${PROXY_SERVER:-}
  PROXY_USERNAME: ${PROXY_USERNAME:-}
  PROXY_PASSWORD: ${PROXY_PASSWORD:-}
  # Set NUQ_BACKEND=fdb to run the queue on FoundationDB instead of Postgres
  NUQ_BACKEND: ${NUQ_BACKEND:-}
  FDB_CLUSTER_FILE: ${NUQ_BACKEND:+/var/fdb/fdb.cluster}

services:
  playwright-service:
    image: ghcr.io/firecrawl/playwright-service:latest
    restart: unless-stopped
    environment:
      PORT: 3000
      MAX_CONCURRENT_PAGES: ${CRAWL_CONCURRENT_REQUESTS:-10}
    networks:
      - backend
    security_opt:
      - no-new-privileges:true
    cap_drop:
      - ALL
    cpus: 2.0
    mem_limit: 4G
    memswap_limit: 4G
    logging:
      driver: "json-file"
      options:
        max-size: "10m"
        max-file: "3"
        compress: "true"
    tmpfs:
      - /tmp/.cache:noexec,nosuid,size=1g

  api:
    <<: *common-service
    # дополнительная сеть Dify (docker_default): контейнеры Dify видят api как http://firecrawl:3002
    networks:
      backend:
      dify:
        aliases:
          - firecrawl
    environment:
      <<: *common-env
      HOST: "0.0.0.0"
      PORT: ${INTERNAL_PORT:-3002}
      EXTRACT_WORKER_PORT: ${EXTRACT_WORKER_PORT:-3004}
      WORKER_PORT: ${WORKER_PORT:-3005}
      NUQ_RABBITMQ_URL: amqp://rabbitmq:5672
      HARNESS_STARTUP_TIMEOUT_MS: ${HARNESS_STARTUP_TIMEOUT_MS:-60000}
      ENV: local
    depends_on:
      redis:
        condition: service_started
      playwright-service:
        condition: service_started
      rabbitmq:
        condition: service_healthy
      nuq-postgres:
        condition: service_healthy
        required: false
    ports:
      - "${PORT:-3002}:${INTERNAL_PORT:-3002}"
    volumes:
      - fdb-cluster-file:/var/fdb:ro
    command: node dist/src/harness.js --start-docker
    cpus: 4.0
    mem_limit: 8G
    memswap_limit: 8G

  redis:
    image: redis:alpine
    restart: unless-stopped
    networks:
      backend:
        aliases:
          - firecrawl-redis   # однозначное имя: в сети docker_default есть свой redis Dify
    command: redis-server --bind 0.0.0.0
    logging:
      driver: "json-file"
      options:
        max-size: "5m"
        max-file: "2"
        compress: "true"

  rabbitmq:
    image: rabbitmq:3-management
    restart: unless-stopped
    networks:
      - backend
    command: rabbitmq-server
    healthcheck:
      test: ["CMD", "rabbitmq-diagnostics", "-q", "check_running"]
      interval: 5s
      timeout: 5s
      retries: 10
      start_period: 60s
    logging:
      driver: "json-file"
      options:
        max-size: "5m"
        max-file: "2"
        compress: "true"

  nuq-postgres:
    image: ghcr.io/firecrawl/nuq-postgres:latest
    restart: unless-stopped
    environment:
      POSTGRES_USER: ${POSTGRES_USER:-postgres}
      POSTGRES_PASSWORD: "${POSTGRES_PASSWORD:-postgres}"
      POSTGRES_DB: ${POSTGRES_DB:-postgres}
    healthcheck:
      test: ["CMD-SHELL", "pg_isready -U ${POSTGRES_USER:-postgres} -d ${POSTGRES_DB:-postgres}"]
      interval: 5s
      timeout: 5s
      retries: 10
      start_period: 30s
    networks:
      - backend
    logging:
      driver: "json-file"
      options:
        max-size: "10m"
        max-file: "3"
        compress: "true"

  # FoundationDB queue backend (experimental, включается NUQ_BACKEND=fdb)
  foundationdb:
    image: foundationdb/foundationdb:7.3.63
    restart: unless-stopped
    environment:
      FDB_NETWORKING_MODE: container
      FDB_COORDINATOR_PORT: 4500
    networks:
      - backend
    volumes:
      - fdb-data:/var/fdb/data
      - fdb-cluster-file:/var/fdb
    logging:
      driver: "json-file"
      options:
        max-size: "10m"
        max-file: "3"
        compress: "true"

  # one-shot: создаёт базу при первом старте (потом no-op)
  foundationdb-init:
    image: foundationdb/foundationdb:7.3.63
    depends_on:
      - foundationdb
    entrypoint:
      - /bin/bash
      - -c
      - "sleep 5 && out=$(fdbcli -C /var/fdb/fdb.cluster --exec 'configure new single ssd' 2>&1); status=$$?; printf '%s\n' \"$$out\"; if [ \"$$status\" -eq 0 ]; then exit 0; fi; printf '%s\n' \"$$out\" | grep -Eiq 'already.*configured|database.*configured|database.*already exists'"
    volumes:
      - fdb-cluster-file:/var/fdb
    networks:
      - backend
    restart: "no"

networks:
  backend:
    driver: bridge
  dify:
    name: docker_default
    external: true   # сеть docker-compose Dify (/opt/dify/docker)

volumes:
  fdb-data:
  fdb-cluster-file:
YAML
log "Конфигурация создана."

# ---------------------------- запуск ----------------------------------------
log "Запуск Firecrawl (первый запуск тянет образы, это долго)..."
fc up -d

log "Ожидание готовности (проверка /v1/scrape, до 5 минут)..."
ready=""
for i in $(seq 1 60); do
  code="$(curl -s -o /tmp/fc-scrape.json -w '%{http_code}' -X POST \
    "http://127.0.0.1:3002/v1/scrape" \
    -H "Authorization: Bearer $FIRECRAWL_API_KEY" -H 'Content-Type: application/json' \
    -d '{"url":"https://example.com","formats":["markdown"]}' || true)"
  if [ "$code" = "200" ]; then ready=1; break; fi
  sleep 5
done
[ -n "$ready" ] || {
  err "Firecrawl не ответил на тестовый scrape (код: $code). Последний ответ:"
  head -c 500 /tmp/fc-scrape.json >&2 || true
  die "Смотрите логи: cd $INSTALL_DIR && docker compose logs api --tail 50"
}
log "Firecrawl отвечает: тестовый scrape -> HTTP 200."

# ------------------- интеграция с Dify (ssrf-прокси) ------------------------
if [ ! -f "$DIFY_COMPOSE_DIR/.env" ]; then
  die "Не найден $DIFY_COMPOSE_DIR/.env — Dify не установлен или переустанавливается прямо сейчас. Запустите install_dify.sh и дождитесь его завершения, затем повторите."
fi
log "Разрешаю firecrawl в ssrf-прокси Dify (SSRF_PROXY_ALLOW_PRIVATE_DOMAINS)..."
set_env SSRF_PROXY_ALLOW_PRIVATE_DOMAINS "firecrawl" "$DIFY_COMPOSE_DIR/.env"
if (cd "$DIFY_COMPOSE_DIR" && docker compose config --services 2>/dev/null | grep -q '^ssrf_proxy$'); then
  (cd "$DIFY_COMPOSE_DIR" && docker compose up -d ssrf_proxy >/dev/null 2>&1)
  sleep 3
  if (cd "$DIFY_COMPOSE_DIR" && docker compose exec -T ssrf_proxy getent hosts firecrawl >/dev/null 2>&1); then
    log "Проверка: ssrf-прокси Dify резолвит firecrawl — OK."
  else
    err "ssrf-прокси не резолвит firecrawl — проверьте вручную: docker compose exec ssrf_proxy getent hosts firecrawl"
  fi
else
  err "В Dify не найден сервис ssrf_proxy — разрешение SSRF не применено. Обновите Dify."
fi

# ------------------------------- итог ----------------------------------------
FC_LOCAL="http://127.0.0.1:3002"
FC_DIFY="http://firecrawl:3002"
echo
echo "=============================================================="
echo "  УСТАНОВКА FIRECRAWL ЗАВЕРШЕНА УСПЕШНО"
echo "=============================================================="
echo "  URL (из Dify, сеть docker_default): $FC_DIFY"
echo "  URL (на сервере, только localhost):  $FC_LOCAL"
echo "  Токен API:                           $FIRECRAWL_API_KEY"
echo "  Параллелизм:                         CRAWL_CONCURRENT_REQUESTS=$CRAWL_CONCURRENT_REQUESTS, NUM_WORKERS_PER_QUEUE=$NUM_WORKERS_PER_QUEUE"
echo "--------------------------------------------------------------"
echo "  Статус контейнеров:"
fc ps --format 'table {{.Service}}\t{{.State}}\t{{.Status}}' | sed 's/^/    /'
echo "--------------------------------------------------------------"
echo "  Подключение в Dify (Marketplace -> плагины Firecrawl):"
echo "    Base URL:  $FC_DIFY"
echo "    API Key:   $FIRECRAWL_API_KEY"
echo "  Плагины: 'Firecrawl' (tools) и 'Firecrawl Datasource' (база знаний)."
echo "  В базе знаний ограничивайте 'Maximum pages to crawl' —"
echo "  иначе большой crawl перегрузит сервер (см. dify/02-firecrawl.md, раздел 9-10)."
echo "=============================================================="

#!/usr/bin/env bash
# =============================================================================
# install_searxng.sh — автоматическая установка SearXNG (docker compose)
# и интеграция с Dify на том же сервере.
#
# Что делает:
#   1. Устанавливает Docker Engine + compose plugin (если ещё нет).
#   2. Полностью удаляет предыдущую установку SearXNG (если была) и ставит заново:
#      один контейнер searxng/searxng, автостарт после перезагрузки
#      (restart: unless-stopped). Зависимостей (БД/redis) нет.
#   3. Включает JSON-формат поиска (обязателен для плагина Dify, иначе 403),
#      выключает лимитер (токен не нужен).
#   4. Подключает SearXNG к сети Dify (docker_default, alias "searxng")
#      и разрешает его в ssrf-прокси Dify (SSRF_PROXY_ALLOW_PRIVATE_DOMAINS).
#   5. Выводит итог: URL для подключения в Dify (токен не требуется).
#
# Требования:
#   - Сначала должен быть установлен Dify (dify/scripts/install_dify.sh):
#     нужна сеть docker_default и ssrf-прокси Dify.
#   - Ubuntu 20.04+; ресурсов почти не добавляет (~200-300 MB RAM в простое).
#   - Запуск под root или пользователем с sudo (скрипт сам поднимет права).
#
# Повторный запуск: сначала ПОЛНОСТЬЮ удаляет предыдущую установку
# (контейнер, /opt/searxng), затем ставит с нуля. Состояния SearXNG не теряет
# (метапоиск без БД).
#
# Руководство: dify/03-searxng.md
# =============================================================================
set -euo pipefail

#========================= ДАННЫЕ ОТ ПОЛЬЗОВАТЕЛЯ ============================
# Secret key SearXNG (подпись сессий). Оставьте пустым — сгенерируется автоматически.
SEARXNG_SECRET_KEY=""
#=============================================================================

INSTALL_DIR="/opt/searxng"
DIFY_COMPOSE_DIR="/opt/dify/docker"   # compose-каталог Dify на этом сервере
DIFY_NETWORK="docker_default"         # сеть docker-compose Dify

export DEBIAN_FRONTEND=noninteractive

# ------------------------------- helpers ------------------------------------
log() { echo -e "\033[1;32m[ $(date +%H:%M:%S) ]\033[0m $*"; }
err() { echo -e "\033[1;31m[ОШИБКА]\033[0m $*" >&2; }
die() { err "$*"; exit 1; }

sx() { (cd "$INSTALL_DIR" && docker compose "$@"); }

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
if [ -d "$INSTALL_DIR" ] || docker ps -a --format '{{.Names}}' 2>/dev/null | grep -q '^searxng'; then
  log "Обнаружена предыдущая установка SearXNG — полностью удаляю..."
  if [ -f "$INSTALL_DIR/docker-compose.yaml" ]; then
    sx down -v --remove-orphans --timeout 30 >/dev/null 2>&1 || true
  fi
  old_cids="$(docker ps -aq --filter 'label=com.docker.compose.project=searxng' 2>/dev/null || true)"
  [ -n "$old_cids" ] && docker rm -f $old_cids >/dev/null 2>&1 || true
  rm -rf "$INSTALL_DIR"
  log "Предыдущая установка удалена."
fi

# ---------------------------- secret key -------------------------------------
if [ -z "$SEARXNG_SECRET_KEY" ]; then
  SEARXNG_SECRET_KEY="$(openssl rand -hex 32)"
  log "Сгенерирован secret_key SearXNG."
fi

# ---------------------------- файлы установки --------------------------------
log "Создание конфигурации в $INSTALL_DIR ..."
mkdir -p "$INSTALL_DIR"

# ---- settings.yml (JSON-формат обязателен для плагина Dify) ----
cat > "$INSTALL_DIR/settings.yml" <<EOF
# ==== SearXNG settings (создано install_searxng.sh, см. dify/03-searxng.md) ====
use_default_settings: true

server:
  # подпись сессий; сгенерирован скриптом
  secret_key: "$SEARXNG_SECRET_KEY"
  # лимитер выключен: доступ только из приватной сети + localhost, токен не нужен
  # (при limiter: true плагин Dify будет ловить 429 too many requests)
  limiter: false
  image_proxy: true

search:
  safe_search: 0
  formats:
    - html
    # json ОБЯЗАТЕЛЕН для API/плагина Dify (без него /search?format=json -> 403)
    - json

# Раскомментируйте и отредактируйте при необходимости (пример: выключить google,
# включить движки, доступные из вашей сети) — см. гайд, раздел 5:
# engines:
#   - name: google
#     disabled: true
EOF
chmod 600 "$INSTALL_DIR/settings.yml"

# ---- docker-compose.yaml (образ searxng, сеть Dify, автостарт) ----
cat > "$INSTALL_DIR/docker-compose.yaml" <<'YAML'
name: searxng

services:
  searxng:
    image: searxng/searxng:latest
    container_name: searxng
    restart: unless-stopped   # автостарт после перезагрузки сервера
    ports:
      # публикация ТОЛЬКО на localhost хоста; наружу закрыт
      # (доступ из Dify через сеть docker_default)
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
YAML
chmod 644 "$INSTALL_DIR/docker-compose.yaml"
log "Конфигурация создана."

# ---------------------------- запуск ----------------------------------------
log "Запуск SearXNG (первый запуск тянет образ)..."
sx up -d

log "Ожидание готовности (проверка /search?format=json, до 3 минут)..."
ready=""
for i in $(seq 1 36); do
  code="$(curl -s -o /tmp/sx-search.json -w '%{http_code}' \
    "http://127.0.0.1:8080/search?q=test&format=json" || true)"
  if [ "$code" = "200" ]; then ready=1; break; fi
  sleep 5
done
[ -n "$ready" ] || {
  err "SearXNG не ответил на тестовый поиск (код: $code). Последний ответ:"
  head -c 500 /tmp/sx-search.json >&2 || true
  die "Смотрите логи: cd $INSTALL_DIR && docker compose logs searxng --tail 50"
}
log "SearXNG отвечает: тестовый поиск -> HTTP 200 (JSON)."

# ------------------- интеграция с Dify (ssrf-прокси) ------------------------
log "Разрешаю searxng в ssrf-прокси Dify (SSRF_PROXY_ALLOW_PRIVATE_DOMAINS)..."
sx_allow_current="$(grep '^SSRF_PROXY_ALLOW_PRIVATE_DOMAINS=' "$DIFY_COMPOSE_DIR/.env" | tail -1 | cut -d= -f2- || true)"
if [[ ",${sx_allow_current}," == *",searxng,"* ]]; then
  log "searxng уже разрешён в ssrf-прокси Dify."
else
  set_env SSRF_PROXY_ALLOW_PRIVATE_DOMAINS "${sx_allow_current:+${sx_allow_current},}searxng" "$DIFY_COMPOSE_DIR/.env"
fi
if (cd "$DIFY_COMPOSE_DIR" && docker compose config --services 2>/dev/null | grep -q '^ssrf_proxy$'); then
  (cd "$DIFY_COMPOSE_DIR" && docker compose up -d ssrf_proxy >/dev/null 2>&1)
  sleep 3
  if (cd "$DIFY_COMPOSE_DIR" && docker compose exec -T ssrf_proxy getent hosts searxng >/dev/null 2>&1); then
    log "Проверка: ssrf-прокси Dify резолвит searxng — OK."
  else
    err "ssrf-прокси не резолвит searxng — проверьте вручную: docker compose exec ssrf_proxy getent hosts searxng"
  fi
else
  err "В Dify не найден сервис ssrf_proxy — разрешение SSRF не применено. Обновите Dify."
fi

# ------------------- проверка пути Dify -> SearXNG ---------------------------
if (cd "$DIFY_COMPOSE_DIR" && docker compose exec -T plugin_daemon curl -s -o /dev/null -w '%{http_code}' \
      -x http://ssrf_proxy:3128 "http://searxng:8080/search?q=test&format=json" 2>/dev/null | grep -q 200); then
  log "Проверка: из plugin_daemon Dify через ssrf-прокси поиск -> HTTP 200."
else
  err "Не удалось проверить путь Dify -> SearXNG из plugin_daemon (curl отсутствует или ошибка)."
  err "Проверьте вручную: docker compose exec plugin_daemon curl -x http://ssrf_proxy:3128 'http://searxng:8080/search?q=test&format=json'"
fi

# ------------------------------- итог ----------------------------------------
SX_LOCAL="http://127.0.0.1:8080"
SX_DIFY="http://searxng:8080"
echo
echo "=============================================================="
echo "  УСТАНОВКА SEARXNG ЗАВЕРШЕНА УСПЕШНО"
echo "=============================================================="
echo "  URL (из Dify, сеть docker_default): $SX_DIFY"
echo "  URL (на сервере, только localhost):  $SX_LOCAL"
echo "  Токен API:                           не нужен (limiter выключен)"
echo "--------------------------------------------------------------"
echo "  Статус контейнера:"
sx ps --format 'table {{.Service}}\t{{.State}}\t{{.Status}}' | sed 's/^/    /'
echo "--------------------------------------------------------------"
echo "  Подключение в Dify (Marketplace -> плагин 'SearXNG' от langgenius):"
echo "    Base URL (searxng_base_url):  $SX_DIFY"
echo "    API-ключ:                     не требуется"
echo "  Формат API: GET $SX_LOCAL/search?q=<запрос>&format=json"
echo "  Обработка результатов в workflow Dify — см. dify/03-searxng.md, раздел 7."
echo "=============================================================="

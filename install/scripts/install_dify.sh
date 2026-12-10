#!/usr/bin/env bash
# =============================================================================
# install_dify.sh — автоматическая установка Dify (docker compose) на сервер
#
# Что делает:
#   1. Устанавливает Docker Engine + compose plugin (если ещё нет).
#   2. Полностью удаляет предыдущую установку Dify (если была) и ставит заново:
#      контейнеры, тома, сеть, сертификат (Let's Encrypt или самоподписанный), HTTPS через nginx.
#   3. Создаёт администратора Dify (email + пароль ниже).
#   4. Настраивает автопродление сертификата (cron, понедельник 04:00).
#   5. (опция) Готовит sandbox Dify к сценарию разбора почты по IMAP/SMTP:
#      egress-сеть, расширенный allowlist syscall'ов, worker_timeout 30 с.
#   6. Выводит итог: URL, логин, пароль, статус контейнеров.
#
# Требования к серверу:
#   - Ubuntu 20.04+ (проверено на 24.04 и 26.04), 4 vCPU, 7.7+ GB RAM, 30+ GB диска.
#   - DNS A-запись: $DIFY_HOST -> публичный IP этого сервера,
#     ЛИБО просто публичный IP в $DIFY_HOST (вариант без DNS — см. ниже).
#   - Порты: 80 и 443 должны быть свободны на хосте (Dify публикует оба).
#     Наружу 443 открывается только для HTTPS: DNS-имя или IP+самоподписанный.
#   - Запуск под root или пользователем с sudo (скрипт сам поднимет права).
#
# Вариант без DNS-имени (DIFY_HOST = IP-адрес):
#   Let's Encrypt не выпускает обычные сертификаты для голых IP, поэтому
#   доступны два режима (переключаются переменной SELF_SIGNED_CERT ниже):
#   - SELF_SIGNED_CERT="yes": генерируется самоподписанный сертификат
#     для этого IP (10 лет), HTTPS включается; браузер будет предупреждать
#     о недоверенном сертификате — это ожидаемо, подтвердите исключение.
#   - SELF_SIGNED_CERT="": без шифрования, Dify работает по http://<IP>
#     (пароли ходят открытым текстом — только тесты/закрытые сети).
#   Скрипт определяет IP автоматически и настраивает всё сам.
#
# Опция для сценария 3 вебинара (разбор почты по IMAP/SMTP):
#   ENABLE_IMAP_SCENARIO="yes" — Code-ноды Dify смогут подключаться к
#   IMAP/SMTP-серверу: sandbox получит egress-сеть, расширенный allowlist
#   syscall'ов (imaplib/smtplib/ssl) и worker_timeout 30 с. По умолчанию "no".
#   Подробности: dify-email-triage/GUIDE_EXTENDED.md, раздел 4.
#
# Повторный запуск: сначала ПОЛНОСТЬЮ удаляет предыдущую установку
# (docker compose down -v, тома, сеть, /opt/dify), затем ставит с нуля.
# ВНИМАНИЕ: все данные Dify (приложения, базы знаний) будут удалены.
#
# Руководство: ../01_setup_dify.md
# =============================================================================
set -euo pipefail

#========================= ДАННЫЕ ОТ ПОЛЬЗОВАТЕЛЯ ============================
DIFY_HOST="dify.mydomain.ru"     # DNS-имя хоста (A-запись -> этот сервер)
#                                 # ЛИБО публичный IP: "123.123.123.123" 
ADMIN_EMAIL="admin@mydomain.ru"       # логин администратора Dify (email)
ADMIN_PASSWORD="P@ssw0rd"        # пароль администратора (без " и \)
CERT_EMAIL="admin@mydomain.ru"        # email для уведомлений Let's Encrypt
#                                 # (используется только при DNS-имени)
# Самоподписанный сертификат — только для режима DIFY_HOST = IP-адрес:
#   "yes" — сгенерировать самоподписанный сертификат для этого IP и включить
#           HTTPS (браузер будет предупреждать о недоверенном серте — ожидаемо);
#   ""    — не использовать: подключение по http://<IP> без шифрования.
# При DNS-имени переменная игнорируется (используется Let's Encrypt).
SELF_SIGNED_CERT="yes"
# Сценарий 3 вебинара: разбор почты по IMAP/SMTP (dify-email-triage).
#   "no"  — обычная изолированная установка (по умолчанию);
#   "yes" — разрешить Code-нодам Dify ходить в IMAP/SMTP: sandbox получит
#           egress-сеть, расширенный allowlist syscall'ов и worker_timeout 30 с.
# Включайте только там, где это действительно нужно: опция расширяет
# сетевые возможности sandbox.
ENABLE_IMAP_SCENARIO="no"
#=============================================================================

INSTALL_DIR="/opt/dify"
COMPOSE_DIR="$INSTALL_DIR/docker"
RENEW_SCRIPT="/usr/local/bin/dify-cert-renew.sh"
CRON_FILE="/etc/cron.d/dify-cert-renew"
RENEW_LOG="/var/log/dify-cert-renew.log"
DIFY_REPO="https://github.com/langgenius/dify.git"

export DEBIAN_FRONTEND=noninteractive

# ------------------------------- helpers ------------------------------------
log() { echo -e "\033[1;32m[ $(date +%H:%M:%S) ]\033[0m $*"; }
err() { echo -e "\033[1;31m[ОШИБКА]\033[0m $*" >&2; }
die() { err "$*"; exit 1; }

dc() { (cd "$COMPOSE_DIR" && docker compose "$@"); }

set_env() { # set_env VAR VALUE [FILE] — заменить или дописать переменную в .env
  local f="${3:-$COMPOSE_DIR/.env}"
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

[ -n "$DIFY_HOST" ]     || die "Не задан DIFY_HOST (DNS-имя хоста или IP-адрес)."
[ -n "$ADMIN_EMAIL" ]   || die "Не задан ADMIN_EMAIL."
[ -n "$ADMIN_PASSWORD" ] || die "Не задан ADMIN_PASSWORD."

case "$SELF_SIGNED_CERT" in
  ""|yes) ;;
  *) die "SELF_SIGNED_CERT должен быть \"yes\" или \"\" (сейчас: \"$SELF_SIGNED_CERT\")." ;;
esac
case "$ENABLE_IMAP_SCENARIO" in
  yes|no) ;;
  *) die "ENABLE_IMAP_SCENARIO должен быть \"yes\" или \"no\" (сейчас: \"$ENABLE_IMAP_SCENARIO\")." ;;
esac

# --------------------- вариант: DNS-имя, IP или IP+сертификат ----------------
if [[ "$DIFY_HOST" =~ ^[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}\.[0-9]{1,3}$ ]]; then
  IS_IP=1
  if [ "$SELF_SIGNED_CERT" = "yes" ]; then
    BASE_URL="https://$DIFY_HOST"   # самоподписанный сертификат для IP
    log "Режим без DNS: IP $DIFY_HOST + самоподписанный сертификат (HTTPS)."
  else
    BASE_URL="http://$DIFY_HOST"    # без шифрования
    log "Режим без DNS: подключение по IP $DIFY_HOST (HTTP, без сертификата)."
  fi
else
  IS_IP=0
  BASE_URL="https://$DIFY_HOST"
fi

# ------------------------------ preflight -----------------------------------
log "Проверка внешнего адреса..."
PUBLIC_IP="$(curl -fsS4 --max-time 8 https://api.ipify.org 2>/dev/null || true)"
[ -n "$PUBLIC_IP" ] || PUBLIC_IP="$(curl -fsS4 --max-time 8 https://ifconfig.me 2>/dev/null || true)"
[ -n "$PUBLIC_IP" ] || PUBLIC_IP="$(ip -4 route get 8.8.8.8 2>/dev/null | awk '{for(i=1;i<=NF;i++)if($i=="src"){print $(i+1);exit}}')"
[ -n "$PUBLIC_IP" ] || die "Не удалось определить публичный IP сервера."

if [ "$IS_IP" = "1" ]; then
  # IP-режим: DNS не нужен; предупреждаем, если IP не совпадает с публичным
  if [ "$DIFY_HOST" != "$PUBLIC_IP" ]; then
    err "ВНИМАНИЕ: $DIFY_HOST не совпадает с определённым публичным IP сервера ($PUBLIC_IP)."
    err "Если браузер подключается к $DIFY_HOST извне — продолжаем, иначе поправьте DIFY_HOST."
  fi
else
  RESOLVED="$(getent ahostsv4 "$DIFY_HOST" | awk '{print $1}' | sort -u | tr '\n' ' ')"
  echo "$RESOLVED" | grep -qw "$PUBLIC_IP" \
    || die "DNS: $DIFY_HOST резолвится в [$RESOLVED], а публичный IP сервера — $PUBLIC_IP.
         Исправьте A-запись DNS и запустите скрипт заново."
  log "DNS OK: $DIFY_HOST -> $PUBLIC_IP"
fi

# --------------------------- установка Docker -------------------------------
install_docker() {
  if command -v docker >/dev/null 2>&1 && docker compose version >/dev/null 2>&1; then
    log "Docker уже установлен: $(docker --version | cut -d, -f1), $(docker compose version --short)"
    return 0
  fi
  log "Установка Docker Engine + compose plugin..."
  apt-get update -qq
  apt-get install -y -qq ca-certificates curl git openssl >/dev/null
  install -m 0755 -d /etc/apt/keyrings
  curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
  chmod a+r /etc/apt/keyrings/docker.asc
  . /etc/os-release
  local codename="${VERSION_CODENAME:-noble}"
  # если официальный репозиторий Docker не знает текущий релиз Ubuntu — откат на noble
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

# --------------- sandbox для сценария IMAP/SMTP (опция) ---------------------
# Имена syscall'ов, которые нужны Code-нодам с imaplib/smtplib/ssl.
# Это ПОЛНАЯ замена дефолтному allowlist: sandbox 0.2.15 не объединяет списки,
# поэтому здесь и файловые, и сетевые, и процессные вызовы. Неизвестные для
# архитектуры имена (например, arch_prctl на arm64) при сборке пропускаются.
SYSCALL_NAMES="
read write openat openat2 close close_range lseek pread64 pwrite64 readv writev
fstat newfstatat stat lstat statx statfs fstatfs fcntl ioctl getdents getdents64
readahead getcwd chdir access faccessat faccessat2 readlink readlinkat
mmap mprotect munmap brk mremap madvise mbind set_mempolicy get_mempolicy
membarrier mincore mlock munlock
getpid getppid gettid getuid geteuid getgid getegid getgroups
setuid setgid setgroups getrlimit setrlimit prlimit64 prctl
exit exit_group tgkill sched_yield sched_getaffinity sched_setaffinity
set_tid_address set_robust_list get_robust_list rseq getcpu arch_prctl
rt_sigaction rt_sigprocmask rt_sigreturn sigaltstack restart_syscall
clock_gettime clock_getres gettimeofday nanosleep clock_nanosleep time
futex futex_wait futex_wake futex_waitv eventfd2 pipe pipe2 epoll_create epoll_create1 epoll_ctl epoll_pwait
poll ppoll select pselect6
uname sysinfo getrandom
socket socketpair connect bind listen accept accept4 sendto recvfrom
sendmsg recvmsg sendmmsg recvmmsg getsockname getpeername
getsockopt setsockopt shutdown
dup dup2 dup3 fadvise64 memfd_create
"

# Заголовок с номерами syscall'ов под текущую архитектуру.
# ВАЖНО: на x86_64 нельзя брать asm-generic — там другие номера.
syscall_header() {
  local f
  case "$(uname -m)" in
    x86_64|amd64)
      for f in /usr/include/x86_64-linux-gnu/asm/unistd_64.h \
               /usr/include/asm/unistd_64.h; do
        [ -f "$f" ] && { echo "$f"; return 0; }
      done ;;
    aarch64|arm64)
      for f in /usr/include/asm-generic/unistd.h; do
        [ -f "$f" ] && { echo "$f"; return 0; }
      done ;;
  esac
  return 1
}

# Собирает список номеров через запятую. В asm-generic часть имён — алиасы
# (__NR_fstat -> __NR3264_fstat), поэтому разрешаем один уровень алиасов.
build_allowed_syscalls() {
  local hdr map name num out=""
  hdr="$(syscall_header)" || return 1
  map="$(awk '
    $1 == "#define" && $2 ~ /^__NR/ {
      if ($3 ~ /^[0-9]+$/)   num[$2] = $3;
      else if ($3 ~ /^__NR/) ali[$2] = $3;
    }
    END {
      for (k in num) print k "=" num[k];
      for (k in ali) if (ali[k] in num) print k "=" num[ali[k]];
    }' "$hdr")"
  for name in $SYSCALL_NAMES; do
    num="$(printf '%s\n' "$map" | awk -F= -v n="__NR_$name" '$1==n {print $2; exit}')"
    [ -n "$num" ] && out="${out:+$out,}$num"
  done
  [ -n "$out" ] || return 1
  printf '%s' "$out"
}

configure_imap_scenario() {
  case "$(uname -m)" in
    x86_64|amd64|aarch64|arm64) ;;
    *) die "ENABLE_IMAP_SCENARIO поддерживается только на x86_64 и arm64 (сейчас: $(uname -m))." ;;
  esac

  log "Опция IMAP: подготовка sandbox к подключению к IMAP/SMTP..."

  if ! syscall_header >/dev/null 2>&1; then
    log "Установка linux-libc-dev (заголовки syscall'ов для allowlist)..."
    apt-get update -qq
    apt-get install -y -qq linux-libc-dev >/dev/null
  fi

  local allowed count
  allowed="$(build_allowed_syscalls)" \
    || die "Не удалось собрать allowlist syscall'ов. Установите linux-libc-dev и повторите."
  count="$(printf '%s' "$allowed" | awk -F, '{print NF}')"

  # sandbox по умолчанию только в internal-сети ssrf_proxy_network (без выхода
  # наружу). Для IMAP/SMTP из Code-нод добавляем ему сеть default (NAT-egress).
  cat > "$COMPOSE_DIR/docker-compose.override.yaml" <<'YAML'
# Создано install_dify.sh (ENABLE_IMAP_SCENARIO=yes).
# Sandbox Dify получает egress: Code-ноды должны открывать TCP к IMAP/SMTP.
services:
  sandbox:
    networks:
      - ssrf_proxy_network
      - default
YAML

  set_env SANDBOX_ENABLE_NETWORK "true"
  set_env SANDBOX_WORKER_TIMEOUT "30"
  set_env ALLOWED_SYSCALLS "$allowed"
  log "Sandbox: сеть default + $count syscall'ов, worker_timeout=30 с."
}

# ------------------- очистка предыдущей установки ---------------------------
if [ -d "$COMPOSE_DIR" ] || docker ps -a --format '{{.Names}}' 2>/dev/null | grep -q '^docker-'; then
  log "Обнаружена предыдущая установка Dify — полностью удаляю (данные будут потеряны)..."
  if [ -f "$COMPOSE_DIR/docker-compose.yaml" ]; then
    dc down -v --remove-orphans --timeout 30 >/dev/null 2>&1 || true
  fi
  # контейнеры/тома, оставшиеся без compose-файла (незавершённая установка)
  local_cids="$(docker ps -aq --filter 'label=com.docker.compose.project=docker' 2>/dev/null || true)"
  [ -n "$local_cids" ] && docker rm -f $local_cids >/dev/null 2>&1 || true
  local_vols="$(docker volume ls -q --filter 'label=com.docker.compose.project=docker' 2>/dev/null || true)"
  [ -n "$local_vols" ] && docker volume rm $local_vols >/dev/null 2>&1 || true
  docker network rm docker_default >/dev/null 2>&1 || true
  rm -rf "$INSTALL_DIR"
  log "Предыдущая установка удалена."
fi

# порты: 80 и 443. Compose Dify публикует оба порта всегда (даже когда HTTPS
# выключен), поэтому оба должны быть свободны на хосте. Наружу 443 нужно
# открывать только для HTTPS (DNS или IP+самоподписанный).
if ss -ltn 2>/dev/null | awk '{print $4}' | grep -Eq ':80$'; then
  die "Порт 80 уже занят другим процессом. Освободите его и запустите скрипт заново."
fi
if ss -ltn 2>/dev/null | awk '{print $4}' | grep -Eq ':443$'; then
  die "Порт 443 уже занят другим процессом (compose Dify публикует его всегда). Освободите его и запустите скрипт заново."
fi

# ---------------------------- загрузка Dify ---------------------------------
log "Загрузка Dify (github.com/langgenius/dify)..."
git clone --depth 1 "$DIFY_REPO" "$INSTALL_DIR" >/dev/null 2>&1
[ -f "$COMPOSE_DIR/docker-compose.yaml" ] || die "Не найден $COMPOSE_DIR/docker-compose.yaml после клонирования."
DIFY_VERSION="$(cd "$INSTALL_DIR" && git describe --tags 2>/dev/null || git rev-parse --short HEAD)"
log "Dify $DIFY_VERSION загружен."

# ---------------------------- конфигурация .env -----------------------------
log "Конфигурация .env..."
cp "$COMPOSE_DIR/.env.example" "$COMPOSE_DIR/.env"
chmod 600 "$COMPOSE_DIR/.env"

gen_hex() { openssl rand -hex "$1"; }

if [ "$IS_IP" = "1" ]; then
  # IP-режим: без certbot — Let's Encrypt не выпускает сертификаты для голых IP
  set_env COMPOSE_PROFILES "weaviate,postgresql,collaboration"
else
  set_env COMPOSE_PROFILES "weaviate,postgresql,collaboration,certbot"
fi
# секреты
set_env DIFY_AGENT_LOCAL_SANDBOX_AUTH_TOKEN "$(gen_hex 32)"
set_env PLUGIN_DAEMON_KEY                  "$(gen_hex 32)"
set_env PLUGIN_DIFY_INNER_API_KEY          "$(gen_hex 32)"
set_env DB_PASSWORD                        "$(gen_hex 16)"
set_env REDIS_PASSWORD                     "$(gen_hex 16)"
# внешние URL (http:// для IP-режима, https:// для DNS)
set_env CONSOLE_API_URL "$BASE_URL"
set_env CONSOLE_WEB_URL "$BASE_URL"
set_env APP_API_URL      "$BASE_URL"
set_env APP_WEB_URL      "$BASE_URL"
set_env SERVICE_API_URL  "$BASE_URL"
# nginx
set_env NGINX_SERVER_NAME "$DIFY_HOST"
if [ "$IS_IP" = "0" ]; then
  # DNS-режим: сертификат Let's Encrypt через certbot
  set_env NGINX_SSL_CERT_FILENAME        "fullchain.pem"
  set_env NGINX_SSL_CERT_KEY_FILENAME    "privkey.pem"
  set_env NGINX_ENABLE_CERTBOT_CHALLENGE "true"
  set_env CERTBOT_DOMAIN "$DIFY_HOST"
  set_env CERTBOT_EMAIL  "$CERT_EMAIL"
elif [ "$SELF_SIGNED_CERT" = "yes" ]; then
  # IP-режим + самоподписанный сертификат: certbot не нужен, но nginx ищет
  # сертификат по пути /etc/letsencrypt/live/$CERTBOT_DOMAIN/... — поэтому
  # CERTBOT_DOMAIN задаём (только как путь), а сертификат генерируем позже
  # в volumes/certbot/conf/live/<IP>/
  set_env NGINX_SSL_CERT_FILENAME        "fullchain.pem"
  set_env NGINX_SSL_CERT_KEY_FILENAME    "privkey.pem"
  set_env NGINX_ENABLE_CERTBOT_CHALLENGE "false"
  set_env CERTBOT_DOMAIN "$DIFY_HOST"
fi
# ВАЖНО: HTTPS включаем ТОЛЬКО после выпуска сертификата (иначе nginx не стартует)
set_env NGINX_HTTPS_ENABLED "false"
log ".env настроен."

if [ "$ENABLE_IMAP_SCENARIO" = "yes" ]; then
  configure_imap_scenario
fi

# ---------------------------- запуск (HTTP) ---------------------------------
log "Запуск контейнеров Dify (первый запуск тянет образы, это долго)..."
dc up -d

log "Ожидание nginx (HTTP)..."
http_code=""
for i in $(seq 1 60); do
  http_code="$(curl -s -o /dev/null -w '%{http_code}' -H "Host: $DIFY_HOST" "http://127.0.0.1/" || true)"
  [ "$http_code" != "000" ] && [ "$http_code" != "502" ] && break
  sleep 5
done
[ "$http_code" != "000" ] && [ "$http_code" != "502" ] \
  || die "nginx не поднялся (последний код: $http_code). Смотрите: docker compose logs nginx"

# ------------------------ выпуск сертификата Let's Encrypt ------------------
CERT_EXPIRY=""
if [ "$IS_IP" = "0" ]; then
log "Выпуск сертификата Let's Encrypt для $DIFY_HOST..."
dc up -d certbot >/dev/null 2>&1 || true
CERT_FILE="$COMPOSE_DIR/volumes/certbot/conf/live/$DIFY_HOST/privkey.pem"
cert_ok=""
# ВАЖНО: не более 3 попыток — Let's Encrypt лимитирует неудачные авторизации
# (5 в час на домен), агрессивный ретрай исчерпает лимит на целый час
for i in $(seq 1 3); do
  dc exec -T certbot /bin/sh /update-cert.sh >/tmp/dify-certbot.log 2>&1 || true
  if [ -f "$CERT_FILE" ]; then cert_ok=1; break; fi
  [ "$i" -lt 3 ] && sleep 30
done
[ -n "$cert_ok" ] || {
  err "Не удалось выпустить сертификат. Последний вывод certbot:"
  tail -20 /tmp/dify-certbot.log >&2 || true
  die "Проверьте: (1) DNS $DIFY_HOST -> $PUBLIC_IP; (2) что порт 80 ОТКРЫТ из интернета до этого сервера (часто закрыт в security group облака); (3) лимиты Let's Encrypt (5 неудачных попыток в час на домен — при исчерпании подождите час)."
}
log "Сертификат выпущен: $CERT_FILE"

# ---------------------------- включение HTTPS -------------------------------
log "Включение HTTPS..."
set_env NGINX_HTTPS_ENABLED "true"
dc up -d >/dev/null 2>&1
elif [ "$SELF_SIGNED_CERT" = "yes" ]; then
# ------------- самоподписанный сертификат (режим IP без DNS) ----------------
log "Генерация самоподписанного сертификата для IP $DIFY_HOST (10 лет)..."
CERT_DIR="$COMPOSE_DIR/volumes/certbot/conf/live/$DIFY_HOST"
mkdir -p "$CERT_DIR"
openssl req -x509 -newkey rsa:2048 -sha256 -days 3650 -nodes \
  -keyout "$CERT_DIR/privkey.pem" -out "$CERT_DIR/fullchain.pem" \
  -subj "/CN=$DIFY_HOST" -addext "subjectAltName=IP:$DIFY_HOST" >/dev/null 2>&1
chmod 600 "$CERT_DIR/privkey.pem" "$CERT_DIR/fullchain.pem"
[ -s "$CERT_DIR/fullchain.pem" ] && [ -s "$CERT_DIR/privkey.pem" ] \
  || die "Не удалось сгенерировать самоподписанный сертификат (openssl)."
CERT_EXPIRY="$(openssl x509 -in "$CERT_DIR/fullchain.pem" -noout -enddate 2>/dev/null | cut -d= -f2)"
log "Самоподписанный сертификат создан: $CERT_DIR/fullchain.pem (SAN: IP:$DIFY_HOST)"

log "Включение HTTPS..."
set_env NGINX_HTTPS_ENABLED "true"
dc up -d >/dev/null 2>&1
fi   # конец вариантов с сертификатом (LE / самоподписанный)

log "Ожидание $BASE_URL ..."
https_code=""
for i in $(seq 1 60); do
  https_code="$(curl -sk -o /dev/null -w '%{http_code}' "$BASE_URL/console/api/setup" || true)"
  [ "$https_code" = "200" ] && break
  sleep 5
done
[ "$https_code" = "200" ] || die "$BASE_URL не отвечает (код: $https_code). Смотрите: docker compose logs nginx"

# ------------------------ создание администратора ---------------------------
log "Создание администратора Dify..."
B64_PASS="$(printf '%s' "$ADMIN_PASSWORD" | base64 -w0)"

setup_state="$(curl -sk "$BASE_URL/console/api/setup" || true)"
if echo "$setup_state" | grep -q '"finished"'; then
  log "Администратор уже создан (setup завершён)."
else
  setup_code="$(curl -sk -o /tmp/dify-setup.json -w '%{http_code}' -X POST \
    "$BASE_URL/console/api/setup" -H 'Content-Type: application/json' \
    -d "{\"email\":\"$ADMIN_EMAIL\",\"name\":\"admin\",\"password\":\"$ADMIN_PASSWORD\"}" || true)"
  case "$setup_code" in 2*) setup_ok=1 ;; *) setup_ok=0 ;; esac
  if [ "$setup_ok" != "1" ]; then
    # некоторые версии Dify ожидают пароль в base64
    setup_code="$(curl -sk -o /tmp/dify-setup.json -w '%{http_code}' -X POST \
      "$BASE_URL/console/api/setup" -H 'Content-Type: application/json' \
      -d "{\"email\":\"$ADMIN_EMAIL\",\"name\":\"admin\",\"password\":\"$B64_PASS\"}" || true)"
    case "$setup_code" in 2*) setup_ok=1 ;; *) setup_ok=0 ;; esac
  fi
  [ "$setup_ok" = "1" ] \
    || die "Не удалось создать администратора (HTTP $setup_code): $(cat /tmp/dify-setup.json 2>/dev/null)"
  log "Администратор создан."
fi

# проверка входа
login_mode=""
for mode in b64 plain; do
  [ "$mode" = "b64" ] && P="$B64_PASS" || P="$ADMIN_PASSWORD"
  login_code="$(curl -sk -o /tmp/dify-login.json -w '%{http_code}' -X POST \
    "$BASE_URL/console/api/login" -H 'Content-Type: application/json' \
    -d "{\"email\":\"$ADMIN_EMAIL\",\"password\":\"$P\"}" || true)"
  if [ "$login_code" = "200" ]; then login_mode="$mode"; break; fi
done
[ -n "$login_mode" ] \
  || die "Вход администратора не удался (HTTP $login_code): $(cat /tmp/dify-login.json 2>/dev/null)"
log "Вход проверен (пароль передаётся как $login_mode)."

# ------------------------ автопродление сертификата -------------------------
if [ "$IS_IP" = "0" ]; then
log "Настройка автопродления сертификата (cron, понедельник 04:00)..."
cat > "$RENEW_SCRIPT" <<'EOF'
#!/bin/sh
# Продление сертификата Let's Encrypt для Dify (создан install_dify.sh)
cd /opt/dify/docker || exit 1
docker compose up -d certbot || exit 1
docker compose exec -T certbot /bin/sh /update-cert.sh || exit 1
docker compose exec -T nginx nginx -t && docker compose exec -T nginx nginx -s reload
EOF
chmod 755 "$RENEW_SCRIPT"
touch "$RENEW_LOG"
cat > "$CRON_FILE" <<EOF
# Продление сертификата Let's Encrypt для Dify (создано install_dify.sh)
0 4 * * 1 root $RENEW_SCRIPT >> $RENEW_LOG 2>&1
EOF
chmod 644 "$CRON_FILE"

CERT_EXPIRY="$(openssl x509 -in "$COMPOSE_DIR/volumes/certbot/conf/live/$DIFY_HOST/fullchain.pem" -noout -enddate 2>/dev/null | cut -d= -f2)"
fi

# ------------------------------- итог ----------------------------------------
echo
echo "=============================================================="
echo "  УСТАНОВКА DIFY ЗАВЕРШЕНА УСПЕШНО"
echo "=============================================================="
echo "  Версия Dify:      $DIFY_VERSION"
echo "  URL:              $BASE_URL"
echo "  Логин:            $ADMIN_EMAIL"
echo "  Пароль:           $ADMIN_PASSWORD"
if [ "$IS_IP" = "0" ]; then
echo "  Сертификат:       Let's Encrypt, действует до: $CERT_EXPIRY"
echo "  Продление:        $RENEW_SCRIPT (cron: пн 04:00, лог: $RENEW_LOG)"
elif [ "$SELF_SIGNED_CERT" = "yes" ]; then
echo "  Сертификат:       самоподписанный (IP: $DIFY_HOST), до: $CERT_EXPIRY"
echo "                    Браузер предупредит о недоверенном сертификате —"
echo "                    это ожидаемо: подтвердите исключение для этого адреса."
echo "                    API-клиенты: curl -k / verify=False / trust_env CA."
echo "                    Продление не требуется (срок 10 лет)."
else
echo "  Сертификат:       НЕТ (режим IP без DNS): подключение по HTTP,"
echo "                    пароли/токены ходят открытым текстом."
echo "                    Для HTTPS включите SELF_SIGNED_CERT=yes и перезапустите."
fi
echo "--------------------------------------------------------------"
echo "  Статус контейнеров:"
dc ps --format 'table {{.Service}}\t{{.State}}\t{{.Status}}' | sed 's/^/    /'
if [ "$ENABLE_IMAP_SCENARIO" = "yes" ]; then
echo "--------------------------------------------------------------"
echo "  IMAP-сценарий:    sandbox: egress + расширенный allowlist syscall'ов,"
echo "                    worker_timeout 30 с (см. dify-email-triage/GUIDE_EXTENDED.md)."
fi
echo "--------------------------------------------------------------"
echo "  Далее: установите Firecrawl — install/scripts/install_firecrawl.sh"
echo "  (интеграция с Dify: база знаний из сайтов)."
echo "=============================================================="

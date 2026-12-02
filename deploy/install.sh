#!/usr/bin/env bash
# Установка / обновление NeruParking на сервере (Ubuntu/Debian), запуск под root:
#   bash /opt/neruparking/deploy/install.sh
# Скрипт можно запускать повторно: он обновит код и перезапустит бота,
# не трогая .env и базу. Другие службы (например, бот Barber) не меняет.
set -euo pipefail

APP_DIR=/opt/neruparking
APP_USER=neruparking
SERVICE=neruparking

[ "$(id -u)" -eq 0 ] || { echo "Запустите под root"; exit 1; }
cd "$APP_DIR"

# NERU_AUTO=1 — запуск из автообновления: без справки и apt, только код и перезапуск.
if [ -z "${NERU_AUTO:-}" ]; then
  echo "== Что уже работает на сервере (для справки) =="
  systemctl list-units --type=service --state=running --no-legend | awk '{print "  " $1}' | grep -v -E "systemd|dbus|ssh|cron|getty|user@|rsyslog|polkit|udisks|networkd|resolved|timesyncd|unattended|multipathd|snapd|ModemManager" || true
  echo "  занятые порты: $(ss -ltnH | awk '{print $4}' | sed 's/.*://' | sort -un | tr '\n' ' ')"

  echo "== Пакеты =="
  apt-get update -qq
  apt-get install -y -qq git python3-venv curl >/dev/null
fi

echo "== Пользователь и код =="
id "$APP_USER" >/dev/null 2>&1 || useradd --system --home "$APP_DIR" --shell /usr/sbin/nologin "$APP_USER"
grep -qx "$APP_DIR" <<<"$(git config --global --get-all safe.directory || true)" || git config --global --add safe.directory "$APP_DIR"
if [ -f /root/.ssh/neruparking_deploy ] && [ -z "${NERU_PULLED:-}" ]; then
  before=$(sha256sum "$APP_DIR/deploy/install.sh")
  # Не git pull: он ломается, если для ветки настроено несколько источников слияния.
  if GIT_SSH_COMMAND="ssh -i /root/.ssh/neruparking_deploy" git -C "$APP_DIR" fetch -q origin main \
     && git -C "$APP_DIR" merge -q --ff-only FETCH_HEAD; then
    echo "  код: $(git -C "$APP_DIR" log -1 --format='%h %s')"
  else
    echo "  ⚠ не удалось обновить код — продолжаю с текущим"
  fi
  if [ "$before" != "$(sha256sum "$APP_DIR/deploy/install.sh")" ]; then
    echo "  скрипт установки обновился — перезапускаю его"
    NERU_PULLED=1 exec bash "$APP_DIR/deploy/install.sh" "$@"
  fi
fi
python3 -m venv .venv
.venv/bin/pip install -q --upgrade pip
.venv/bin/pip install -q -r requirements.txt

echo "== Настройки (.env) =="
port_free() { ! grep -qE ":$1\$" <<<"$(ss -ltnH | awk '{print $4}')"; }
if [ ! -f .env ]; then
  read -r -p "Токен бота от BotFather: " BOT_TOKEN
  PORT=8081
  while ! port_free "$PORT"; do PORT=$((PORT + 1)); done
  IP=$(curl -4 -fsS https://api.ipify.org || hostname -I | awk '{print $1}')
  DOMAIN="neruparking.${IP//./-}.sslip.io"
  cat > .env <<EOF
BOT_TOKEN=$BOT_TOKEN
PUBLIC_URL=https://$DOMAIN
PORT=$PORT
DB_PATH=$APP_DIR/parking.db
EOF
  echo "  создан .env: порт $PORT, адрес https://$DOMAIN"
else
  echo "  .env уже есть — не трогаю"
fi
chmod 600 .env
PORT=$(grep -E '^PORT=' .env | cut -d= -f2)
DOMAIN=$(grep -E '^PUBLIC_URL=' .env | cut -d= -f2 | sed 's#https\?://##; s#/.*##')
chown -R "$APP_USER": "$APP_DIR"

echo "== Служба systemd =="
cp deploy/neruparking.service /etc/systemd/system/$SERVICE.service
systemctl daemon-reload
systemctl enable -q $SERVICE
started=$(date "+%Y-%m-%d %H:%M:%S")
systemctl restart $SERVICE
ok=""
for _ in $(seq 1 15); do
  # grep по переменной, а не через |: с pipefail «grep -q | ...» даёт ложную ошибку
  if grep -q "Run polling" <<<"$(journalctl -u $SERVICE --since "$started" --no-pager)"; then ok=1; break; fi
  sleep 2
done
if [ -n "$ok" ]; then
  echo "  бот запущен и подключился к Телеграму"
else
  echo "  ⚠ бот не подтвердил подключение, последние строки журнала:"
  journalctl -u $SERVICE -n 15 --no-pager
fi

echo "== Автообновление с GitHub =="
cp deploy/neruparking-update.service deploy/neruparking-update.timer /etc/systemd/system/
systemctl daemon-reload
systemctl enable -q --now neruparking-update.timer
echo "  таймер включён: каждые 2 минуты сервер проверяет main и ставит новую версию"

if [ -n "${NERU_AUTO:-}" ]; then
  echo "== Обновление установлено: $(git -C "$APP_DIR" log -1 --format='%h %s') =="
  exit 0
fi

echo "== HTTPS =="
if command -v nginx >/dev/null && systemctl is-active -q nginx; then
  cat <<EOF
  На сервере работает nginx — Caddy не ставлю. Добавьте в nginx сайт:
    server { server_name $DOMAIN; listen 80;
             location / { proxy_pass http://127.0.0.1:$PORT; proxy_set_header Host \$host; } }
  и получите сертификат: certbot --nginx -d $DOMAIN
EOF
elif command -v docker >/dev/null && grep -qE 'caddy.*:443->' <<<"$(docker ps --format '{{.Image}} {{.Ports}}')"; then
  echo "  Порты 80/443 держит Caddy в Docker — подключаю сайт к нему"
  bash "$APP_DIR/deploy/connect-docker-caddy.sh" || echo "  ⚠ не удалось подключить к Caddy в Docker, см. сообщения выше"
elif ! command -v caddy >/dev/null && { ! port_free 80 || ! port_free 443; }; then
  echo "  Порты 80/443 заняты не Caddy и не nginx — настройте HTTPS для $DOMAIN -> порт $PORT вручную."
  if command -v docker >/dev/null; then
    echo "  Контейнеры Docker с портами 80/443 (скорее всего, это их обратный прокси):"
    docker ps --format '    {{.Names}}  {{.Image}}  {{.Ports}}' | grep -E ':(80|443)->' || true
  fi
else
  command -v caddy >/dev/null || apt-get install -y -qq caddy >/dev/null
  if ! grep -q "$DOMAIN" /etc/caddy/Caddyfile 2>/dev/null; then
    [ -f /etc/caddy/Caddyfile ] && cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.bak.$(date +%s)
    # Стандартный файл из пакета содержит только демо-сайт на :80 — его заменяем.
    if grep -qE '^:80' /etc/caddy/Caddyfile 2>/dev/null && ! grep -qE '^[a-z0-9].*\{' /etc/caddy/Caddyfile; then
      : > /etc/caddy/Caddyfile
    fi
    printf '\n%s {\n\treverse_proxy 127.0.0.1:%s\n}\n' "$DOMAIN" "$PORT" >> /etc/caddy/Caddyfile
  fi
  systemctl enable -q caddy
  systemctl reload caddy || systemctl restart caddy
  command -v ufw >/dev/null && grep -q "Status: active" <<<"$(ufw status)" && ufw allow 80,443/tcp >/dev/null || true
  echo "  ждём сертификат..."
  for _ in $(seq 1 20); do curl -fsS "https://$DOMAIN/health" >/dev/null 2>&1 && break; sleep 3; done
  if curl -fsS "https://$DOMAIN/health" >/dev/null 2>&1; then echo "  HTTPS работает"; else echo "  ⚠ https://$DOMAIN/health пока не отвечает (проверьте файрвол Hetzner: порты 80 и 443)"; fi
fi

cat <<EOF

== Готово ==
  Бот:              systemctl status $SERVICE   |   journalctl -u $SERVICE -f
  API для Shortcut: https://$DOMAIN/api/event
  Карта (Mini App): https://$DOMAIN/webapp/   -> @BotFather /setmenubutton
EOF

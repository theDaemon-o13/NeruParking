#!/usr/bin/env bash
# Подключает сайт NeruParking к уже работающему Caddy в Docker (например, из проекта Barber),
# если именно он держит порты 80/443. Другие сайты в его конфиге не меняются.
# Запуск под root:  bash /opt/neruparking/deploy/connect-docker-caddy.sh
set -euo pipefail

APP_DIR=/opt/neruparking
cd "$APP_DIR"

DOMAIN=$(grep -E '^PUBLIC_URL=' .env | cut -d= -f2 | sed 's#https\?://##; s#/.*##')
PORT=$(grep -E '^PORT=' .env | cut -d= -f2)
[ -n "$DOMAIN" ] && [ -n "$PORT" ] || { echo "В .env нет PUBLIC_URL или PORT"; exit 1; }

CONTAINER=$(docker ps --format '{{.Names}} {{.Image}} {{.Ports}}' | awk '$2 ~ /caddy/ && /:443->/ {print $1; exit}')
[ -n "$CONTAINER" ] || { echo "Не нашёл контейнер Caddy на порту 443"; exit 1; }

CADDYFILE=$(docker inspect "$CONTAINER" --format '{{range .Mounts}}{{if eq .Destination "/etc/caddy/Caddyfile"}}{{.Source}}{{end}}{{end}}')
[ -n "$CADDYFILE" ] && [ -f "$CADDYFILE" ] || { echo "Caddyfile контейнера $CONTAINER не подключён отдельным файлом — настройте вручную"; exit 1; }

GATEWAY=$(docker inspect "$CONTAINER" --format '{{range .NetworkSettings.Networks}}{{.Gateway}}{{end}}' | awk '{print $1}')
[ -n "$GATEWAY" ] || { echo "Не удалось узнать адрес сервера из сети контейнера"; exit 1; }

echo "Контейнер: $CONTAINER"
echo "Caddyfile: $CADDYFILE"
echo "Сайт:      $DOMAIN -> $GATEWAY:$PORT"

if grep -q "$DOMAIN" "$CADDYFILE"; then
  echo "Сайт уже есть в Caddyfile — не дописываю"
else
  BACKUP="$CADDYFILE.before-neruparking.$(date +%Y%m%d%H%M%S)"
  cp "$CADDYFILE" "$BACKUP"
  echo "Резервная копия: $BACKUP"
  # Дописываем через >>, чтобы файл остался тем же (он подключён в контейнер как отдельный файл).
  printf '\n# NeruParking (добавлено deploy/connect-docker-caddy.sh)\n%s {\n\treverse_proxy %s:%s\n}\n' \
    "$DOMAIN" "$GATEWAY" "$PORT" >> "$CADDYFILE"
  if ! docker exec "$CONTAINER" caddy validate --config /etc/caddy/Caddyfile >/dev/null 2>&1; then
    echo "Конфиг не прошёл проверку — возвращаю как было"
    cat "$BACKUP" > "$CADDYFILE"
    docker exec "$CONTAINER" caddy validate --config /etc/caddy/Caddyfile || true
    exit 1
  fi
fi

docker exec "$CONTAINER" caddy reload --config /etc/caddy/Caddyfile
echo "Caddy перезагружен (без остановки контейнера). Жду сертификат..."

# Если включён ufw — пустить контейнеры к порту бота.
if command -v ufw >/dev/null && grep -q "Status: active" <<<"$(ufw status)"; then
  ufw allow from 172.16.0.0/12 to any port "$PORT" proto tcp >/dev/null && echo "ufw: разрешён доступ контейнеров к порту $PORT"
fi

for _ in $(seq 1 20); do
  if curl -fsS "https://$DOMAIN/health" >/dev/null 2>&1; then
    echo "✅ HTTPS работает: https://$DOMAIN/health"
    exit 0
  fi
  sleep 3
done
echo "⚠ https://$DOMAIN/health пока не отвечает. Журнал Caddy:"
docker logs --tail 15 "$CONTAINER" 2>&1
exit 1

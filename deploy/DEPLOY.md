# Развёртывание на сервере (Hetzner, Ubuntu/Debian)

Бот работает как служба systemd в `/opt/neruparking`, Caddy даёт HTTPS-адрес
для iPhone Shortcuts. Всё выполняется на сервере под root (`ssh root@<IP>`).

## 0. Посмотреть, что уже есть на сервере

Там уже работает бот Barber — не сломать его:

```bash
systemctl list-units --type=service | grep -i -E "barber|bot"
ss -ltnp | grep -E ":(80|443|8080|8081)\b"   # какие порты заняты
which caddy nginx docker
```

- Если порт 8081 занят — возьмите другой (в `.env` и в Caddyfile).
- Если 80/443 уже занимает **nginx** — пропустите шаг 4 и проксируйте весь домен
  бота в бот: `location / { proxy_pass http://127.0.0.1:8081; }`.
- Если стоит **Caddy** — допишите блок из `deploy/Caddyfile` в `/etc/caddy/Caddyfile`.

## 1. Код

Репозиторий приватный, поэтому нужен ключ доступа только на чтение:

```bash
ssh-keygen -t ed25519 -N "" -f /root/.ssh/neruparking_deploy
cat /root/.ssh/neruparking_deploy.pub
```

Публичный ключ добавить на GitHub: репозиторий → Settings → Deploy keys →
Add deploy key (без галочки «Allow write access»). Затем:

```bash
apt-get update && apt-get install -y git python3-venv
useradd --system --home /opt/neruparking --shell /usr/sbin/nologin neruparking || true
GIT_SSH_COMMAND="ssh -i /root/.ssh/neruparking_deploy -o StrictHostKeyChecking=accept-new" \
  git clone git@github.com:theDaemon-o13/NeruParking.git /opt/neruparking
cd /opt/neruparking
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
```

## 2. Настройки

```bash
cp .env.example .env && nano .env
```

```
BOT_TOKEN=<токен от BotFather>
PUBLIC_URL=https://neruparking.<IP-через-дефисы>.sslip.io
PORT=8081
DB_PATH=/opt/neruparking/parking.db
```

```bash
chmod 600 .env && chown -R neruparking: /opt/neruparking
```

## 3. Служба

```bash
cp deploy/neruparking.service /etc/systemd/system/
systemctl daemon-reload && systemctl enable --now neruparking
systemctl status neruparking --no-pager
journalctl -u neruparking -n 30 --no-pager   # должно быть «Run polling for bot @NeruParkingBot»
```

Один токен — один запущенный бот. Если бот запущен где-то ещё (например,
тестовый), Телеграм вернёт `Conflict: terminated by other getUpdates request`.

## 4. HTTPS (если на сервере ещё нет веб-сервера)

```bash
apt-get install -y caddy
cp deploy/Caddyfile /etc/caddy/Caddyfile
nano /etc/caddy/Caddyfile        # подставить IP через дефисы
systemctl reload caddy
curl https://neruparking.<IP-через-дефисы>.sslip.io/health   # {"ok": true}
```

Карта: `https://neruparking.<IP-через-дефисы>.sslip.io/webapp/` — этот адрес
указать в @BotFather → `/setmenubutton`.

Если включён файрвол: `ufw allow 80,443/tcp`.

## Обновление

```bash
cd /opt/neruparking
GIT_SSH_COMMAND="ssh -i /root/.ssh/neruparking_deploy" git pull
.venv/bin/pip install -r requirements.txt
chown -R neruparking: /opt/neruparking
systemctl restart neruparking
```

Обновить зоны neru.tj: `sudo -u neruparking .venv/bin/python scripts/update_zones.py && systemctl restart neruparking`.

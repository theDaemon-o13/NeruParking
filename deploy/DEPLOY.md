# Развёртывание на сервере (Hetzner, Ubuntu/Debian)

Бот работает как служба systemd в `/opt/neruparking` под отдельным пользователем
и на свободном порту (от 8081), рядом с другими ботами (Barber и т. п.), не трогая их.
HTTPS-адрес даёт Caddy через бесплатный домен `neruparking.<IP-через-дефисы>.sslip.io`.

Всё выполняется на сервере под root: `ssh root@<IP сервера>`.

## 1. Ключ доступа к приватному репозиторию

```bash
ssh-keygen -t ed25519 -N "" -f /root/.ssh/neruparking_deploy
cat /root/.ssh/neruparking_deploy.pub
```

Скопировать выведенную строку → GitHub → репозиторий NeruParking → Settings →
Deploy keys → Add deploy key. Название любое, галочку «Allow write access» не ставить.

## 2. Скачать код

```bash
apt-get update && apt-get install -y git
GIT_SSH_COMMAND="ssh -i /root/.ssh/neruparking_deploy -o StrictHostKeyChecking=accept-new" \
  git clone git@github.com:theDaemon-o13/NeruParking.git /opt/neruparking
```

## 3. Установить

```bash
bash /opt/neruparking/deploy/install.sh
```

Скрипт:
- покажет, какие службы и порты уже заняты;
- поставит Python-окружение и зависимости;
- спросит токен бота и создаст `/opt/neruparking/.env` (порт и адрес подберёт сам);
- запустит службу `neruparking` и проверит, что бот подключился к Телеграму;
- настроит HTTPS:
  - если 80/443 держит **Caddy в Docker** (например, из проекта Barber) — допишет
    сайт NeruParking в его Caddyfile (с резервной копией и проверкой конфига) и
    перезагрузит Caddy без остановки контейнера (`deploy/connect-docker-caddy.sh`);
  - если порты свободны — поставит Caddy на сервер;
  - если стоит nginx — подскажет, что добавить вручную;
- в конце выведет адрес API для Shortcut и адрес карты.

Один токен — одна копия бота: перед запуском остановите бота, запущенного
в другом месте, иначе Телеграм вернёт `Conflict: terminated by other getUpdates request`.

Если HTTPS не отвечает — проверьте Firewall в панели Hetzner (Cloud Console →
Firewalls): нужны входящие TCP 80 и 443.

## 4. Кнопка «Карта»

@BotFather → `/setmenubutton` → @NeruParkingBot → адрес карты из вывода скрипта
(`https://neruparking.<IP-через-дефисы>.sslip.io/webapp/`).

## Обновление

```bash
bash /opt/neruparking/deploy/install.sh
```

Тот же скрипт: подтянет новый код (`git pull`), обновит зависимости и перезапустит
бота; `.env` и базу не трогает.

Обновить зоны neru.tj:

```bash
cd /opt/neruparking && sudo -u neruparking .venv/bin/python scripts/update_zones.py && systemctl restart neruparking
```

## Полезное

```bash
systemctl status neruparking          # состояние
journalctl -u neruparking -f          # журнал в реальном времени
nano /opt/neruparking/.env && systemctl restart neruparking   # сменить настройки
```

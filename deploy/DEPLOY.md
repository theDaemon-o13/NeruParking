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

Кнопку меню «Кабинет» бот ставит сам при запуске (адрес карты — из вывода скрипта)
(`https://neruparking.<IP-через-дефисы>.sslip.io/webapp/`).

## Обновление (CI/CD)

Вручную ничего делать не нужно:

- **CI** — GitHub Actions (`.github/workflows/tests.yml`) прогоняет тесты на каждом PR
  и push в `main`.
- **CD** — на сервере таймер `neruparking-update.timer` каждые 2 минуты делает
  `git fetch`; если в `main` появились новые коммиты, запускает
  `deploy/install.sh` в режиме автообновления: `git pull`, зависимости,
  перезапуск бота. `.env`, база и Caddy не меняются.

То есть: слили PR в `main` → через ~2 минуты новая версия работает на сервере.
Таймер ставит `install.sh` (при первом запуске после появления этой функции).

```bash
systemctl list-timers neruparking-update.timer       # когда следующая проверка
journalctl -u neruparking-update -n 30 --no-pager    # журнал обновлений
systemctl disable --now neruparking-update.timer     # выключить автообновление
```

Обновить вручную (то же самое, что делает таймер):

```bash
bash /opt/neruparking/deploy/install.sh
```

Всё, что попадает в `main`, автоматически выполняется на сервере под root —
сливайте в `main` только проверенные изменения.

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

#!/usr/bin/env bash
# Автообновление NeruParking: если в main на GitHub появились новые коммиты —
# запускает deploy/install.sh (он сам сделает git pull и перезапустит бота).
# Запускается таймером systemd neruparking-update.timer каждые 2 минуты.
set -euo pipefail

APP_DIR=/opt/neruparking
export GIT_SSH_COMMAND="ssh -i /root/.ssh/neruparking_deploy -o BatchMode=yes"

exec 9>/run/neruparking-update.lock
flock -n 9 || exit 0  # предыдущее обновление ещё идёт

cd "$APP_DIR"
git config --global --get-all safe.directory | grep -qx "$APP_DIR" || git config --global --add safe.directory "$APP_DIR"
git fetch -q origin main
LOCAL=$(git rev-parse HEAD)
REMOTE=$(git rev-parse origin/main)
[ "$LOCAL" = "$REMOTE" ] && exit 0

echo "Новая версия: ${LOCAL:0:7} -> ${REMOTE:0:7}"
git log --oneline "$LOCAL..$REMOTE" | head -20
NERU_AUTO=1 bash "$APP_DIR/deploy/install.sh"

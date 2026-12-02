#!/usr/bin/env bash
# Автообновление NeruParking: если в main на GitHub появились новые коммиты —
# перематывает код на них и запускает deploy/install.sh (зависимости, перезапуск бота).
# Запускается таймером systemd neruparking-update.timer каждые 2 минуты.
set -euo pipefail

APP_DIR=${NERU_APP_DIR:-/opt/neruparking}
export GIT_SSH_COMMAND="ssh -i /root/.ssh/neruparking_deploy -o BatchMode=yes"

exec 9>"${NERU_LOCK:-/run/neruparking-update.lock}"
flock -n 9 || exit 0  # предыдущее обновление ещё идёт

cd "$APP_DIR"
grep -qx "$APP_DIR" <<<"$(git config --global --get-all safe.directory || true)" \
  || git config --global --add safe.directory "$APP_DIR"
git fetch -q origin main
LOCAL=$(git rev-parse HEAD)
REMOTE=$(git rev-parse FETCH_HEAD)
[ "$LOCAL" = "$REMOTE" ] && exit 0

echo "Новая версия: ${LOCAL:0:7} -> ${REMOTE:0:7}"
git log --oneline "$LOCAL..$REMOTE" | head -20 || true
if ! git merge -q --ff-only FETCH_HEAD; then
  # Не перезапускаем бота впустую: без нового кода install.sh ничего не изменит.
  echo "ОШИБКА: не удалось перемотать код на ${REMOTE:0:7} (локальные изменения?). git status:"
  git status --short | head -20
  exit 1
fi
NERU_AUTO=1 NERU_PULLED=1 bash "$APP_DIR/deploy/install.sh"

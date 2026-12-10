#!/usr/bin/env bash
# Запуск бота одной командой / двойным кликом (на macOS сохраните как start.command).
set -euo pipefail
cd "$(dirname "$0")"

echo
echo " === Светлобот — запуск ==="
echo

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  echo " [!] Не найден Python 3. Установите с https://www.python.org/downloads/"
  read -r -p "Нажмите Enter, чтобы закрыть… " _
  exit 1
fi

if ! "$PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)'; then
  echo " [!] Нужен Python 3.11 или новее."
  "$PY" --version || true
  read -r -p "Нажмите Enter, чтобы закрыть… " _
  exit 1
fi

if [[ ! -x .venv/bin/python ]]; then
  echo " [1/3] Создаю виртуальное окружение…"
  "$PY" -m venv .venv
else
  echo " [1/3] Виртуальное окружение уже есть."
fi

echo " [2/3] Устанавливаю зависимости…"
.venv/bin/python -m pip install --upgrade pip -q
.venv/bin/python -m pip install -r requirements.txt -q

if [[ ! -f .env ]]; then
  if [[ -f .env.example ]]; then
    cp .env.example .env
  else
    printf 'TELEGRAM_BOT_TOKEN=\n' > .env
  fi
fi

if ! .venv/bin/python -c 'from svitlo_bot.config import Config; raise SystemExit(0 if Config.from_env().token else 1)'; then
  echo
  echo " [!] В файле .env ещё нет токена бота."
  echo "     1. Откройте Telegram → @BotFather → /newbot"
  echo "     2. Скопируйте токен"
  echo "     3. Впишите в .env: TELEGRAM_BOT_TOKEN=ваш_токен"
  echo
  if command -v open >/dev/null 2>&1; then
    open -e .env || open .env
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open .env >/dev/null 2>&1 || true
  else
    "${EDITOR:-nano}" .env
  fi
  echo " Сохраните .env и нажмите Enter…"
  read -r _
  if ! .venv/bin/python -c 'from svitlo_bot.config import Config; raise SystemExit(0 if Config.from_env().token else 1)'; then
    echo " [!] Токен всё ещё пустой. Запустите скрипт ещё раз после сохранения .env"
    read -r -p "Нажмите Enter, чтобы закрыть… " _
    exit 1
  fi
fi

echo " [3/3] Запускаю бота…"
echo "     Окно не закрывайте — пока оно открыто, бот работает."
echo "     Остановка: Ctrl+C"
echo
exec .venv/bin/python -m svitlo_bot

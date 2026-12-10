#!/usr/bin/env bash
# Запуск бота. На macOS удобнее start.command (двойной клик).
set -uo pipefail
cd "$(dirname "$0")"
LOG="$(pwd)/start-log.txt"
{
  echo "=== Светлобот запуск $(date) ==="
  echo "Папка: $(pwd)"
} >"$LOG"

echo
echo " === Светлобот ==="
echo " Лог ошибок: start-log.txt"
echo

die() {
  echo
  echo " [ОШИБКА] $*"
  echo "$*" >>"$LOG"
  echo " Смотрите start-log.txt"
  echo
  if command -v open >/dev/null 2>&1; then
    open -e "$LOG" || open "$LOG" || true
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open "$LOG" >/dev/null 2>&1 || true
  fi
  read -r -p "Нажмите Enter, чтобы закрыть… " _
  exit 1
}

if command -v python3 >/dev/null 2>&1; then
  PY=python3
elif command -v python >/dev/null 2>&1; then
  PY=python
else
  die "Python не найден. Установите Python 3.11+ с https://www.python.org/downloads/"
fi

echo "Python: $($PY --version 2>&1)" | tee -a "$LOG"
"$PY" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' \
  || die "Нужен Python 3.11 или новее"

if [[ ! -x .venv/bin/python ]]; then
  echo " [1/3] Создаю виртуальное окружение…"
  "$PY" -m venv .venv >>"$LOG" 2>&1 || die "Не удалось создать .venv (смотрите start-log.txt)"
else
  echo " [1/3] Виртуальное окружение уже есть."
fi

echo " [2/3] Устанавливаю зависимости (1–2 минуты)…"
.venv/bin/python -m pip install --upgrade pip >>"$LOG" 2>&1
.venv/bin/python -m pip install -r requirements.txt >>"$LOG" 2>&1 \
  || die "Не удалось установить зависимости (смотрите start-log.txt)"

if [[ ! -f .env ]]; then
  if [[ -f .env.example ]]; then cp .env.example .env; else printf 'TELEGRAM_BOT_TOKEN=\n' > .env; fi
fi

if ! .venv/bin/python -c 'from svitlo_bot.config import Config; raise SystemExit(0 if Config.from_env().token else 1)'; then
  echo
  echo " [!] Нужен токен в файле .env"
  echo "     Telegram → @BotFather → /newbot → впишите TELEGRAM_BOT_TOKEN=..."
  echo
  if command -v open >/dev/null 2>&1; then
    open -e .env || open .env
  elif command -v xdg-open >/dev/null 2>&1; then
    xdg-open .env >/dev/null 2>&1 || true
  else
    "${EDITOR:-nano}" .env
  fi
  read -r -p "Сохраните .env и нажмите Enter… " _
  .venv/bin/python -c 'from svitlo_bot.config import Config; raise SystemExit(0 if Config.from_env().token else 1)' \
    || die "Токен всё ещё пустой"
fi

echo " [3/3] Запускаю бота…"
echo " --------------------------------------------------"
echo "  Бот работает. Окно НЕ ЗАКРЫВАЙТЕ."
echo "  В Telegram напишите боту /start"
echo "  Остановка: Ctrl+C"
echo " --------------------------------------------------"
echo
set +e
.venv/bin/python -m svitlo_bot 2>&1 | tee -a "$LOG"
ec=${PIPESTATUS[0]}
echo "bot exited with code $ec" >>"$LOG"
[[ $ec -eq 0 ]] || die "Бот завершился с ошибкой (код $ec)"
read -r -p "Бот остановлен. Enter… " _

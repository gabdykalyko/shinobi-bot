# shinobi-bot

Telegram-бот-«ниндзя»: считает сообщения и маты участников группы, выдаёт ранги (до Хокаге), статистику (/stats, /top, /mat, /chat) и итоги недели по воскресеньям.

## Стек
Python 3.13, python-telegram-bot[job-queue] 22.x (polling), SQLite (`DB_PATH`, в Docker `/data/shinobi.db`), sentry-sdk (`SENTRY_DSN`, пусто — выключен). Один файл `bot.py`.
Прямые зависимости — `requirements.in`, все версии закреплены в `requirements.txt` (`pip-compile --no-strip-extras --output-file=requirements.txt requirements.in`). CI проверяет их `pip-audit`.
`ALLOWED_CHAT_IDS` (необязательно): id групп через запятую; если задан, бот выходит из остальных групп. При переходе группы в супергруппу id меняется — впишите новый.

## Запуск
```sh
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
TELEGRAM_BOT_TOKEN=... python bot.py
```

## Тесты и линт
```sh
ruff check . && ruff format --check . && pytest
```
`tests/test_bot.py` — скрипт с assert'ами на уровне модуля (поддельный Telegram, временная БД); pytest импортирует его и считает одним тестом. Хендлеры вызываются напрямую на фейках.

## Деплой
Образ собирает GitHub Actions (`.github/workflows/image.yml`) после зелёного CI на `main` и кладёт в GHCR: `ghcr.io/gabdykalyko/shinobi-bot:<sha>` и `:main`. Потом workflow вызывает деплой Coolify, и Coolify только скачивает `:main` (тип приложения Docker Compose, в `docker-compose.yaml` нет `build:`), на сервере ничего не собирается. Откат: Actions → Image → Run workflow с `sha` прошлого коммита. Volume `*-shinobi-data` на `/data` (SQLite). Не терять volume. Проверка: `ssh hokage docker ps` (контейнер с `*-shinobi-data`), логи — polling без ошибок; Conflict в первые секунды — это перекрытие со старым контейнером.

## Процесс
Только через PR: ветка → CI (ruff, pytest, docker build) зелёный → squash-merge. В `main` напрямую не пушим. Dependabot — раз в неделю, группами.

## Ресурсы
Лимит памяти `mem_limit: 128m` в `docker-compose.yaml`. Volume подключён как external с прежним именем, переименовывать его нельзя.
Бот в контейнере работает от uid 10001: `entrypoint.sh` стартует от root только чтобы отдать `/data` этому uid (volume создан, когда бот работал от root).

## Sentry и приватность
Токен бота стоит в каждом URL Bot API, а в событиях лежат тексты сообщений. Поэтому в `init_sentry` выключен HttpxIntegration, не собираются переменные стека и user info, а `scrub_event` вырезает токен из событий и breadcrumbs. Не ослаблять без причины: тест в `tests/test_bot.py` ловит утечку.

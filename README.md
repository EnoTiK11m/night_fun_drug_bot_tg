# Night Fun Drug Bot TG

![Русский — active](https://img.shields.io/badge/%D0%A0%D1%83%D1%81%D1%81%D0%BA%D0%B8%D0%B9-7864B8?style=for-the-badge) [![English](https://img.shields.io/badge/English-343442?style=for-the-badge)](README.en.md)

![Night Fun Drug Bot TG](assets/branding/banner.svg)

[![CI](https://github.com/EnoTiK11m/night_fun_drug_bot_tg/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/EnoTiK11m/night_fun_drug_bot_tg/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)](docker-compose.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**Самостоятельно развёртываемый Telegram-бот для поиска и организации медиа через Rule34 API.** Личная библиотека, гибкие фильтры, подборки и подписки в одном интерфейсе. Простым режимом удобно пользоваться каждый день, расширенный даёт больше контроля.

[Возможности](#возможности) · [Быстрый старт](#быстрый-старт) · [Обновление](#обновление) · [Документация](#документация)

> [!WARNING]
> Только для совершеннолетних (18+). Контент поступает от стороннего сервиса и не входит в репозиторий. Встроенной проверки возраста нет: оператор отвечает за ограничение доступа и соблюдение применимых правил.

## Возможности

| Раздел | Что умеет бот |
| --- | --- |
| Поиск | По тегам и ID, случайные посты, галереи до 10 элементов, история и сохранённые запросы |
| Библиотека | Избранное, коллекции, заметки, «Посмотреть позже», ZIP-экспорт |
| Персонализация | Чёрный список, сортировка, фильтры, качество медиа, рекомендации, скрытие просмотренного |
| Подписки | Индивидуальные фильтры, предпросмотр, пауза, дайджест и дедупликация |
| Надёжность | Ограничение запросов, обработка RetryAfter, временных сбоев API и альтернативных путей доставки |
| Администрирование | Диагностика, heartbeat, состояние SQLite, резервные копии и управление обновлениями |

## Быстрый старт

**Требования:** Python 3.11+ или Docker Compose, собственные учётные данные Telegram и Rule34 API. Зависимости закреплены в [requirements.txt](requirements.txt).

```bash
git clone https://github.com/EnoTiK11m/night_fun_drug_bot_tg.git
cd night_fun_drug_bot_tg
```

Создайте `.env` из [.env.example](.env.example) (`Copy-Item .env.example .env` в PowerShell, `cp .env.example .env` в Linux/macOS). Укажите три обязательные переменные:

```env
BOT_TOKEN=your_telegram_bot_token
API_USER_ID=your_rule34_api_user_id
API_KEY=your_rule34_api_key
```

Токен Telegram выдаёт [@BotFather](https://t.me/BotFather). API-данные задаются в аккаунте сервиса.

> [!IMPORTANT]
> Перед запуском замените демонстрационный `ADMIN_USER_IDS` своим Telegram ID или очистите его. Для закрытого бота заполните `ALLOWED_USER_IDS` разрешёнными ID. При пустых списках личные чаты доступны всем; группы по умолчанию отключены. Администраторы и явно разрешённые чаты имеют приоритет. Подробнее: [правила доступа](docs/CONFIGURATION.md#accessadmin).

### Docker

После настройки `.env`:

```bash
docker compose up -d --build
docker compose logs -f bot
```

База и логи сохраняются в `./data` и `./logs`. [Руководство по Docker](docs/PRODUCTION.md#docker).

### Локальный запуск

<details>
<summary>Windows PowerShell</summary>

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m app.main
```

Для запуска с автоматическим перезапуском используйте `.\rule34.bat`; для разового запуска — `.\rule34.bat once`. [Windows и скрытый запуск](docs/PRODUCTION.md#windows).

</details>

<details>
<summary>Linux / macOS</summary>

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m app.main
```

</details>

SQLite и таблицы создаются при запуске. Используйте один экземпляр бота на базу. Не публикуйте `.env`, базы, логи и резервные копии.

## Интерфейс и команды

| Пользователь | Администратор |
| --- | --- |
| `/start` — главное меню | `/health` — проверка базы, задач, диска и API |
| `/search`, `/random`, `/gallery` — поиск и подборки | `/diag`, `/diag errors` — состояние и инциденты |
| `/favorites`, `/collections`, `/later` — библиотека | `/version` — текущая версия |
| `/subscriptions`, `/settings` — подписки и настройки | `/update_check`, `/update`, `/restart` — обслуживание |

Команды `/diag`, `/version`, `/update_check` и `/update` доступны администратору только в личном чате. Полный [справочник команд и меню](docs/COMMANDS.md).

## Обновление

| Режим | Как работает |
| --- | --- |
| Локальный Git checkout | `/update` проверяет рабочую копию, создаёт backup, выполняет fast-forward, проверки и корректную остановку для перезапуска |
| Обычный Docker Compose | Резервное копирование, обновление исходников и пересборка вручную |
| Docker с host updater | Серверный systemd-сервис проверяет main, собирает новый образ, проверяет его, создаёт проверяемый backup и откатывает образ при неудачном запуске |

На настроенном хосте таймер проверяет обновления каждые 15 минут. С установленным `.path`-наблюдателем команда `/update` также запускает проверку по запросу, без ожидания таймера. Это отдельная настройка хоста, не часть стандартного Compose-примера; требуется настроенный сервис резервного копирования.

[Подключение автообновления и диагностика](docs/AUTO_UPDATE.md) · [Локальное и ручное обновление](docs/PRODUCTION.md#обновление)

## Архитектура и надёжность

```mermaid
flowchart LR
    TG[Telegram] --> UI[Handlers and delivery]
    UI --> S[Search and library services]
    S --> API[External API client]
    S --> DB[(SQLite)]
    SUB[Subscription worker] --> API
    SUB --> DB
    UI --> OBS[Health and logs]
    SUB --> OBS
```

- SQLite WAL и межпроцессная блокировка защищают от одновременного запуска двух экземпляров на одной базе.
- Общие лимитеры учитывают повторные запросы; HTTP 403 у внешнего API обрабатывается общим circuit breaker.
- Дедупликация подписок и резервирование доставки снижают риск повторных отправок.
- Observability v2 предоставляет heartbeat, связанное логирование и локальную диагностику. Расширенный trace выключен по умолчанию.

## Документация

| Руководство | Содержание |
| --- | --- |
| [Configuration](docs/CONFIGURATION.md) | ENV, права доступа и ограничения |
| [Commands](docs/COMMANDS.md) | Команды, интерфейс и меню |
| [Production](docs/PRODUCTION.md) · [EN](docs/PRODUCTION.en.md) | Развёртывание, backup, обслуживание |
| [Auto-update](docs/AUTO_UPDATE.md) | systemd, обновление по запросу, откат |
| [Observability](docs/observability.md) | Диагностика, heartbeat, ошибки |
| [Architecture](docs/ARCHITECTURE.md) | Компоненты и контракты |
| [Development](docs/DEVELOPMENT.md) | Локальные проверки, CI, вклад в проект |

## Проверки

```bash
python -m pip check
python -m compileall -q app bot.py scripts tests
python scripts/check_imports.py
python tests/run_isolated_suite.py
```

Тестовый runner использует изолированную временную SQLite-базу. GitHub Actions выполняет проверки на Python 3.11 при push и pull request. Актуальный результат доступен в [CI](https://github.com/EnoTiK11m/night_fun_drug_bot_tg/actions/workflows/ci.yml).

MIT · [LICENSE](LICENSE) · [EnoTiK11m](https://github.com/EnoTiK11m)

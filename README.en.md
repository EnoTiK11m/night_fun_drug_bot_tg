# Night Fun Drug Bot TG

[![Русский](https://img.shields.io/badge/%D0%A0%D1%83%D1%81%D1%81%D0%BA%D0%B8%D0%B9-343442?style=for-the-badge)](README.md) ![English — active](https://img.shields.io/badge/English-7864B8?style=for-the-badge)

![Night Fun Drug Bot TG](assets/branding/banner.svg)

[![CI](https://github.com/EnoTiK11m/night_fun_drug_bot_tg/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/EnoTiK11m/night_fun_drug_bot_tg/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Docker](https://img.shields.io/badge/Docker-Compose-2496ED?logo=docker&logoColor=white)](docker-compose.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

**A self-hosted Telegram bot for finding and organizing media through the Rule34 API.** A personal library, flexible filters, galleries and subscriptions in one interface. Simple mode keeps everyday actions accessible; advanced mode offers more control.

[Features](#features) · [Quick start](#quick-start) · [Updates](#updates) · [Documentation](#documentation)

> [!WARNING]
> Adults only (18+). Content is provided by an external service and is not included in this repository. There is no built-in age verification: the operator is responsible for access restrictions and applicable rules.

## Features

| Area | Capabilities |
| --- | --- |
| Search | Tags, post IDs, random posts, galleries of up to 10 items, history and saved queries |
| Library | Favorites, collections, notes, view-later queue and ZIP export |
| Personalization | Blacklist, sorting, filters, media quality, recommendations and viewed-post exclusion |
| Subscriptions | Individual filters, previews, pause, digest and deduplication |
| Reliability | Request limits, RetryAfter, temporary API failures and alternate delivery paths |
| Administration | Diagnostics, heartbeat, SQLite health, backups and update management |

## Quick start

**Requirements:** Python 3.11+ or Docker Compose, and your own Telegram and Rule34 API credentials. Dependencies are pinned in [requirements.txt](requirements.txt).

```bash
git clone https://github.com/EnoTiK11m/night_fun_drug_bot_tg.git
cd night_fun_drug_bot_tg
```

Create `.env` from [.env.example](.env.example) (`Copy-Item .env.example .env` in PowerShell, `cp .env.example .env` on Linux/macOS). Fill in the three required variables:

```env
BOT_TOKEN=your_telegram_bot_token
API_USER_ID=your_rule34_api_user_id
API_KEY=your_rule34_api_key
```

Use [@BotFather](https://t.me/BotFather) for the Telegram token and the external service account settings for API credentials.

> [!IMPORTANT]
> Replace the sample `ADMIN_USER_IDS` with your own Telegram ID or clear it before launching. For a restricted bot, populate `ALLOWED_USER_IDS` with approved user IDs. Empty lists leave private chats open to everyone; groups are disabled by default. Administrators and explicitly allowed chats take precedence. See [access rules](docs/CONFIGURATION.md#accessadmin).

### Docker

After configuring `.env`:

```bash
docker compose up -d --build
docker compose logs -f bot
```

The database and logs persist in `./data` and `./logs`. [Docker runbook](docs/PRODUCTION.en.md#docker).

### Local installation

<details>
<summary>Windows PowerShell</summary>

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m app.main
```

Use `.\rule34.bat` for watchdog restarts or `.\rule34.bat once` for a single run. [Windows and hidden startup](docs/PRODUCTION.en.md#windows).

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

SQLite and its tables are created at startup. Run one bot instance per database. Keep `.env`, databases, logs and backups private.

## Interface and commands

| User | Administrator |
| --- | --- |
| `/start` — main menu | `/health` — check database, jobs, disk and API |
| `/search`, `/random`, `/gallery` — discovery | `/diag`, `/diag errors` — health and incidents |
| `/favorites`, `/collections`, `/later` — library | `/version` — current revision |
| `/subscriptions`, `/settings` — subscriptions and preferences | `/update_check`, `/update`, `/restart` — maintenance |

Some administrator commands require a private chat. See the [complete command and permission reference](docs/COMMANDS.md).

## Updates

| Mode | Behavior |
| --- | --- |
| Local Git checkout | `/update` checks the worktree, backs up the database, fast-forwards and performs checks before graceful shutdown for restart |
| Standard Docker Compose | Manually back up, update the source and rebuild |
| Docker with host updater | A host-side systemd service checks main, builds and preflights a candidate, creates a verified backup and rolls back the image if startup fails |

On a configured host, the timer checks every 15 minutes. Installing the `.path` watcher lets `/update` trigger a check immediately instead of waiting for the timer. This is a separate host setup, not part of the standard Compose example; it requires a configured backup service.

[Host auto-update and diagnostics](docs/AUTO_UPDATE.md) · [Local and manual updates](docs/PRODUCTION.en.md#updates)

## Architecture and reliability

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

- SQLite WAL and an interprocess lock protect against running two bot instances on the same database.
- Shared limiters account for retries; a shared circuit breaker handles external API HTTP 403.
- Subscription deduplication and delivery safeguards reduce repeated deliveries.
- Observability v2 provides heartbeat, correlated logs and local diagnostics. Extended tracing is opt-in.

## Documentation

| Guide | Content |
| --- | --- |
| [Configuration](docs/CONFIGURATION.md) | Environment, access and constraints |
| [Commands](docs/COMMANDS.md) | Commands and menus |
| [Production](docs/PRODUCTION.en.md) · [RU](docs/PRODUCTION.md) | Deployment, backups and maintenance |
| [Auto-update](docs/AUTO_UPDATE.md) | systemd, on-demand updates and rollback |
| [Observability](docs/observability.md) | Diagnostics, heartbeat and errors |
| [Architecture](docs/ARCHITECTURE.md) | Components and contracts |
| [Development](docs/DEVELOPMENT.md) | Local checks, CI and contributions |

Most detailed references are in Russian; the production runbook is bilingual.

## Checks

```bash
python -m pip check
python -m compileall -q app bot.py scripts tests
python scripts/check_imports.py
python tests/run_isolated_suite.py
```

The test runner uses an isolated temporary SQLite database. GitHub Actions runs checks on Python 3.11 for pushes and pull requests. See [CI](https://github.com/EnoTiK11m/night_fun_drug_bot_tg/actions/workflows/ci.yml) for the current result.

MIT · [LICENSE](LICENSE) · [EnoTiK11m](https://github.com/EnoTiK11m)

# Host auto-update (Docker deployment)

On a configured Docker host, the private admin command `/update` writes a fixed request to
`logs/update-request`. The host always fetches main and ignores file contents.
The timer checks every 15 minutes even without a request. To also trigger the
service immediately, install the optional watcher from this repository once. Run the following from the root of a source checkout containing `deploy/` (not from the home directory):

```sh
sudo install -m 644 deploy/night-fun-drug-bot-update.path /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now night-fun-drug-bot-update.path
```

Before enabling the timer, install Docker, Git, Python 3 and GitHub CLI on the
host; authenticate `gh` for an account allowed to create Issues in
`EnoTiK11m/night_fun_drug_bot_tg`. The service reads that account's
`/home/codex/.config/gh` configuration. Keep it private.

The standard `docker-compose.yml` runs only the bot. This host updater assumes a deployment-specific Compose configuration with both `bot` and `backup` services and persistent data/logs. It must be installed and operated by the host administrator.

Install from a source checkout on the host (the target project directory must exist):

```sh
sudo install -m 755 scripts/host_update.py /opt/night_fun_drug_bot/scripts/host_update.py
sudo install -m 644 deploy/night-fun-drug-bot-update.service /etc/systemd/system/
sudo install -m 644 deploy/night-fun-drug-bot-update.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now night-fun-drug-bot-update.timer
```

The updater clones `main` to a temporary directory, builds a candidate Docker
image, runs compile and import checks, and creates a verified SQLite backup
while the old bot is still running. It then replaces the bot container. The
backup service keeps its existing image and continues its daily schedule.
If startup or the database health check fails, it recreates the bot from
its previous image ID. It creates a GitHub Issue describing the failed stage
and rollback result. If GitHub is unavailable, it keeps the report in
`logs/pending_update_issue.txt` and retries the submission next time.

Inspect a run with `sudo journalctl -u night-fun-drug-bot-update.service -n 100`.
Run once with `sudo systemctl start night-fun-drug-bot-update.service`.
Confirm the watcher with `systemctl status night-fun-drug-bot-update.path`.
The current deployed revision is recorded in `logs/deployed_commit.json` and exposed by `/version`. An accepted Telegram request is not a successful deployment confirmation.

Concurrent runs share a nonblocking lock. The updater contains a 2 GiB minimum-free-space check for the project and Docker filesystems. In the current source, its `check_space()` call is temporarily commented out; it does not enforce that threshold. Check available space before deployment; older installed scripts may still enforce the guard. Keeping sufficient space for building and backup remains necessary. On subsequent deployments the
updated host script allows 60 seconds to stop and watches for restarts for
three minutes after the first health check. Successful rollback quarantines
the failed SHA in `.failed-candidate`. A different SHA can deploy normally.
Remove this file to retry the same revision after fixing the cause.
Only older unused candidate tags tracked in deployment state are retired.

Search progress lives in SQLite (query_progress). Docker retains pending ZIP
exports under /app/data for up to 30 minutes. Active transfers are not replayed.
Protect the entire data directory like the database.

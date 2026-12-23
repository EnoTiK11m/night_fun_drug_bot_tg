# Host auto-update (Docker deployment)

On LXC 122 the private admin command `/update` writes a fixed request to
`logs/update-request`. The host always fetches main and ignores file contents.
The timer checks every 15 minutes even without a request. To also trigger the
service immediately, install the optional watcher from this repository once:

```sh
sudo install -m 644 deploy/night-fun-drug-bot-update.path /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now night-fun-drug-bot-update.path
```

Before enabling the timer, install Docker, Git, Python 3 and GitHub CLI on the
host; authenticate `gh` for an account allowed to create Issues in
`EnoTiK11m/night_fun_drug_bot_tg`. The service reads that account's
`/home/codex/.config/gh` configuration. Keep it private.

Install from this repository on the LXC:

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
The current deployed revision is recorded in `logs/deployed_commit.json`.

Concurrent runs share a nonblocking lock. The build requires at least 2 GiB
free on the project and Docker filesystems. On subsequent deployments the
updated host script allows 60 seconds to stop and watches for restarts for
three minutes after the first health check. Successful rollback quarantines
the failed SHA in `.failed-candidate`. A different SHA can deploy normally.
Remove this file to retry the same revision after fixing the cause.
Only older unused candidate tags tracked in deployment state are retired.

Docker retains search cursors and waiting ZIP exports under /app/data for up
to 30 minutes. Active transfers are not replayed to avoid duplicate deliveries.
Search snapshots contain private queries. Protect the data directory like the DB.

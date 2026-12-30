"""Safely deploy a public GitHub revision to the host's Docker Compose stack.

Run on the Docker host (not in the bot container). Keep this script and the
systemd units outside the image so a broken candidate cannot replace them.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

REPOSITORY = "EnoTiK11m/night_fun_drug_bot_tg"
SOURCE_URL = f"https://github.com/{REPOSITORY}.git"
PROJECT = Path(os.environ.get("NIGHT_BOT_PROJECT", "/opt/night_fun_drug_bot"))
STATE = PROJECT / "logs" / "deployed_commit.json"
PENDING = PROJECT / "logs" / "pending_update_issue.txt"


# Only fixed labels may leave this process. Git stderr can contain credentials.
GIT_ERRORS = (
    ("authentication", False, ("authentication failed", "could not read username", "permission denied (publickey)")),
    ("access", False, ("repository not found", "error: 403", "error: 401")),
    ("certificate", False, ("certificate problem", "certificate verification failed")),
    ("storage", False, ("no space left", "disk quota exceeded", "permission denied")),
    ("branch", False, ("remote branch main not found",)),
    ("dns", True, ("could not resolve host", "could not resolve proxy", "temporary failure in name resolution")),
    ("http2", True, ("http/2", "http2")),
    ("server", True, ("error: 500", "error: 502", "error: 503", "error: 504")),
    ("transport", True, ("connection reset", "failed to connect", "early eof", "timed out",
                         "connection was closed", "unexpected disconnect", "gnutls recv error",
                         "tls connection was non-properly terminated", "empty reply from server")),
)


class GitFailure(RuntimeError):
    def __init__(self, operation: str, reason: str, retryable: bool):
        super().__init__(f"git {operation} {reason}")
        self.retryable = retryable


def remote_git(operation: str, *args: str, root: Path | None = None) -> str:
    """Bound retries within the original clone budget, including backoff."""
    deadline = time.monotonic() + (180 if root else 30)
    http1 = False
    env = dict(os.environ, GIT_TERMINAL_PROMPT="0", LC_ALL="C")
    for attempt, delay in enumerate((0, 3, 10), 1):
        if delay:
            time.sleep(delay)
        command = ["git"]
        if http1:
            command.extend(["-c", "http.version=HTTP/1.1"])
        command.extend([operation, *args])
        if root:
            target = root / f"source-{attempt}"
            command.append(str(target))
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise GitFailure(operation, "deadline exceeded", False)
        try:
            result = subprocess.run(
                command, capture_output=True, env=env, text=True, errors="replace",
                timeout=min(remaining, 90 if root else 10), check=False,
            )
        except subprocess.TimeoutExpired:
            failure = GitFailure(operation, "timeout", True)
        else:
            if result.returncode == 0:
                return str(target) if root else result.stdout.strip()
            stderr = result.stderr.lower()
            label, retry = next(
                ((name, transient) for name, transient, patterns in GIT_ERRORS
                 if any(pattern in stderr for pattern in patterns)),
                ("unclassified", False),
            )
            http1 = http1 or label == "http2"
            failure = GitFailure(operation, f"exited {result.returncode} ({label})", retry)
        print(f"{failure}, attempt {attempt}/3", file=sys.stderr)
        if not failure.retryable or attempt == 3 or deadline - time.monotonic() <= (3 if attempt == 1 else 10):
            raise failure
    raise AssertionError("unreachable")


def run(*args: str, cwd: Path | None = None, timeout: int = 300, raw: bool = False) -> str:
    result = subprocess.run(
        args, cwd=cwd, text=True, capture_output=True, timeout=timeout,
        check=False,
    )
    if result.returncode:
        # Command output may contain credentials or user data.
        raise RuntimeError(f"{args[0]} {args[1] if len(args) > 1 else ''} exited {result.returncode}")
    return result.stdout if raw else result.stdout.strip()


def compose(*args: str, override: Path | None = None, timeout: int = 300) -> str:
    command = ["docker", "compose", "-f", str(PROJECT / "docker-compose.yml")]
    if override:
        command += ["-f", str(override)]
    return run(*command, *args, cwd=PROJECT, timeout=timeout)


def container_image(service: str) -> str:
    container = compose("ps", "-q", service)
    if not container:
        raise RuntimeError(f"{service} container is missing")
    return run("docker", "inspect", "-f", "{{.Image}}", container)


def image_override(path: Path, image: str) -> None:
    # A validated Docker image reference contains no YAML control characters.
    if not image or any(ch not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789:._-/@" for ch in image):
        raise ValueError("invalid image reference")
    path.write_text(
        f'services:\n  bot:\n    image: "{image}"\n  backup:\n    image: "{image}"\n',
        encoding="utf-8",
    )


def health_status() -> tuple[bool, str]:
    for service in ("bot", "backup"):
        container = compose("ps", "-q", service)
        if not container:
            return False, f"{service}: container missing"
        state = run("docker", "inspect", "-f", "{{.State.Running}} {{.State.Restarting}} {{.State.ExitCode}}", container)
        if not state.startswith("true false "):
            return False, f"{service}: state={state[:80]}"
    # Confirm the new bot can read the mounted database and its schema.
    try:
        compose(
            "exec", "-T", "bot", "python", "-c",
            "import sqlite3; from pathlib import Path; from app.config import DB_PATH; "
            "assert Path('/tmp/night-bot-ready').is_file(); "
            "c=sqlite3.connect(Path(DB_PATH).as_uri()+'?mode=ro',uri=True); "
            "assert c.execute('PRAGMA integrity_check').fetchone()[0]=='ok'; "
            "c.execute('SELECT COUNT(*) FROM subscriptions').fetchone(); c.close()",
            timeout=60,
        )
    except Exception as exc:
        return False, f"bot: polling readiness or database check failed ({type(exc).__name__})"
    return True, "ok"


def healthy() -> bool:
    return health_status()[0]


def report_failure(commit: str, stage: str, rollback: str, reason: str = "") -> None:
    body = (
        f"Automatic deployment of `{commit[:12]}` failed on LXC 122.\n\n"
        f"Stage: `{stage}`\nReason: {reason[:160] or 'unknown'}\nRollback: {rollback}\n"
        "The updater kept or restored the previous Docker image. "
        "Inspect the host journal and deployment artifacts for details.\n"
    )
    PENDING.parent.mkdir(parents=True, exist_ok=True)
    PENDING.write_text(body, encoding="utf-8")
    submit_pending_report()


def submit_pending_report() -> None:
    """Reuse even closed reports: acknowledging an incident must stop its spam."""
    try:
        body = PENDING.read_text(encoding="utf-8")
        commit_match = re.search(r"Automatic deployment of `([^`]+)`", body)
        stage_match = re.search(r"Stage: `([^`]+)`", body)
        if not commit_match or not stage_match:
            raise ValueError("Invalid pending report")
        title = f"Auto-update failed: {commit_match[1][:12]} ({stage_match[1]})"
        matches = json.loads(run(
            "gh", "issue", "list", "-R", REPOSITORY, "--state", "all",
            "--search", f'"{title}" in:title', "--limit", "100", "--json", "number,title",
            timeout=60,
        ))
        if any(item["title"] == title for item in matches):
            PENDING.unlink(missing_ok=True)
            return
        run(
            "gh", "issue", "create", "-R", REPOSITORY,
            "--title", title,
            "--body-file", str(PENDING), timeout=60,
        )
    except Exception:
        print(f"GitHub Issue submission failed; report saved at {PENDING}", file=sys.stderr)
    else:
        PENDING.unlink(missing_ok=True)


def check_space() -> None:
    minimum_mib = int(os.environ.get("NIGHT_BOT_MIN_FREE_MIB", "0"))
    if minimum_mib < 0:
        raise ValueError("NIGHT_BOT_MIN_FREE_MIB must be non-negative")
    if minimum_mib == 0:
        return
    docker_root = Path(run("docker", "info", "--format", "{{.DockerRootDir}}"))
    if not docker_root.is_absolute():
        raise RuntimeError("Docker data directory unavailable")
    for label, directory in (("project", PROJECT), ("docker", docker_root),
                             ("temporary", Path(tempfile.gettempdir()))):
        free_mib = shutil.disk_usage(directory).free // (1024 ** 2)
        if free_mib < minimum_mib:
            raise RuntimeError(f"{label} filesystem: {free_mib} MiB free, need {minimum_mib} MiB")


def save_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
        temporary = Path(out.name)
        json.dump(state, out)
    try:
        temporary.chmod(0o644)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def tracked_runtime(previous: dict, running_image: str) -> bool:
    deployed = previous.get("commit", "")
    image = previous.get("image", "")
    if not re.fullmatch(r"[a-f0-9]{40}", deployed) or image != f"night-fun-drug-bot:candidate-{deployed[:12]}":
        return False
    try:
        return run("docker", "image", "inspect", "--format", "{{.Id}}", image) == running_image
    except (RuntimeError, subprocess.TimeoutExpired):
        return False


def documentation_only(source: Path, previous: dict, running_image: str, target: str) -> bool:
    if not tracked_runtime(previous, running_image):
        return False
    deployed = previous["commit"]
    try:
        run("git", "fetch", "--no-tags", "--depth=1", "origin", deployed, cwd=source, timeout=30)
        changed = run("git", "diff", "--no-renames", "--name-only", "-z", deployed, target, "--", cwd=source, raw=True)
    except (RuntimeError, subprocess.TimeoutExpired):
        return False
    return all(
        path in {"README.md", "README.en.md", "CHANGELOG.md", "LICENSE"}
        or re.fullmatch(r"docs/(?:[A-Za-z0-9_-]+/)*[A-Za-z0-9_.-]+\.md", path)
        or re.fullmatch(r"assets/branding/[A-Za-z0-9_-]+\.svg", path)
        for path in changed.split("\0") if path
    )


def retire_image(tag: str, protected: set[str], *, protected_tags: set[str] = frozenset()) -> None:
    if tag in protected_tags or not re.fullmatch(r"night-fun-drug-bot:candidate-[0-9a-f]{12}", tag):
        return
    try:
        identity = run("docker", "image", "inspect", "--format", "{{.Id}}", tag)
        if identity and identity not in protected and not run("docker", "ps", "-aq", "--filter", f"ancestor={identity}"):
            run("docker", "image", "rm", tag, timeout=30)
    except Exception:
        print("Old candidate retained", file=sys.stderr)


def monitor_candidate() -> None:
    container = compose("ps", "-q", "bot")
    if not container:
        raise RuntimeError("bot missing after switch")
    for _ in range(6):
        time.sleep(30)
        state = run("docker", "inspect", "-f", "{{.State.Running}} {{.RestartCount}}", container, timeout=10)
        if state != "true 0":
            raise RuntimeError("candidate stopped or restarted during probation")
    ok, reason = health_status()
    if not ok:
        raise RuntimeError(reason)


def locked_deploy() -> None:
    import fcntl

    with (PROJECT / ".host-update.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        status = PROJECT / "logs" / "update-status.json"
        request = status.with_name("update-request")
        requested = request.is_file()
        if requested:
            save_state(status, {"status": "running"})
            request.unlink(missing_ok=True)
        try:
            deploy(started=time.monotonic(), request_status=status if requested else None)
        except Exception:
            if requested:
                try:
                    if json.loads(status.read_text(encoding="utf-8"))["status"] == "running":
                        save_state(status, {"status": "failed"})
                except (OSError, ValueError, KeyError):
                    print("Could not save update status", file=sys.stderr)
            raise
        else:
            if requested:
                save_state(status, {"status": "success"})


def deploy(*, started: float | None = None, request_status: Path | None = None) -> None:
    if PENDING.exists():
        submit_pending_report()
    old_bot = container_image("bot")
    old_backup = container_image("backup")
    old_commit = ""
    previous = {}
    if STATE.exists():
        previous = json.loads(STATE.read_text(encoding="utf-8"))
        old_commit = str(previous.get("commit", ""))
    blocked = PROJECT / ".failed-candidate"
    commit = "unknown"
    stage = "clone"
    attempted_switch = False
    built_image = None
    rollback_status = "old containers remained running"
    with tempfile.TemporaryDirectory(prefix="night-bot-update-") as temp:
        root = Path(temp)
        candidate_override = root / "candidate.yml"
        rollback_override = root / "rollback.yml"
        try:
            if old_commit:
                stage = "ls-remote"
                remote = remote_git("ls-remote", "--exit-code", SOURCE_URL, "refs/heads/main")
                if blocked.is_file() and remote.split() == [blocked.read_text().strip(), "refs/heads/main"] and healthy():
                    if request_status is not None:
                        raise RuntimeError("candidate previously rolled back")
                    return
                observed = previous.get("observed_commit", old_commit)
                if (remote.split() == [observed, "refs/heads/main"] and healthy()
                        and (observed == old_commit or tracked_runtime(previous, old_bot))):
                    return
            stage = "clone"
            source = Path(remote_git("clone", "--depth", "1", "--branch", "main", SOURCE_URL, root=root))
            commit = run("git", "rev-parse", "HEAD", cwd=source)
            if commit == old_commit and healthy():
                return
            if documentation_only(source, previous, old_bot, commit) and healthy():
                save_state(STATE, {**previous, "observed_commit": commit})
                return
            image = f"night-fun-drug-bot:candidate-{commit[:12]}"
            if blocked.is_file() and blocked.read_text().strip() == commit and healthy():
                if request_status is not None:
                    raise RuntimeError("candidate previously rolled back")
                print("Skipping previously rolled back candidate")
                return
            stage = "disk"
            check_space()
            stage = "build"
            run("docker", "build", "--build-arg", f"NIGHT_BOT_IMAGE_SHA={commit}",
                "-t", image, str(source), timeout=900)
            built_image = image
            stage = "preflight"
            run("docker", "run", "--rm", "--entrypoint", "python", image,
                "-m", "compileall", "-q", "app", "bot.py", "scripts", timeout=120)
            run("docker", "run", "--rm", "--entrypoint", "python", image,
                "scripts/check_imports.py", timeout=120)
            stage = "database_backup"
            image_override(candidate_override, image)
            # Use the script from the candidate image. The long-lived backup
            # container can still have an older CLI and keeps its daily schedule.
            compose("run", "--rm", "--no-deps", "-T", "backup", "python", "scripts/backup_sqlite.py",
                    "--output-dir", "/app/backups", "--verify-restore", "--keep", "7",
                    override=candidate_override, timeout=180)
            # The installed systemd unit has a 1200 s timeout. Reserve time for rollback.
            if started is not None and time.monotonic() - started > 480:
                raise RuntimeError("insufficient time left for safe switch and rollback")
            stage = "switch"
            attempted_switch = True
            compose("up", "-d", "--no-build", "--force-recreate", "--timeout", "60", "bot",
                    override=candidate_override, timeout=180)
            stage = "health"
            time.sleep(30)
            candidate_ok, candidate_reason = health_status()
            if not candidate_ok:
                raise RuntimeError(candidate_reason)
            stage = "probation"
            monitor_candidate()
            # The host timer must pick up future updater fixes as well.
            source_script = source / "scripts" / "host_update.py"
            target_script = PROJECT / "scripts" / "host_update.py"
            if source_script.is_file() and target_script.parent.is_dir():
                replacement = target_script.with_suffix(".py.new")
                shutil.copy2(source_script, replacement)
                os.replace(replacement, target_script)
            save_state(STATE, {"commit": commit, "observed_commit": commit,
                               "image": image, "previous": previous.get("image", "")})
            attempted_switch = False
            try:
                blocked.unlink(missing_ok=True)
                retire_image(str(previous.get("previous", "")), {old_bot, old_backup, container_image("bot")})
            except Exception:
                print("Skipping post-deployment cleanup", file=sys.stderr)
            print(f"Deployed {commit[:12]}")
        except Exception as exc:
            failure_reason = str(exc)[:160]
            if attempted_switch:
                stage_at_failure = stage
                try:
                    # Preserve each old image independently if they differed.
                    image_override(rollback_override, old_bot)
                    if old_backup != old_bot:
                        content = rollback_override.read_text(encoding="utf-8")
                        rollback_override.write_text(
                            content.replace(f'backup:\n    image: "{old_bot}"',
                                            f'backup:\n    image: "{old_backup}"'), encoding="utf-8")
                    compose("up", "-d", "--no-build", "--force-recreate", "--timeout", "60", "bot",
                            override=rollback_override, timeout=180)
                    time.sleep(10)
                    rollback_status = "previous images restarted" if healthy() else "rollback attempted; health check failed"
                except Exception:
                    rollback_status = "rollback command failed; manual intervention required"
                if stage_at_failure in ("health", "probation") and rollback_status == "previous images restarted":
                    blocked.write_text(commit, encoding="ascii")
                stage = stage_at_failure
            if built_image and (not attempted_switch or rollback_status == "previous images restarted"):
                retire_image(built_image, {old_bot, old_backup}, protected_tags={
                    previous.get("image", ""), previous.get("previous", ""),
                })
            if request_status is not None:
                try:
                    save_state(request_status, {"status": "rollback" if rollback_status == "previous images restarted" else "failed"})
                except OSError:
                    print("Could not save update status", file=sys.stderr)
            report_failure(commit, stage, rollback_status, failure_reason)
            raise


if __name__ == "__main__":
    try:
        locked_deploy()
    except Exception as exc:
        print(f"Update failed: {type(exc).__name__}", file=sys.stderr)
        raise SystemExit(1) from None

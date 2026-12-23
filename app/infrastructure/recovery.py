"""Docker process recovery. No tokens, executable objects or media in snapshots."""
import asyncio
import json
import logging
import os
from pathlib import Path
import sqlite3
import tempfile
import threading
import time

logger = logging.getLogger(__name__)


def check_database(database):
    path = Path(database)
    if path.is_file():
        connection = sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)
        try:
            if connection.execute("PRAGMA quick_check").fetchone() != ("ok",):
                raise RuntimeError("SQLite quick_check failed")
        finally:
            connection.close()


def watch_loop(loop, timeout=120):
    """Only a frozen event loop should trigger Docker restart, never a network outage."""
    done = threading.Event()

    def monitor():
        while not done.wait(10):
            alive = threading.Event()
            if loop.is_closed():
                return
            loop.call_soon_threadsafe(alive.set)
            if not alive.wait(timeout) and not done.is_set() and loop.is_running():
                logger.critical("Event loop stalled, exiting for Docker restart")
                os._exit(75)

    threading.Thread(target=monitor, daemon=True, name="loop-watchdog").start()
    return done


def save(path, payload):
    path = Path(path)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as out:
            temp = Path(out.name)
            json.dump(payload, out)
        os.replace(temp, path)
    except (OSError, ValueError, TypeError):
        logger.exception("Cannot checkpoint runtime state")
        if temp:
            temp.unlink(missing_ok=True)


def load(path):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        logger.warning("Ignoring unreadable runtime state")
    return []


def search_snapshot(states):
    now, wall = time.monotonic(), time.time()
    return [
        [uid, wall - (now - state["last_used"]), state["tags"], list(state["blacklist"]),
         state["current_pid"], list(state["used_posts"])]
        for uid, state in states.items() if now - state["last_used"] < 1800
    ]


def restore_search(path, states):
    for record in load(path)[:2000]:
        try:
            uid, saved, tags, blacklist, pid, posts = record
            age = time.time() - saved
            if isinstance(uid, int) and isinstance(tags, str) and isinstance(pid, int) and 0 <= age < 1800:
                states[uid] = dict(last_used=time.monotonic() - age, tags=tags, blacklist=set(blacklist),
                                   current_pid=pid, used_posts=set(posts))
        except (TypeError, ValueError):
            continue


async def checkpoint_search(path, states, stop):
    while not stop.is_set():
        try:
            await asyncio.wait_for(stop.wait(), timeout=30)
        except asyncio.TimeoutError:
            pass
        await asyncio.to_thread(save, path, search_snapshot(states))

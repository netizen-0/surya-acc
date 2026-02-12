from telethon import TelegramClient
from telethon.sessions import MemorySession
from config import API_ID, API_HASH, BOT_TOKEN
import sys
import os
import sqlite3
import atexit

# Check config basic validation
if API_ID == 1234567 or not API_HASH or not BOT_TOKEN:
    print("Missing config. Set API_ID, API_HASH, and BOT_TOKEN (environment variables recommended).")
    sys.exit()

# Best-effort single-instance lock to prevent double replies and sqlite session contention.
_lock_file = None

def _acquire_instance_lock():
    global _lock_file
    lock_path = os.path.join(os.path.dirname(__file__), ".bot_instance.lock")
    _lock_file = open(lock_path, "w", encoding="utf-8")
    try:
        if os.name == "nt":
            import msvcrt  # type: ignore
            msvcrt.locking(_lock_file.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl  # type: ignore
            fcntl.flock(_lock_file.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        try:
            _lock_file.close()
        except Exception:
            pass
        print("Another bot instance is already running. Exiting to prevent duplicate replies.")
        sys.exit(0)

    try:
        _lock_file.seek(0)
        _lock_file.truncate()
        _lock_file.write(str(os.getpid()))
        _lock_file.flush()
    except Exception:
        pass

def _release_instance_lock():
    global _lock_file
    if not _lock_file:
        return
    try:
        if os.name == "nt":
            import msvcrt  # type: ignore
            _lock_file.seek(0)
            msvcrt.locking(_lock_file.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl  # type: ignore
            fcntl.flock(_lock_file.fileno(), fcntl.LOCK_UN)
    except Exception:
        pass
    try:
        _lock_file.close()
    except Exception:
        pass
    _lock_file = None

_acquire_instance_lock()
atexit.register(_release_instance_lock)

# Initialize Client
# We use .start() here which connects.
# Note: For bots, a persistent sqlite session file isn't strictly required and can sometimes lock on Windows
# (e.g. if multiple instances run). We default to file-session, with a safe fallback to MemorySession.
SESSION_NAME = os.getenv("TELETHON_SESSION_NAME", "bot_session")
FORCE_MEMORY = (os.getenv("TELETHON_FORCE_MEMORY_SESSION", "").strip().lower() in ("1", "true", "yes", "on"))

def _start_client(base_session):
    c = TelegramClient(base_session, API_ID, API_HASH)
    try:
        return c.start(bot_token=BOT_TOKEN)
    except Exception:
        try:
            c.disconnect()
        except Exception:
            pass
        raise

try:
    base_session = MemorySession() if FORCE_MEMORY else SESSION_NAME
    client = _start_client(base_session)
except sqlite3.OperationalError as e:
    if "database is locked" in str(e).lower() and not FORCE_MEMORY:
        client = _start_client(MemorySession())
    else:
        raise
client.parse_mode = 'md'
client.flood_sleep_threshold = 60


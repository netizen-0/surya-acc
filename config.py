# Config.py
# Fill in your details below

# Fill in your details below

import os
from urllib.parse import urlparse, urlunparse

def _load_dotenv(dotenv_path: str) -> None:
    """
    Tiny .env loader (no external dependency).
    Only sets keys that are not already present in the environment.
    """
    try:
        if not os.path.exists(dotenv_path):
            return
        with open(dotenv_path, "r", encoding="utf-8") as f:
            for raw in f:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except Exception:
        # Never crash config load due to dotenv parsing.
        return

_load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))

# Optional local override (kept out of git).
# Create `config_local.py` by copying `config_local.py.example`.
try:
    import config_local as _config_local  # type: ignore
except Exception:
    _config_local = None

# IMPORTANT:
# Do NOT hardcode real credentials here. Prefer environment variables or `config_local.py`.
# (Heroku/Render/etc: Config Vars / Environment Variables)
def _get_env_int(key: str, default: int) -> int:
    val = os.getenv(key)
    if val is None:
        return default
    val = str(val).strip()
    if not val:
        return default
    try:
        return int(val)
    except Exception:
        return default

def _get_env_str(key: str, default: str) -> str:
    val = os.getenv(key)
    if val is None:
        return default
    val = str(val).strip()
    if not val:
        return default
    return val

def _coerce_int(value, default: int) -> int:
    try:
        if value is None:
            return default
        if isinstance(value, str) and not value.strip():
            return default
        return int(value)
    except Exception:
        return default

def _coerce_str(value, default: str) -> str:
    try:
        if value is None:
            return default
        if isinstance(value, str):
            v = value.strip()
            return v if v else default
        return str(value)
    except Exception:
        return default

def _ensure_mongo_dbname(uri: str, default_db: str = "shop_bot") -> str:
    """
    Ensure Mongo URI contains a default database name to avoid
    "No default database name defined or provided."
    """
    if not uri:
        return uri
    try:
        parsed = urlparse(uri)
        if not parsed.scheme.startswith("mongodb"):
            return uri
        path = parsed.path or ""
        if path in ("", "/"):
            parsed = parsed._replace(path=f"/{default_db}")
            return urlunparse(parsed)
        return uri
    except Exception:
        return uri

API_ID = _get_env_int("API_ID", 33351868)
API_HASH = _get_env_str("API_HASH", "9ad28d535f34ca7601236e64abc1d6c1")
BOT_TOKEN = _get_env_str("BOT_TOKEN", "8345281309:AAEpSOM8DnpJyYZVmRaq2mMDUF38Ap8QadU")

if _config_local:
    API_ID = _coerce_int(getattr(_config_local, "API_ID", API_ID), API_ID)
    API_HASH = _coerce_str(getattr(_config_local, "API_HASH", API_HASH), API_HASH)
    BOT_TOKEN = _coerce_str(getattr(_config_local, "BOT_TOKEN", BOT_TOKEN), BOT_TOKEN)

# Admin User IDs (list of integers)
# Replace these with your own Telegram User ID (get it from @userinfobot)
_admins_env = os.getenv("ADMINS", "")
ADMINS = [int(x) for x in _admins_env.split(",") if x.strip().isdigit()] or [8446948285, 8142844034]

# Default account password used when stock items don't include one
DEFAULT_ACCOUNT_PASSWORD = os.getenv("DEFAULT_ACCOUNT_PASSWORD", "BMW")

# Database File
DB_FILE = os.getenv("DB_FILE", "shop.db")
# MongoDB URI (If set, uses MongoDB instead of SQLite)
# Example: "mongodb+srv://user:pass@cluster.mongodb.net/?retryWrites=true&w=majority"
# Set this via environment variable or config_local.py
# Example:
# MONGO_URI = "mongodb+srv://user:pass@cluster.mongodb.net/shop_bot?appName=Cluster0"
MONGO_URI = _get_env_str("MONGO_URI", "")
if _config_local:
    MONGO_URI = _coerce_str(getattr(_config_local, "MONGO_URI", MONGO_URI), MONGO_URI)
MONGO_URI = _ensure_mongo_dbname(MONGO_URI)
# TLS settings for MongoDB
# Set MONGO_TLS_ALLOW_INVALID = True only for temporary troubleshooting.
MONGO_TLS_ALLOW_INVALID = os.getenv("MONGO_TLS_ALLOW_INVALID", "True").lower() == "true"
# Optional: custom CA file path. Leave empty to use certifi bundle.
MONGO_TLS_CA_FILE = os.getenv("MONGO_TLS_CA_FILE", "")



# Currency Settings
CURRENCY = os.getenv("CURRENCY", "\u20b9")  # User wants INR default
USD_SYMBOL = os.getenv("USD_SYMBOL", "\U0001F4B2")
EXCHANGE_RATE = int(os.getenv("EXCHANGE_RATE", "90"))  # 1 USD = 90 INR

# Payment Details
payment_config = {
    # UPI (INR)
    "UPI": os.getenv("UPI_ID", "ani21mesh@upi"),

    # Crypto deposits (defaults can be overridden by env vars)
    "USDT_TRC20": os.getenv("USDT_TRC20", "TQUdPCYd1PGqi62RtXnWbu6TgLjDqaLotY"),
    "USDT_BEP20": os.getenv("USDT_BEP20", "0x9f222D3D3D15aF82fa8CA47A9E1f7Ff7d9223D23"),
    "USDT_POLYGON": os.getenv("USDT_POLYGON", "0x9f222D3D3D15aF82fa8CA47A9E1f7Ff7d9223D23"),

    # TON
    "TON_ADDRESS": os.getenv("TON_ADDRESS", "EQAj7vKLbaWjaNbAuAKP1e1HwmdYZ2vJ2xtWU8qq3JafkfxF"),
    "TON_MEMO_TAG": os.getenv("TON_MEMO_TAG", "1438321"),

    # Back-compat alias (some older code may read this)
    "USDT": os.getenv("USDT_TRC20", "TQUdPCYd1PGqi62RtXnWbu6TgLjDqaLotY"),
}

# Logs
LOG_CHANNEL_ID = int(os.getenv("LOG_CHANNEL_ID", "-1003883091232"))  # Using Group for all logs (Topics)
SOLD_LOG_GROUP_ID = int(os.getenv("SOLD_LOG_GROUP_ID", "-1003883091232"))

# Force Join Channels (List of Channel IDs or Usernames)
# Users must join ALL these channels to send messages in ANY group the bot is in.
# Example: FORCE_JOIN_CHANNELS = [-1001234567890, "channelusername"]
_fj_env = os.getenv("FORCE_JOIN_CHANNELS", "")
FORCE_JOIN_CHANNELS = [int(x) if x.strip().lstrip("-").isdigit() else x.strip() for x in _fj_env.split(",") if x.strip()] or []

"""Proxima Agent configuration."""
import json
import os

LOCAL_HOST = os.environ.get("PROXIMA_HOST", "127.0.0.1")

CDP_PORT = int(os.environ.get("PROXIMA_CDP_PORT", "9222"))
CDP_URL = f"http://{LOCAL_HOST}:{CDP_PORT}"

WORKSPACE_DIR = os.environ.get(
    "PROXIMA_WORKSPACE",
    os.path.join(os.path.expanduser("~"), "Proxima"),
)

MEMORY_DB_PATH = os.path.join(os.path.expanduser("~"), ".proxima-agent", "memory.db")
CONFIG_PATH = os.path.join(os.path.expanduser("~"), ".proxima-agent", "config.json")

DEFAULT_CONFIG = {
    "max_exec_output_chars": 15000,
}


def normalize_localhost(url: str) -> str:
    """Normalizes localhost URLs to 127.0.0.1."""
    if not url:
        return url
    return (
        url.replace("http://localhost:", f"http://{LOCAL_HOST}:")
           .replace("https://localhost:", f"https://{LOCAL_HOST}:")
           .replace("ws://localhost:", f"ws://{LOCAL_HOST}:")
    )


def get_workspace_dir() -> str:
    """Returns the agent workspace directory, creating it if needed."""
    try:
        os.makedirs(WORKSPACE_DIR, exist_ok=True)
        return WORKSPACE_DIR
    except Exception:
        return os.path.expanduser("~")


def load_config() -> dict:
    """Loads optional overrides from ~/.proxima-agent/config.json."""
    config = DEFAULT_CONFIG.copy()
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                user_config = json.load(f)
            if isinstance(user_config, dict):
                config.update(user_config)
        except Exception:
            pass
    return config


def save_config(config: dict) -> None:
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2)


def get_limit(key: str, default: int) -> int:
    """Reads an integer limit from configuration, falling back to a default value on error."""
    try:
        cfg = load_config()
        v = int(cfg.get(key, default))
        return v if v > 0 else default
    except Exception:
        return default

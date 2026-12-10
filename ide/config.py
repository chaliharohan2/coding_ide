"""Configuration, read from environment variables (optionally from a .env file)."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_dotenv() -> None:
    env_file = ROOT / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv()


def _bool(name: str, default: bool | None) -> bool | None:
    raw = os.environ.get(name)
    if raw is None or raw == "":
        return default
    return raw.lower() in ("1", "true", "yes", "on")


# --- the application being maintained ---
APP_DIR = Path(os.environ.get("APP_DIR", ROOT / "taskapp")).resolve()
APP_PORT = int(os.environ.get("APP_PORT", "5001"))
CHECK_PORT = int(os.environ.get("CHECK_PORT", "5002"))
# command used to start the app; {port} is substituted
APP_CMD = os.environ.get(
    "APP_CMD", "{python} -m uvicorn server:app --host 127.0.0.1 --port {port}"
)

# --- the IDE itself ---
IDE_HOST = os.environ.get("IDE_HOST", "127.0.0.1")
IDE_PORT = int(os.environ.get("IDE_PORT", "8080"))
HISTORY_DIR = Path(os.environ.get("HISTORY_DIR", ROOT / ".ide_history")).resolve()

# --- the local model (any OpenAI-compatible server: vLLM, llama.cpp, Ollama...) ---
# LLM_PROVIDER: "openai" (real server) or "mock" (scripted dummy for demos/tests)
LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "openai")
LLM_BASE_URL = os.environ.get("LLM_BASE_URL") or os.environ.get("VLLM_SERVER_URL", "http://127.0.0.1:8000")
LLM_API_KEY = os.environ.get("LLM_API_KEY") or os.environ.get("VLLM_SERVER_API_KEY", "")
LLM_MODEL = os.environ.get("LLM_MODEL") or os.environ.get("MODEL_NAME", "")
LLM_TEMPERATURE = float(os.environ.get("LLM_TEMPERATURE", "0.2"))
LLM_MAX_TOKENS = int(os.environ.get("LLM_MAX_TOKENS", "4096"))
LLM_TIMEOUT = float(os.environ.get("LLM_TIMEOUT", "600"))
# Qwen3 "thinking". None = leave the server default alone.
LLM_ENABLE_THINKING = _bool("LLM_ENABLE_THINKING", None)

# --- agent behaviour ---
MAX_STEPS = int(os.environ.get("AGENT_MAX_STEPS", "16"))
MAX_FIX_ATTEMPTS = int(os.environ.get("AGENT_MAX_FIX_ATTEMPTS", "3"))
# If all source files together are smaller than this, they are put straight
# into the prompt so the model doesn't need to spend steps reading them.
INLINE_SOURCE_BUDGET = int(os.environ.get("INLINE_SOURCE_BUDGET", "60000"))
# Headless-browser check for JavaScript errors (needs `pip install playwright`).
BROWSER_CHECK = _bool("BROWSER_CHECK", True)
CHROMIUM_PATH = os.environ.get("CHROMIUM_PATH", "")

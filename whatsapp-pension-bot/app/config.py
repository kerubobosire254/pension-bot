"""Configuration, loaded from environment variables.

Nothing secret is hard-coded. On Render these are set as environment
variables in the service dashboard; locally they come from a .env file.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def _env_int(name: str, default: int) -> int:
    raw = _env(name)
    try:
        return int(raw) if raw else default
    except ValueError:
        return default


def _env_bool(name: str, default: bool = False) -> bool:
    raw = _env(name).lower()
    if not raw:
        return default
    return raw in {"1", "true", "yes", "on"}


def _load_dotenv() -> None:
    """Minimal .env loader so local runs don't need extra dependencies."""
    path = Path(__file__).resolve().parent.parent / ".env"
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        os.environ.setdefault(key, value)


_load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    # --- WhatsApp Cloud API ---
    whatsapp_token: str = _env("WHATSAPP_TOKEN")
    phone_number_id: str = _env("WHATSAPP_PHONE_NUMBER_ID")
    verify_token: str = _env("WHATSAPP_VERIFY_TOKEN", "change-me")
    app_secret: str = _env("WHATSAPP_APP_SECRET")
    graph_version: str = _env("GRAPH_API_VERSION", "v21.0")

    # Meta only allows free-form messages within 24 hours of the member's last
    # message. That is fine for the chat itself, but a one-time code sent to a
    # DIFFERENT number on record needs an approved authentication template.
    # Leave blank for the demo (where both numbers are the same); set it for production.
    otp_template_name: str = _env("OTP_TEMPLATE_NAME")
    otp_template_language: str = _env("OTP_TEMPLATE_LANGUAGE", "en_US")

    # --- Scheme identity (deliberately unbranded) ---
    scheme_name: str = _env("SCHEME_NAME", "Personal Pension Scheme")
    scheme_short_name: str = _env("SCHEME_SHORT_NAME", "the Scheme")
    support_line: str = _env("SUPPORT_LINE", "your scheme administrator")
    currency: str = _env("CURRENCY", "KES")

    # --- Storage ---
    db_path: str = _env("DB_PATH", str(BASE_DIR / "data" / "pension.db"))
    statement_dir: str = _env("STATEMENT_DIR", "/tmp/statements")

    # --- Security / session policy ---
    otp_ttl_seconds: int = _env_int("OTP_TTL_SECONDS", 300)
    otp_length: int = _env_int("OTP_LENGTH", 6)
    max_otp_attempts: int = _env_int("MAX_OTP_ATTEMPTS", 3)
    max_otp_sends_per_hour: int = _env_int("MAX_OTP_SENDS_PER_HOUR", 3)
    session_ttl_seconds: int = _env_int("SESSION_TTL_SECONDS", 900)
    verify_signature: bool = _env_bool("VERIFY_SIGNATURE", True)

    # --- Development aids ---
    # When true the OTP is also echoed into the chat. Useful while the
    # number on record is not a WhatsApp-verified test recipient.
    dev_echo_otp: bool = _env_bool("DEV_ECHO_OTP", False)
    log_level: str = _env("LOG_LEVEL", "INFO")

    @property
    def configured(self) -> bool:
        return bool(self.whatsapp_token and self.phone_number_id)


settings = Settings()

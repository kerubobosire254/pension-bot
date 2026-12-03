"""Small shared helpers: time, money, phone numbers, masking, OTP hashing."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

# East Africa Time. Members read dates in their own time, not UTC.
EAT = timezone(timedelta(hours=3))


def now() -> datetime:
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return now().isoformat()


def now_eat() -> datetime:
    return now().astimezone(EAT)


def iso_plus(seconds: int) -> str:
    return (now() + timedelta(seconds=seconds)).isoformat()


def parse_iso(value: str) -> datetime:
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def is_expired(iso_value: str) -> bool:
    return now() >= parse_iso(iso_value)


def money(amount: float, currency: str = "KES") -> str:
    """1234567.5 -> 'KES 1,234,567.50'"""
    return f"{currency} {amount:,.2f}"


def plain_money(amount: float) -> str:
    return f"{amount:,.2f}"


def normalise_phone(raw: str) -> str:
    """Reduce any Kenyan number form to WhatsApp's wa_id form: 2547XXXXXXXX."""
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("0"):
        digits = "254" + digits[1:]
    elif digits.startswith("7") or digits.startswith("1"):
        if len(digits) == 9:
            digits = "254" + digits
    return digits


def mask_phone(phone: str) -> str:
    """2547XXXXXX34 -> '+254 7** *** *34' — enough to recognise, not to read."""
    digits = normalise_phone(phone)
    if len(digits) < 4:
        return "your number on record"
    return f"+{digits[:4]}{'*' * max(0, len(digits) - 6)}{digits[-2:]}"


def mask_id(national_id: str) -> str:
    if len(national_id) <= 3:
        return "*" * len(national_id)
    return "*" * (len(national_id) - 3) + national_id[-3:]


def generate_otp(length: int = 6) -> str:
    return "".join(str(secrets.randbelow(10)) for _ in range(length))


def hash_otp(code: str, phone: str) -> str:
    """OTP codes are never stored in clear text."""
    return hashlib.sha256(f"{phone}:{code}".encode("utf-8")).hexdigest()


def otp_matches(code: str, phone: str, stored_hash: str) -> bool:
    return hmac.compare_digest(hash_otp(code, phone), stored_hash)


def clean_input(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def looks_like_national_id(text: str) -> bool:
    """Kenyan national IDs: 7-9 digits."""
    digits = re.sub(r"\D", "", text or "")
    return 7 <= len(digits) <= 9 and digits == text.replace(" ", "")


def looks_like_member_number(text: str) -> bool:
    return bool(re.fullmatch(r"[A-Za-z]{2,6}[-/ ]?\d{3,8}", clean_input(text)))


def canonical_member_number(text: str) -> str:
    return re.sub(r"[-/ ]", "", clean_input(text)).upper()

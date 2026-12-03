"""Member verification: identifier lookup, OTP issue and check, session lifecycle.

Policy, all configurable in app/config.py:
  * the OTP always goes to the phone number held on record, never to whatever
    number happens to be chatting — that is the whole point of the check;
  * codes are stored hashed, expire after 5 minutes, and allow 3 attempts;
  * a verified session lasts 15 minutes of use, then verification repeats.
"""

from __future__ import annotations

from dataclasses import dataclass

from .config import settings
from .db import cursor, log_event
from .providers import Member, provider
from .util import (
    generate_otp,
    hash_otp,
    is_expired,
    iso_plus,
    now_iso,
    otp_matches,
    parse_iso,
    now,
)

# Conversation states for a not-yet-verified number.
STATE_AWAIT_IDENTIFIER = "AWAIT_IDENTIFIER"
STATE_AWAIT_OTP = "AWAIT_OTP"


@dataclass
class OtpIssue:
    ok: bool
    member: Member | None = None
    code: str | None = None
    reason: str = ""


# ----------------------------------------------------------------- pending state
def get_pending_state(phone: str) -> str | None:
    with cursor() as cur:
        cur.execute("SELECT state FROM pending WHERE phone = ?", (phone,))
        row = cur.fetchone()
    return row["state"] if row else None


def set_pending_state(phone: str, state: str) -> None:
    with cursor() as cur:
        cur.execute(
            """INSERT INTO pending (phone, state, updated_at) VALUES (?, ?, ?)
               ON CONFLICT(phone) DO UPDATE SET state = excluded.state,
                                                updated_at = excluded.updated_at""",
            (phone, state, now_iso()),
        )


def get_pending_member(phone: str) -> str | None:
    """Which member a still-unverified number is trying to reach."""
    with cursor() as cur:
        cur.execute("SELECT member_number FROM otps WHERE phone = ?", (phone,))
        row = cur.fetchone()
    return row["member_number"] if row else None


def clear_pending_state(phone: str) -> None:
    with cursor() as cur:
        cur.execute("DELETE FROM pending WHERE phone = ?", (phone,))


# ------------------------------------------------------------------------- OTP
def _recent_send_count(phone: str) -> int:
    cutoff = (now().timestamp() - 3600)
    with cursor() as cur:
        cur.execute("SELECT sent_at FROM otp_sends WHERE phone = ?", (phone,))
        rows = cur.fetchall()
    return sum(1 for r in rows if parse_iso(r["sent_at"]).timestamp() >= cutoff)


def _record_send(phone: str) -> None:
    with cursor() as cur:
        cur.execute("INSERT INTO otp_sends (phone, sent_at) VALUES (?, ?)", (phone, now_iso()))
        # Housekeeping: keep the table small.
        cur.execute(
            "DELETE FROM otp_sends WHERE id NOT IN "
            "(SELECT id FROM otp_sends ORDER BY id DESC LIMIT 2000)"
        )


def issue_otp(phone: str, identifier: str) -> OtpIssue:
    """Look the member up and mint a one-time code for them."""
    member = provider.find_member(identifier)
    if member is None:
        log_event(phone, "IDENTIFIER_NOT_FOUND")
        return OtpIssue(ok=False, reason="not_found")

    if member.status.upper() != "ACTIVE":
        log_event(phone, "MEMBER_INACTIVE", member.member_number)
        return OtpIssue(ok=False, member=member, reason="inactive")

    if _recent_send_count(phone) >= settings.max_otp_sends_per_hour:
        log_event(phone, "OTP_RATE_LIMITED")
        return OtpIssue(ok=False, member=member, reason="rate_limited")

    code = generate_otp(settings.otp_length)
    with cursor() as cur:
        cur.execute(
            """INSERT INTO otps (phone, member_number, code_hash, created_at, expires_at,
                                 attempts, consumed)
               VALUES (?, ?, ?, ?, ?, 0, 0)
               ON CONFLICT(phone) DO UPDATE SET
                   member_number = excluded.member_number,
                   code_hash     = excluded.code_hash,
                   created_at    = excluded.created_at,
                   expires_at    = excluded.expires_at,
                   attempts      = 0,
                   consumed      = 0""",
            (phone, member.member_number, hash_otp(code, phone), now_iso(),
             iso_plus(settings.otp_ttl_seconds)),
        )
    _record_send(phone)
    log_event(phone, "OTP_ISSUED", member.member_number)
    return OtpIssue(ok=True, member=member, code=code)


@dataclass
class OtpCheck:
    ok: bool
    member_number: str | None = None
    reason: str = ""
    attempts_left: int = 0


def check_otp(phone: str, code: str) -> OtpCheck:
    """All database work finishes before anything is logged — writing to the
    audit table opens its own connection, so it must not run inside an open
    write transaction."""
    event: str | None = None

    with cursor() as cur:
        cur.execute("SELECT * FROM otps WHERE phone = ?", (phone,))
        row = cur.fetchone()

        if row is None:
            result = OtpCheck(ok=False, reason="no_code")
        elif row["consumed"]:
            result = OtpCheck(ok=False, reason="used")
        elif is_expired(row["expires_at"]):
            cur.execute("DELETE FROM otps WHERE phone = ?", (phone,))
            result, event = OtpCheck(ok=False, reason="expired"), "OTP_EXPIRED"
        elif not otp_matches(code, phone, row["code_hash"]):
            attempts = row["attempts"] + 1
            if attempts >= settings.max_otp_attempts:
                cur.execute("DELETE FROM otps WHERE phone = ?", (phone,))
                result = OtpCheck(ok=False, reason="locked", attempts_left=0)
                event = "OTP_ATTEMPTS_EXHAUSTED"
            else:
                cur.execute("UPDATE otps SET attempts = ? WHERE phone = ?", (attempts, phone))
                result = OtpCheck(
                    ok=False, reason="wrong",
                    attempts_left=settings.max_otp_attempts - attempts,
                )
                event = "OTP_WRONG"
        else:
            cur.execute("DELETE FROM otps WHERE phone = ?", (phone,))
            result = OtpCheck(ok=True, member_number=row["member_number"])

    if event:
        log_event(phone, event)

    if result.ok and result.member_number:
        start_session(phone, result.member_number)
        log_event(phone, "VERIFIED", result.member_number)

    return result


# --------------------------------------------------------------------- session
def start_session(phone: str, member_number: str) -> None:
    with cursor() as cur:
        cur.execute(
            """INSERT INTO sessions (phone, member_number, verified_at, expires_at, state)
               VALUES (?, ?, ?, ?, 'MENU')
               ON CONFLICT(phone) DO UPDATE SET
                   member_number = excluded.member_number,
                   verified_at   = excluded.verified_at,
                   expires_at    = excluded.expires_at,
                   state         = 'MENU'""",
            (phone, member_number, now_iso(), iso_plus(settings.session_ttl_seconds)),
        )
    clear_pending_state(phone)


def get_session(phone: str) -> str | None:
    """Return the verified member number, or None. Expired sessions are dropped."""
    with cursor() as cur:
        cur.execute("SELECT member_number, expires_at FROM sessions WHERE phone = ?", (phone,))
        row = cur.fetchone()
        if row is None:
            return None
        if is_expired(row["expires_at"]):
            cur.execute("DELETE FROM sessions WHERE phone = ?", (phone,))
            return None
    return row["member_number"]


def touch_session(phone: str) -> None:
    """Sliding expiry: activity keeps a verified session alive."""
    with cursor() as cur:
        cur.execute(
            "UPDATE sessions SET expires_at = ? WHERE phone = ?",
            (iso_plus(settings.session_ttl_seconds), phone),
        )


def end_session(phone: str) -> None:
    with cursor() as cur:
        cur.execute("DELETE FROM sessions WHERE phone = ?", (phone,))
        cur.execute("DELETE FROM otps WHERE phone = ?", (phone,))
    clear_pending_state(phone)
    log_event(phone, "SESSION_ENDED")

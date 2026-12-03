"""The conversation itself: what the bot says, and what it does next.

`handle_message` is deliberately free of network calls — it returns a list of
actions for the caller to carry out. That keeps the whole flow testable
without touching the WhatsApp API.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from datetime import date
from pathlib import Path

from . import auth
from .config import settings
from .db import log_event
from .providers import provider
from .statement import build_statement
from .util import (
    clean_input,
    looks_like_member_number,
    looks_like_national_id,
    mask_id,
    mask_phone,
    money,
    now_eat,
)

log = logging.getLogger("conversation")

GREETINGS = {"hi", "hello", "hey", "start", "habari", "niaje", "sasa", "mambo", "menu", "hola"}
HELP_WORDS = {"help", "msaada", "?", "options"}
LOGOUT_WORDS = {"logout", "log out", "exit", "quit", "end", "stop", "cancel"}
BALANCE_WORDS = {"1", "balance", "bal", "my balance", "check balance", "salio"}
STATEMENT_WORDS = {"2", "statement", "statements", "pdf", "my statement", "get statement"}
RESEND_WORDS = {"resend", "resend code", "new code", "send again", "i didn't get the code"}


# ----------------------------------------------------------------- action types
@dataclass
class Action:
    kind: str                      # "text" | "buttons" | "document"
    to: str = ""                   # blank means "the number we are chatting with"
    text: str = ""
    buttons: list[tuple[str, str]] = field(default_factory=list)
    path: str = ""
    filename: str = ""
    caption: str = ""
    otp_code: str = ""             # set when this action carries a one-time code


def text(body: str, to: str = "") -> Action:
    return Action(kind="text", text=body, to=to)


def buttons(body: str, options: list[tuple[str, str]], to: str = "") -> Action:
    return Action(kind="buttons", text=body, buttons=options, to=to)


# ---------------------------------------------------------------------- copy
def welcome_text() -> str:
    return (
        f"Hello 👋 Welcome to *{settings.scheme_name}* on WhatsApp.\n\n"
        "Here you can check your pension balance and get your statement as a PDF.\n\n"
        "To get started, reply with your *member number* (for example EPPS1001) "
        "or your *national ID number*."
    )


def menu_body(first_name: str) -> str:
    return (
        f"Hello {first_name}, you're verified ✅\n\n"
        "What would you like to do?\n\n"
        "*1* — Check my balance\n"
        "*2* — Get my statement (PDF)\n\n"
        "Reply with 1 or 2. Send *menu* any time, or *logout* when you're done."
    )


def menu_actions(first_name: str) -> list[Action]:
    return [
        buttons(
            menu_body(first_name),
            [("balance", "Check balance"), ("statement", "Get statement"), ("logout", "Log out")],
        )
    ]


def help_text() -> str:
    return (
        "*How this works*\n\n"
        "1. Send your member number or national ID.\n"
        "2. You'll get a one-time code on the phone number held on your record.\n"
        "3. Reply with that code to verify it's you.\n"
        "4. Then choose *1* for your balance or *2* for your PDF statement.\n\n"
        f"Your statement opens with your national ID number as the password.\n"
        f"For anything else, contact {settings.support_line}."
    )


# ------------------------------------------------------------------- features
def balance_text(member_number: str) -> str:
    member = provider.get_member(member_number)
    summary = provider.get_balance(member_number)
    if member is None or summary is None:
        return "I couldn't retrieve your balance just now. Please try again shortly."

    lines = [
        "*Your pension balance*",
        "",
        f"Member: {member.full_name}",
        f"Member number: {member.member_number}",
        f"Plan: {member.scheme}",
        "",
        f"*Balance as at {now_eat().strftime('%d %b %Y')}:*",
        f"*{money(summary.closing_balance, settings.currency)}*",
        "",
        f"Total contributions: {money(summary.total_contributions, settings.currency)}",
        f"Interest earned: {money(summary.total_interest, settings.currency)}",
    ]
    if summary.total_withdrawals:
        lines.append(f"Withdrawals: {money(summary.total_withdrawals, settings.currency)}")
    if summary.last_contribution_date and summary.last_contribution_amount:
        lines.append(
            f"Last contribution: {money(summary.last_contribution_amount, settings.currency)} "
            f"on {date.fromisoformat(summary.last_contribution_date).strftime('%d %b %Y')}"
        )
    lines += ["", "Reply *2* for your full statement, or *menu* for options."]
    return "\n".join(lines)


def _cleanup_old_statements(max_age_seconds: int = 3600) -> None:
    folder = Path(settings.statement_dir)
    if not folder.exists():
        return
    cutoff = time.time() - max_age_seconds
    for item in folder.glob("*.pdf"):
        try:
            if item.stat().st_mtime < cutoff:
                item.unlink()
        except OSError:
            pass


def statement_actions(member_number: str) -> list[Action]:
    member = provider.get_member(member_number)
    if member is None:
        return [text("I couldn't build your statement just now. Please try again shortly.")]

    _cleanup_old_statements()
    try:
        result = build_statement(member_number, months=12)
    except Exception as exc:  # the member should not see a stack trace
        log.exception("statement generation failed for %s", member_number)
        log_event(None, "STATEMENT_FAILED", f"{member_number}: {exc}")
        return [text(
            "Sorry — I couldn't generate your statement just now. "
            f"Please try again in a moment, or contact {settings.support_line}."
        )]

    period = (
        f"{date.fromisoformat(result.period_start).strftime('%d %b %Y')} – "
        f"{date.fromisoformat(result.period_end).strftime('%d %b %Y')}"
    )
    caption = (
        f"Your statement for {period}.\n\n"
        f"🔒 The file is password-protected. Open it with your *national ID number* "
        f"(the one ending {result.password_hint[-3:]})."
    )
    log_event(None, "STATEMENT_SENT", member_number)
    return [
        Action(kind="document", path=result.path, filename=result.filename, caption=caption),
        text("Anything else? Reply *1* for your balance or *menu* for options."),
    ]


# --------------------------------------------------------------------- router
def handle_message(phone: str, body: str, interactive_id: str | None = None) -> list[Action]:
    """Produce the bot's response to one incoming message."""
    raw = clean_input(interactive_id or body)
    lowered = raw.lower()

    if lowered in LOGOUT_WORDS:
        auth.end_session(phone)
        return [text("You've been logged out. Send *hi* any time to start again. 👋")]

    if lowered in HELP_WORDS:
        return [text(help_text())]

    member_number = auth.get_session(phone)

    # ---------------------------------------------------------- verified member
    if member_number:
        auth.touch_session(phone)
        member = provider.get_member(member_number)
        first_name = member.full_name.split()[0] if member else "there"

        if lowered in BALANCE_WORDS:
            log_event(phone, "BALANCE_VIEWED", member_number)
            return [text(balance_text(member_number))]
        if lowered in STATEMENT_WORDS:
            return [text("One moment — preparing your statement… 📄")] + \
                   statement_actions(member_number)
        if lowered in GREETINGS:
            return menu_actions(first_name)
        return [text(
            "I didn't catch that. Reply *1* for your balance, *2* for your statement, "
            "or *logout* to end this session."
        )]

    # ------------------------------------------------------- not yet verified
    state = auth.get_pending_state(phone)

    if state == auth.STATE_AWAIT_OTP:
        digits = "".join(ch for ch in raw if ch.isdigit())

        if lowered in GREETINGS:
            auth.set_pending_state(phone, auth.STATE_AWAIT_IDENTIFIER)
            return [text(welcome_text())]

        # Someone who didn't receive the code often retypes their member number
        # or ID, or asks for a new one. Treat that as a resend, not a wrong code.
        if lowered in RESEND_WORDS:
            pending_member = auth.get_pending_member(phone)
            if pending_member:
                return _attempt_identifier(phone, pending_member)
            auth.set_pending_state(phone, auth.STATE_AWAIT_IDENTIFIER)
            return [text("Send your *member number* or *national ID* and I'll send a new code.")]

        if looks_like_member_number(raw) or looks_like_national_id(raw):
            return _attempt_identifier(phone, raw)

        if not digits:
            return [text(
                "Please reply with the code that was sent to the phone number on your record.\n\n"
                "Send *resend* for a new code, or *menu* to start over."
            )]

        result = auth.check_otp(phone, digits)
        if result.ok and result.member_number:
            member = provider.get_member(result.member_number)
            first_name = member.full_name.split()[0] if member else "there"
            return menu_actions(first_name)

        if result.reason == "wrong":
            return [text(
                f"That code isn't right. You have {result.attempts_left} "
                f"attempt{'s' if result.attempts_left != 1 else ''} left."
            )]
        if result.reason == "expired":
            auth.set_pending_state(phone, auth.STATE_AWAIT_IDENTIFIER)
            return [text(
                "That code has expired. Send your *member number* or *national ID* "
                "to get a new one."
            )]
        if result.reason == "locked":
            auth.set_pending_state(phone, auth.STATE_AWAIT_IDENTIFIER)
            return [text(
                "Too many incorrect attempts. For your security I've stopped there.\n\n"
                "Send your *member number* or *national ID* to start again."
            )]
        auth.set_pending_state(phone, auth.STATE_AWAIT_IDENTIFIER)
        return [text("Let's start again — send your *member number* or *national ID*.")]

    if lowered in GREETINGS:
        auth.set_pending_state(phone, auth.STATE_AWAIT_IDENTIFIER)
        return [text(welcome_text())]

    # A first message that is already a member number or ID shouldn't have to
    # be typed twice — go straight to sending the code.
    if state is None and not (looks_like_member_number(raw) or looks_like_national_id(raw)):
        auth.set_pending_state(phone, auth.STATE_AWAIT_IDENTIFIER)
        return [text(welcome_text())]

    return _attempt_identifier(phone, raw)


def _attempt_identifier(phone: str, raw: str) -> list[Action]:
    issue = auth.issue_otp(phone, raw)

    if not issue.ok:
        if issue.reason == "rate_limited":
            return [text(
                "You've requested several codes in a short time. "
                f"Please wait a few minutes and try again, or contact {settings.support_line}."
            )]
        if issue.reason == "inactive":
            return [text(
                "That membership isn't active on this service. "
                f"Please contact {settings.support_line} for help."
            )]
        return [text(
            "I couldn't find that member number or national ID.\n\n"
            "Please check and send it again — for example *EPPS1001*, or your ID number. "
            f"If the problem continues, contact {settings.support_line}."
        )]

    member = issue.member
    assert member is not None and issue.code is not None
    auth.set_pending_state(phone, auth.STATE_AWAIT_OTP)

    first_name = member.full_name.split()[0]
    minutes = max(1, settings.otp_ttl_seconds // 60)
    actions: list[Action] = [
        # The code goes to the number on record, which may not be this chat.
        Action(
            kind="text",
            to=member.phone,
            otp_code=issue.code,
            text=f"*{issue.code}* is your verification code for {settings.scheme_name}. "
                 f"It expires in {minutes} minutes. Do not share it with anyone.",
        ),
        text(
            f"Thanks, {first_name}. I've sent a {settings.otp_length}-digit code to the "
            f"phone number on your record ({mask_phone(member.phone)}).\n\n"
            f"Reply with that code to continue. It expires in {minutes} minutes."
        ),
    ]
    if settings.dev_echo_otp:
        actions.append(text(f"[dev] code: {issue.code}"))
    return actions

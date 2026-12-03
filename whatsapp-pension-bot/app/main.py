"""FastAPI application: the webhook Meta delivers WhatsApp messages to.

Two routes matter:
  GET  /webhook  — Meta's one-time verification handshake
  POST /webhook  — incoming messages

Incoming messages are acknowledged immediately and handled in the background,
because Meta retries any delivery it doesn't get a prompt 200 for.
"""

from __future__ import annotations

import logging

from fastapi import BackgroundTasks, FastAPI, Request, Response
from fastapi.responses import JSONResponse, PlainTextResponse

from .config import settings
from .conversation import Action, handle_message
from .db import already_processed, init_db, log_event
from .whatsapp import WhatsAppError, client, verify_signature

logging.basicConfig(
    level=getattr(logging, settings.log_level.upper(), logging.INFO),
    format="%(asctime)s %(levelname)s %(name)s | %(message)s",
)
log = logging.getLogger("app")

app = FastAPI(title="Pension statements on WhatsApp", version="1.0.0")


@app.on_event("startup")
def _startup() -> None:
    init_db()
    log.info(
        "started | credentials configured: %s | signature verification: %s",
        settings.configured,
        settings.verify_signature and bool(settings.app_secret),
    )


# ------------------------------------------------------------------- health
@app.get("/")
def root() -> JSONResponse:
    return JSONResponse(
        {
            "service": "pension-whatsapp-bot",
            "status": "ok",
            "whatsapp_credentials_set": settings.configured,
            "scheme": settings.scheme_name,
        }
    )


@app.get("/health")
def health() -> JSONResponse:
    return JSONResponse({"status": "ok"})


# ------------------------------------------------------- webhook verification
@app.get("/webhook")
def verify_webhook(request: Request) -> Response:
    params = request.query_params
    mode = params.get("hub.mode")
    token = params.get("hub.verify_token")
    challenge = params.get("hub.challenge", "")

    if mode == "subscribe" and token == settings.verify_token:
        log.info("webhook verification succeeded")
        return PlainTextResponse(challenge, status_code=200)

    log.warning("webhook verification failed (mode=%s)", mode)
    return PlainTextResponse("Verification failed", status_code=403)


# ------------------------------------------------------------ webhook receive
@app.post("/webhook")
async def receive_webhook(request: Request, background: BackgroundTasks) -> Response:
    raw = await request.body()

    if not verify_signature(raw, request.headers.get("X-Hub-Signature-256")):
        log.warning("rejected a webhook POST with an invalid signature")
        return PlainTextResponse("Invalid signature", status_code=403)

    try:
        payload = await request.json()
    except Exception:
        return PlainTextResponse("Bad payload", status_code=400)

    for message, _contact in extract_messages(payload):
        background.add_task(process_message, message)

    return PlainTextResponse("EVENT_RECEIVED", status_code=200)


def extract_messages(payload: dict) -> list[tuple[dict, dict]]:
    """Pull messages out of Meta's nested webhook envelope."""
    found: list[tuple[dict, dict]] = []
    for entry in payload.get("entry", []) or []:
        for change in entry.get("changes", []) or []:
            value = change.get("value", {}) or {}
            contacts = {c.get("wa_id"): c for c in (value.get("contacts") or [])}
            for message in value.get("messages", []) or []:
                found.append((message, contacts.get(message.get("from"), {})))
    return found


def read_message(message: dict) -> tuple[str, str, str | None]:
    """Return (body, message_type, interactive_id) for the shapes we support."""
    msg_type = message.get("type", "")
    if msg_type == "text":
        return message.get("text", {}).get("body", ""), msg_type, None
    if msg_type == "interactive":
        interactive = message.get("interactive", {}) or {}
        reply = interactive.get("button_reply") or interactive.get("list_reply") or {}
        return reply.get("title", ""), msg_type, reply.get("id")
    if msg_type == "button":
        return message.get("button", {}).get("text", ""), msg_type, None
    return "", msg_type, None


UNSUPPORTED_REPLY = (
    "I can only read text messages here. Please type your reply — "
    "or send *menu* to see the options."
)


def process_message(message: dict) -> None:
    sender = message.get("from", "")
    message_id = message.get("id", "")
    if not sender:
        return
    if already_processed(message_id):
        log.info("skipping duplicate delivery %s", message_id)
        return

    body, msg_type, interactive_id = read_message(message)

    try:
        client.mark_read(message_id)
    except WhatsAppError as exc:
        log.debug("could not mark message read: %s", exc)

    if msg_type not in {"text", "interactive", "button"}:
        _dispatch(sender, [Action(kind="text", text=UNSUPPORTED_REPLY)])
        return

    try:
        actions = handle_message(sender, body, interactive_id)
    except Exception:
        log.exception("conversation handler failed for %s", sender)
        log_event(sender, "HANDLER_ERROR")
        actions = [Action(
            kind="text",
            text="Something went wrong on our side. Please send *hi* to start again.",
        )]

    _dispatch(sender, actions)


def _dispatch(default_to: str, actions: list[Action]) -> None:
    """Carry out the actions the conversation asked for."""
    for action in actions:
        recipient = action.to or default_to
        try:
            if action.kind == "text":
                if action.otp_code and settings.otp_template_name:
                    # Production path: the number on record is usually outside
                    # the 24-hour window, so the code must go as a template.
                    client.send_authentication_template(recipient, action.otp_code)
                else:
                    client.send_text(recipient, action.text)
            elif action.kind == "buttons":
                try:
                    client.send_buttons(recipient, action.text, action.buttons)
                except WhatsAppError:
                    # Interactive messages can be unavailable; plain text always works.
                    client.send_text(recipient, action.text)
            elif action.kind == "document":
                client.send_pdf(recipient, action.path, action.filename, action.caption)
        except WhatsAppError as exc:
            log.error("delivery failed to %s: %s", recipient, exc)
            log_event(recipient, "DELIVERY_FAILED", str(exc)[:300])
            # If the one-time code could not be delivered, say so in the chat
            # rather than leaving the member waiting for a message that never comes.
            if action.to and action.to != default_to:
                try:
                    client.send_text(
                        default_to,
                        "I couldn't deliver the code to the phone number on your record. "
                        f"Please contact {settings.support_line} to update it.",
                    )
                except WhatsAppError:
                    pass

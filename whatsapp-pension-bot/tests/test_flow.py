"""End-to-end check of the whole conversation, with no network calls.

Run:  python -m tests.test_flow
"""

from __future__ import annotations

import os
import sys
import tempfile

# Configure before importing the app: settings are read once at import time.
TMP = tempfile.mkdtemp(prefix="pensionbot-test-")
os.environ.update(
    DB_PATH=os.path.join(TMP, "test.db"),
    STATEMENT_DIR=os.path.join(TMP, "statements"),
    WHATSAPP_TOKEN="test-token",
    WHATSAPP_PHONE_NUMBER_ID="123456789",
    WHATSAPP_VERIFY_TOKEN="verify-me",
    WHATSAPP_APP_SECRET="app-secret",
    SCHEME_NAME="Personal Pension Scheme",
    MAX_OTP_ATTEMPTS="3",
)

from app import auth, seed  # noqa: E402
from app.conversation import handle_message  # noqa: E402
from app.db import init_db  # noqa: E402
from app.providers import provider  # noqa: E402

PASS, FAIL = "  \033[32mPASS\033[0m", "  \033[31mFAIL\033[0m"
failures: list[str] = []


def check(label: str, condition: bool, detail: str = "") -> None:
    print(f"{PASS if condition else FAIL}  {label}")
    if not condition:
        failures.append(f"{label} {detail}".strip())


def texts(actions) -> str:
    """Everything the member would read, including interactive message bodies."""
    return "\n".join(a.text for a in actions if a.text)


def main() -> int:
    init_db()
    seed.seed(count=5, reset=True)
    member = provider.find_member("EPPS1001")
    assert member is not None
    phone = "254700111222"           # the chatting number
    other = "254700999888"           # an unrelated number

    print("\n── Verification ──────────────────────────────────────────")

    actions = handle_message(phone, "hi")
    check("greeting returns the welcome message", "Welcome" in texts(actions))

    actions = handle_message(phone, "EPPS9999")
    check("unknown member number is rejected", "couldn't find" in texts(actions))

    actions = handle_message(phone, "EPPS1001")
    otp_actions = [a for a in actions if a.to]
    check("a code is issued for a valid member number", len(otp_actions) == 1)
    check("the code is addressed to the number on record",
          bool(otp_actions) and otp_actions[0].to == member.phone,
          f"got {otp_actions[0].to if otp_actions else None}, record {member.phone}")
    check("the chat only sees a masked number",
          member.phone not in texts([a for a in actions if not a.to]))

    code = "".join(c for c in otp_actions[0].text.split()[0] if c.isdigit())
    check("the code is six digits", len(code) == 6, code)

    actions = handle_message(phone, "000000")
    check("a wrong code is refused", "isn't right" in texts(actions))
    check("remaining attempts are stated", "2 attempts left" in texts(actions))

    actions = handle_message(phone, code)
    check("the correct code verifies the member", "verified" in texts(actions).lower())
    check("the menu is offered", any(a.kind == "buttons" for a in actions))
    check("a session now exists", auth.get_session(phone) == "EPPS1001")
    check("a different number is not verified", auth.get_session(other) is None)

    print("\n── Lookup by national ID ─────────────────────────────────")
    second = provider.find_member(member.national_id)
    check("a member is found by national ID", second is not None
          and second.member_number == "EPPS1001")

    print("\n── Balance ───────────────────────────────────────────────")
    actions = handle_message(phone, "1")
    body = texts(actions)
    summary = provider.get_balance("EPPS1001")
    check("the balance is returned", "Your pension balance" in body)
    check("the figure matches the data",
          f"{summary.closing_balance:,.2f}" in body,
          f"expected {summary.closing_balance:,.2f}")
    check("the member's name is shown", member.full_name in body)

    actions = handle_message(phone, "balance")
    check("the word 'balance' works too", "Your pension balance" in texts(actions))

    print("\n── Statement ─────────────────────────────────────────────")
    actions = handle_message(phone, "2")
    docs = [a for a in actions if a.kind == "document"]
    check("a document is produced", len(docs) == 1)

    if docs:
        from pypdf import PdfReader

        path = docs[0].path
        check("the file exists", os.path.exists(path))
        reader = PdfReader(path)
        check("the PDF is encrypted", reader.is_encrypted)
        check("it opens with the member's national ID", bool(reader.decrypt(member.national_id)))
        page_text = reader.pages[0].extract_text()
        check("it carries the member's details", member.member_number in page_text)
        check("the national ID is masked inside the document",
              member.national_id not in page_text)

        wrong = PdfReader(path)
        try:
            wrong.decrypt("00000000")
            wrong.pages[0].extract_text()
            opened = True
        except Exception:
            opened = False
        check("a wrong password does not open it", not opened)

    print("\n── Session behaviour ─────────────────────────────────────")
    actions = handle_message(phone, "blah blah")
    check("unrecognised input is handled politely", "didn't catch that" in texts(actions))

    actions = handle_message(phone, "logout")
    check("logout confirms", "logged out" in texts(actions))
    check("the session is gone", auth.get_session(phone) is None)

    actions = handle_message(phone, "1")
    check("a logged-out number must verify again", "Welcome" in texts(actions))

    print("\n── Lockout after three wrong codes ───────────────────────")
    p2 = "254700333444"
    handle_message(p2, "hi")
    actions = handle_message(p2, "EPPS1002")
    issued = [a for a in actions if a.to]
    check("a code is issued", len(issued) == 1)
    for _ in range(2):
        handle_message(p2, "111111")
    actions = handle_message(p2, "111111")
    check("three wrong codes locks the attempt", "Too many incorrect attempts" in texts(actions))
    check("no session was created", auth.get_session(p2) is None)

    print("\n── Resending a code ──────────────────────────────────────")
    p4 = "254700777888"
    handle_message(p4, "hi")
    first = handle_message(p4, "EPPS1004")
    resent = handle_message(p4, "resend")
    check("'resend' issues a fresh code", len([a for a in resent if a.to]) == 1)
    old_code = "".join(c for c in [a for a in first if a.to][0].text.split()[0] if c.isdigit())
    new_code = "".join(c for c in [a for a in resent if a.to][0].text.split()[0] if c.isdigit())
    check("the old code no longer works", "isn't right" in texts(handle_message(p4, old_code)))
    check("the new code works", auth.check_otp(p4, new_code).ok)

    p5 = "254700222111"
    handle_message(p5, "hi")
    handle_message(p5, "EPPS1005")
    again = handle_message(p5, "EPPS1005")
    check("retyping the member number resends rather than failing as a wrong code",
          len([a for a in again if a.to]) == 1)

    print("\n── Rate limiting ─────────────────────────────────────────")
    p3 = "254700555666"
    reasons = []
    for _ in range(4):
        reasons.append(texts(handle_message(p3, "EPPS1003")))
    check("repeated code requests are throttled",
          "several codes in a short time" in reasons[-1],
          f"last reply was: {reasons[-1][:80]}")

    print("\n── Webhook ───────────────────────────────────────────────")
    import hashlib
    import hmac
    import json

    from fastapi.testclient import TestClient

    from app.main import app, extract_messages

    http = TestClient(app)

    response = http.get("/webhook", params={
        "hub.mode": "subscribe", "hub.verify_token": "verify-me", "hub.challenge": "chal-123",
    })
    check("verification handshake returns the challenge",
          response.status_code == 200 and response.text == "chal-123")

    response = http.get("/webhook", params={
        "hub.mode": "subscribe", "hub.verify_token": "wrong", "hub.challenge": "chal-123",
    })
    check("a wrong verify token is rejected", response.status_code == 403)

    payload = {
        "object": "whatsapp_business_account",
        "entry": [{"id": "1", "changes": [{"field": "messages", "value": {
            "messaging_product": "whatsapp",
            "metadata": {"display_phone_number": "15550000000", "phone_number_id": "123456789"},
            "contacts": [{"profile": {"name": "Tester"}, "wa_id": phone}],
            "messages": [{"from": phone, "id": "wamid.TEST1", "timestamp": "1764750000",
                          "type": "text", "text": {"body": "hi"}}],
        }}]}],
    }
    body_bytes = json.dumps(payload).encode()
    signature = "sha256=" + hmac.new(b"app-secret", body_bytes, hashlib.sha256).hexdigest()

    response = http.post("/webhook", content=body_bytes,
                         headers={"X-Hub-Signature-256": signature,
                                  "Content-Type": "application/json"})
    check("a correctly signed POST is accepted", response.status_code == 200)

    response = http.post("/webhook", content=body_bytes,
                         headers={"X-Hub-Signature-256": "sha256=deadbeef",
                                  "Content-Type": "application/json"})
    check("a badly signed POST is rejected", response.status_code == 403)

    check("messages are extracted from the envelope", len(extract_messages(payload)) == 1)

    interactive = {
        "object": "whatsapp_business_account",
        "entry": [{"id": "1", "changes": [{"field": "messages", "value": {
            "messages": [{"from": phone, "id": "wamid.TEST2", "type": "interactive",
                          "interactive": {"type": "button_reply",
                                          "button_reply": {"id": "balance",
                                                           "title": "Check balance"}}}],
        }}]}],
    }
    from app.main import read_message
    body_text, msg_type, interactive_id = read_message(
        extract_messages(interactive)[0][0]
    )
    check("button replies are understood", interactive_id == "balance")

    print("\n──────────────────────────────────────────────────────────")
    if failures:
        print(f"\n{len(failures)} check(s) failed:")
        for item in failures:
            print(f"  - {item}")
        return 1
    print("\nAll checks passed.\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())

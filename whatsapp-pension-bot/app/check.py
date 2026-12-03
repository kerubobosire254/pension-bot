"""Pre-flight check: confirm the WhatsApp credentials work before going live.

    python -m app.check                       # check token + phone number id
    python -m app.check --send 2547XXXXXXXX   # also send a test message
"""

from __future__ import annotations

import argparse
import sys

from .config import settings
from .whatsapp import WhatsAppError, client


def main() -> int:
    parser = argparse.ArgumentParser(description="Check WhatsApp Cloud API credentials")
    parser.add_argument("--send", metavar="NUMBER",
                        help="send a test message to this number (2547XXXXXXXX)")
    args = parser.parse_args()

    print("Configuration")
    print(f"  Phone number ID : {settings.phone_number_id or '(not set)'}")
    print(f"  Access token    : {'set (' + str(len(settings.whatsapp_token)) + ' chars)' if settings.whatsapp_token else '(not set)'}")
    print(f"  Verify token    : {'set' if settings.verify_token != 'change-me' else '(still the default)'}")
    print(f"  App secret      : {'set' if settings.app_secret else '(not set — signatures unverified)'}")
    print(f"  Graph version   : {settings.graph_version}")
    print()

    if not settings.configured:
        print("Set WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID first (.env or Render).")
        return 1

    try:
        info = client.check_credentials()
    except WhatsAppError as exc:
        print(f"Credential check FAILED\n  {exc}")
        print("\nUsual causes: the temporary token has expired (they last 24 hours), "
              "or the phone number ID belongs to a different app.")
        return 1

    print("Credential check passed")
    for key, label in (("display_phone_number", "Sender number"),
                       ("verified_name", "Display name"),
                       ("quality_rating", "Quality rating")):
        if key in info:
            print(f"  {label:<14}: {info[key]}")

    if args.send:
        try:
            client.send_text(args.send, "Test message from your pension WhatsApp bot. "
                                        "If you can read this, delivery works. ✅")
            print(f"\nTest message sent to {args.send}.")
        except WhatsAppError as exc:
            print(f"\nCould not send the test message:\n  {exc}")
            print("With a Meta test number, the recipient must first be added "
                  "under 'To' in the WhatsApp > API Setup screen.")
            return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

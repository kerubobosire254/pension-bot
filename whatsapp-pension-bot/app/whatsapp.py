"""WhatsApp Cloud API client (Meta Graph API).

Three things the bot needs to do: send a text message, upload a PDF, and
send that PDF as a document. Everything else here is plumbing.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from pathlib import Path

import httpx

from .config import settings

log = logging.getLogger("whatsapp")


class WhatsAppError(RuntimeError):
    """Raised when Meta rejects a request, carrying their explanation."""


class WhatsAppClient:
    def __init__(self, token: str | None = None, phone_number_id: str | None = None) -> None:
        self.token = token or settings.whatsapp_token
        self.phone_number_id = phone_number_id or settings.phone_number_id
        self.base = f"https://graph.facebook.com/{settings.graph_version}"

    # ------------------------------------------------------------------ core
    @property
    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def _post(self, path: str, *, json: dict | None = None, files=None, data=None) -> dict:
        if not self.token or not self.phone_number_id:
            raise WhatsAppError(
                "WHATSAPP_TOKEN and WHATSAPP_PHONE_NUMBER_ID are not set. "
                "Add them to .env locally, or to the Render environment."
            )
        url = f"{self.base}/{path}"
        try:
            with httpx.Client(timeout=30) as client:
                response = client.post(url, headers=self._headers, json=json, files=files, data=data)
        except httpx.HTTPError as exc:
            raise WhatsAppError(f"Could not reach the WhatsApp API: {exc}") from exc

        if response.status_code >= 400:
            detail = response.text
            try:
                err = response.json().get("error", {})
                detail = f"{err.get('message', detail)} (code {err.get('code')})"
            except Exception:
                pass
            raise WhatsAppError(f"WhatsApp API {response.status_code}: {detail}")
        return response.json()

    # --------------------------------------------------------------- sending
    def send_text(self, to: str, body: str, preview_url: bool = False) -> dict:
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "text",
            "text": {"preview_url": preview_url, "body": body[:4096]},
        }
        result = self._post(f"{self.phone_number_id}/messages", json=payload)
        log.info("sent text to %s", to)
        return result

    def send_buttons(self, to: str, body: str, buttons: list[tuple[str, str]]) -> dict:
        """buttons: [(id, label)] — Cloud API allows at most 3, labels <= 20 chars."""
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "interactive",
            "interactive": {
                "type": "button",
                "body": {"text": body[:1024]},
                "action": {
                    "buttons": [
                        {"type": "reply", "reply": {"id": bid, "title": label[:20]}}
                        for bid, label in buttons[:3]
                    ]
                },
            },
        }
        return self._post(f"{self.phone_number_id}/messages", json=payload)

    def upload_media(self, file_path: str | Path, mime_type: str = "application/pdf") -> str:
        """Upload a file and return the media id Meta gives back."""
        path = Path(file_path)
        with path.open("rb") as handle:
            result = self._post(
                f"{self.phone_number_id}/media",
                data={"messaging_product": "whatsapp", "type": mime_type},
                files={"file": (path.name, handle, mime_type)},
            )
        media_id = result.get("id")
        if not media_id:
            raise WhatsAppError(f"Upload succeeded but returned no media id: {result}")
        log.info("uploaded %s as media %s", path.name, media_id)
        return media_id

    def send_document(self, to: str, media_id: str, filename: str, caption: str = "") -> dict:
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "document",
            "document": {"id": media_id, "filename": filename},
        }
        if caption:
            payload["document"]["caption"] = caption[:1024]
        return self._post(f"{self.phone_number_id}/messages", json=payload)

    def send_pdf(self, to: str, file_path: str | Path, filename: str, caption: str = "") -> dict:
        media_id = self.upload_media(file_path)
        return self.send_document(to, media_id, filename, caption)

    def send_authentication_template(self, to: str, code: str) -> dict:
        """Send a one-time code using an approved authentication template.

        Needed whenever the recipient is outside the 24-hour window — which is
        the normal case when the code goes to the number on record rather than
        the number chatting. Authentication templates must carry an OTP button,
        and the code has to appear twice: in the body and in the button.
        """
        if not settings.otp_template_name:
            raise WhatsAppError("OTP_TEMPLATE_NAME is not configured")
        payload = {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": to,
            "type": "template",
            "template": {
                "name": settings.otp_template_name,
                "language": {"code": settings.otp_template_language},
                "components": [
                    {"type": "body", "parameters": [{"type": "text", "text": code}]},
                    {
                        "type": "button",
                        "sub_type": "url",
                        "index": "0",
                        "parameters": [{"type": "text", "text": code}],
                    },
                ],
            },
        }
        return self._post(f"{self.phone_number_id}/messages", json=payload)

    def mark_read(self, message_id: str) -> dict:
        payload = {"messaging_product": "whatsapp", "status": "read", "message_id": message_id}
        return self._post(f"{self.phone_number_id}/messages", json=payload)

    # ----------------------------------------------------------- diagnostics
    def check_credentials(self) -> dict:
        """Confirm the token and phone number id work before going live."""
        url = f"{self.base}/{self.phone_number_id}"
        with httpx.Client(timeout=30) as client:
            response = client.get(
                url,
                headers=self._headers,
                params={"fields": "display_phone_number,verified_name,quality_rating"},
            )
        if response.status_code >= 400:
            raise WhatsAppError(f"Credential check failed {response.status_code}: {response.text}")
        return response.json()


def verify_signature(raw_body: bytes, header_value: str | None) -> bool:
    """Confirm a webhook POST really came from Meta (X-Hub-Signature-256)."""
    if not settings.verify_signature:
        return True
    if not settings.app_secret:
        # No secret configured: cannot verify, so do not pretend to.
        log.warning("WHATSAPP_APP_SECRET not set — webhook signatures are not being verified")
        return True
    if not header_value or not header_value.startswith("sha256="):
        return False
    expected = hmac.new(
        settings.app_secret.encode("utf-8"), raw_body, hashlib.sha256
    ).hexdigest()
    return hmac.compare_digest(expected, header_value.split("=", 1)[1])


client = WhatsAppClient()

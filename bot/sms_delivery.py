"""Deliver one customer verification SMS through the Ukrainian TurboSMS gateway."""
import os

import httpx


class SmsUnavailable(Exception):
    pass


def send_sms_code(phone_digits: str, code: str) -> None:
    token = os.getenv("POMICH_TURBOSMS_TOKEN")
    sender = os.getenv("POMICH_TURBOSMS_SENDER")
    if not token or not sender:
        raise SmsUnavailable()
    try:
        response = httpx.post(
            "https://api.turbosms.ua/message/send.json",
            headers={"Authorization": f"Bearer {token}"},
            json={"recipients": [phone_digits], "sms": {"sender": sender, "text": f"Kod POMICH: {code}"}},
            timeout=7,
        )
        response.raise_for_status()
        body = response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise SmsUnavailable() from exc
    recipients = body.get("response_result") if isinstance(body, dict) else None
    if not isinstance(recipients, list) or len(recipients) != 1:
        raise SmsUnavailable()
    result = recipients[0]
    if not isinstance(result, dict) or result.get("response_code") != 0 or not result.get("message_id"):
        raise SmsUnavailable()

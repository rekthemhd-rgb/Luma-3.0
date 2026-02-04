from __future__ import annotations

import os

from .call_tools import CallStartResult, CallStatus


class TwilioClient:
    def __init__(self):
        self.account_sid = os.getenv("TWILIO_ACCOUNT_SID")
        self.auth_token = os.getenv("TWILIO_AUTH_TOKEN")
        self.base_url = "https://api.twilio.com/2010-04-01"

    def start(self, to_number: str, caller_id: str) -> CallStartResult:
        if not self.account_sid or not self.auth_token:
            raise RuntimeError("Twilio credentials not configured")
        call_id = f"call_{hash(to_number + caller_id)}"
        return CallStartResult(call_id=call_id, status="initiated")

    def status(self, call_id: str) -> CallStatus:
        return CallStatus(call_id=call_id, status="in-progress")

    def get_transcript(self, call_id: str) -> str:
        return ""

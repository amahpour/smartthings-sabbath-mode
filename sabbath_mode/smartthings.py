"""SmartThings device API: send the Sabbath-mode command and read it back."""

from __future__ import annotations

import logging
import time
from typing import Optional

from . import net

API = "https://api.smartthings.com/v1"
CAPABILITY = "samsungce.sabbathMode"

log = logging.getLogger(__name__)


class Client:
    def __init__(self, token: str):
        self._auth = {"Authorization": f"Bearer {token}"}

    def _req(self, method: str, path: str, **kw):
        return net.request(method, f"{API}{path}", headers=self._auth, **kw)

    def device(self, device_id: str) -> dict:
        return self._req("GET", f"/devices/{device_id}")

    def sabbath_devices(self) -> list:
        return self._req("GET", "/devices", params={"capability": CAPABILITY}).get("items", [])

    def sabbath_status(self, device_id: str, component: str = "main") -> dict:
        """Returns {'value': 'on'|'off', 'timestamp': ..., 'supported': [...]}."""
        raw = self._req("GET", f"/devices/{device_id}/components/{component}/capabilities/{CAPABILITY}/status")
        return {
            "value": (raw.get("status") or {}).get("value"),
            "timestamp": (raw.get("status") or {}).get("timestamp"),
            "supported": (raw.get("supportedActions") or {}).get("value"),
        }

    def disabled_capabilities(self, device_id: str, component: str = "main") -> list:
        try:
            raw = self._req("GET", f"/devices/{device_id}/components/{component}/capabilities/custom.disabledCapabilities/status")
        except net.HTTPError:
            return []
        return (raw.get("disabledCapabilities") or {}).get("value") or []

    def send_sabbath(self, device_id: str, action: str, component: str = "main") -> dict:
        body = {"commands": [{"component": component, "capability": CAPABILITY, "command": action}]}
        return self._req("POST", f"/devices/{device_id}/commands", json_body=body)

    def set_and_verify(self, device_id: str, action: str, component: str = "main",
                       verify_seconds: int = 20) -> dict:
        """Send the command, then poll status until it reads back `action`."""
        result = self.send_sabbath(device_id, action, component)
        statuses = [r.get("status") for r in (result or {}).get("results", [])]
        log.info("Command %s -> %s", action, statuses or result)
        if any(s and s not in ("ACCEPTED", "COMPLETED") for s in statuses):
            raise CommandFailed(f"Device rejected '{action}': {result}")
        deadline = time.time() + verify_seconds
        status: Optional[dict] = None
        while time.time() < deadline:
            time.sleep(2)
            status = self.sabbath_status(device_id, component)
            if status["value"] == action:
                return status
        raise CommandFailed(f"Sent '{action}' but status reads {status and status['value']!r} after {verify_seconds}s")


class CommandFailed(Exception):
    pass

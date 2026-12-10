"""Tiny JSON-over-HTTPS helper on top of urllib (no third-party deps)."""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from typing import Optional

USER_AGENT = "smartthings-sabbath-mode/0.1 (+https://github.com/amahpour/smartthings-sabbath-mode)"
TIMEOUT = 30


class HTTPError(Exception):
    def __init__(self, status: int, body: str, url: str):
        super().__init__(f"HTTP {status} from {url}: {body[:500]}")
        self.status = status
        self.body = body
        self.url = url

    @property
    def retryable(self) -> bool:
        return self.status == 429 or self.status >= 500


def request(method: str, url: str, *, headers: Optional[dict] = None,
            json_body=None, form: Optional[dict] = None, params: Optional[dict] = None):
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    data = None
    hdrs = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if json_body is not None:
        data = json.dumps(json_body).encode()
        hdrs["Content-Type"] = "application/json"
    elif form is not None:
        data = urllib.parse.urlencode(form).encode()
        hdrs["Content-Type"] = "application/x-www-form-urlencoded"
    hdrs.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT) as resp:
            raw = resp.read().decode()
    except urllib.error.HTTPError as exc:
        raise HTTPError(exc.code, exc.read().decode(errors="replace"), url) from None
    return json.loads(raw) if raw else None

"""SmartThings OAuth: one-time authorization, then refresh-token rotation.

SmartThings refresh tokens are single-use: every refresh returns a new access
token AND a new refresh token, and the old refresh token stops working. So the
new pair is written to disk (atomically, mode 600) before it is used.
"""

from __future__ import annotations

import base64
import contextlib
import fcntl
import json
import logging
import os
import secrets
import tempfile
import time
import urllib.parse
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Optional

from . import net

AUTHORIZE_URL = "https://api.smartthings.com/oauth/authorize"
TOKEN_URL = "https://api.smartthings.com/oauth/token"
DEFAULT_SCOPES = "r:devices:* x:devices:*"
DEFAULT_REDIRECT_URI = "https://httpbin.org/get"

# Samsung's own SmartThings CLI signs in with a public OAuth client (PKCE, no
# secret) that does not need a paid developer plan. `sabbath-mode login` uses
# the same flow; values are from the CLI's open-source login-authenticator.ts.
CLI_CLIENT_ID = "d18cf96e-c626-4433-bf51-ddbb10c5d1ed"
CLI_AUTH_BASE = "https://oauthin-regional.api.smartthings.com/oauth"
CLI_REFRESH_URL = "https://auth-global.api.smartthings.com/oauth/token"
CLI_SCOPE = "controller:stCli"
CLI_REDIRECT_URI = "http://localhost:61973/finish"

log = logging.getLogger(__name__)


class AuthError(Exception):
    pass


@dataclass
class TokenData:
    client_id: str
    client_secret: str
    redirect_uri: str
    refresh_token: str = ""
    access_token: str = ""
    expires_at: float = 0.0   # unix time
    scope: str = ""
    refreshed_at: float = 0.0
    token_url: str = TOKEN_URL   # where refresh_token grants go

    def access_valid_for(self) -> float:
        return self.expires_at - time.time()


def load_tokens(path: Path) -> TokenData:
    if not path.exists():
        raise AuthError(f"No token file at {path}. Run `sabbath-mode setup` first.")
    mode = path.stat().st_mode & 0o777
    if mode & 0o077:
        log.warning("%s is mode %o; tightening to 600", path, mode)
        os.chmod(path, 0o600)
    return TokenData(**json.loads(path.read_text()))


def save_tokens(path: Path, data: TokenData) -> None:
    """Write atomically with mode 600 (never world/group readable, even briefly)."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd, tmp = tempfile.mkstemp(prefix=".token-", dir=str(path.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w") as fh:
            json.dump(asdict(data), fh, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
        raise


@contextlib.contextmanager
def _locked(path: Path):
    """Serialize refreshes so two runs can't both spend the same refresh token."""
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    lock_path = path.with_name(path.name + ".lock")
    with open(lock_path, "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _basic(client_id: str, client_secret: str) -> str:
    return "Basic " + base64.b64encode(f"{client_id}:{client_secret}".encode()).decode()


def _auth_headers(data: "TokenData") -> dict:
    # Confidential clients (your own OAuth app) use HTTP Basic; the public CLI client has no secret.
    return {"Authorization": _basic(data.client_id, data.client_secret)} if data.client_secret else {}


def _apply_token_response(data: TokenData, resp: dict) -> TokenData:
    if not resp or "access_token" not in resp:
        raise AuthError(f"Unexpected token response: {resp!r}")
    data.access_token = resp["access_token"]
    if resp.get("refresh_token"):
        data.refresh_token = resp["refresh_token"]
    data.expires_at = time.time() + int(resp.get("expires_in", 86399))
    data.scope = resp.get("scope", data.scope)
    data.refreshed_at = time.time()
    return data


def authorize_url(client_id: str, redirect_uri: str, state: str, scopes: str = DEFAULT_SCOPES) -> str:
    q = urllib.parse.urlencode({
        "client_id": client_id,
        "response_type": "code",
        "redirect_uri": redirect_uri,
        "scope": scopes,
        "state": state,
    }, quote_via=urllib.parse.quote)
    return f"{AUTHORIZE_URL}?{q}"


def new_state() -> str:
    return secrets.token_urlsafe(24)


def parse_redirect(pasted: str, expected_state: str) -> str:
    """Accept either the full redirected URL or a bare code; return the code."""
    pasted = pasted.strip()
    if "code=" not in pasted and "://" not in pasted:
        return pasted  # bare code
    query = urllib.parse.urlparse(pasted).query or pasted
    params = urllib.parse.parse_qs(query)
    if "error" in params:
        raise AuthError(f"Authorization failed: {params['error'][0]}")
    state = params.get("state", [""])[0]
    if state != expected_state:
        raise AuthError("State mismatch: the pasted URL is not from this setup run")
    code = params.get("code", [""])[0]
    if not code:
        raise AuthError("No code= in the pasted URL")
    return code


def exchange_code(token_file: Path, client_id: str, client_secret: str,
                  redirect_uri: str, code: str) -> TokenData:
    resp = net.request("POST", TOKEN_URL, headers={"Authorization": _basic(client_id, client_secret)},
                        form={"grant_type": "authorization_code", "code": code,
                              "client_id": client_id, "redirect_uri": redirect_uri})
    data = _apply_token_response(TokenData(client_id, client_secret, redirect_uri), resp)
    if not data.refresh_token:
        raise AuthError("Token response had no refresh_token")
    with _locked(token_file):
        save_tokens(token_file, data)
    return data


def refresh(token_file: Path) -> TokenData:
    """Spend the stored refresh token; persist the rotated pair before returning."""
    with _locked(token_file):
        data = load_tokens(token_file)
        resp = net.request("POST", data.token_url or TOKEN_URL, headers=_auth_headers(data),
                            form={"grant_type": "refresh_token", "refresh_token": data.refresh_token,
                                  "client_id": data.client_id})
        data = _apply_token_response(data, resp)
        save_tokens(token_file, data)
    log.info("Refreshed SmartThings token (access valid %.1fh)", data.access_valid_for() / 3600)
    return data


def access_token(token_file: Path, override: Optional[str] = None, reuse: bool = False) -> str:
    """Refresh on every run (keeps the refresh token alive). If the refresh fails
    for a transient reason but the cached access token is still good, use it.

    reuse=True: use the cached access token while it has 10+ minutes left, so
    frequent callers (the watchdog, the web page) don't rotate the refresh token
    every time."""
    if override:
        return override
    if reuse:
        cached = load_tokens(token_file)
        if cached.access_valid_for() > 600:
            return cached.access_token
    try:
        return refresh(token_file).access_token
    except net.HTTPError as exc:
        if exc.status in (400, 401):
            raise AuthError(f"Refresh token rejected ({exc.status}); run `sabbath-mode setup` again. {exc.body[:200]}")
        cached = load_tokens(token_file)
        if cached.access_valid_for() > 300:
            log.warning("Token refresh failed (%s); using cached access token", exc)
            return cached.access_token
        raise
    except OSError as exc:  # network down etc.
        cached = load_tokens(token_file)
        if cached.access_valid_for() > 300:
            log.warning("Token refresh failed (%s); using cached access token", exc)
            return cached.access_token
        raise


# ---------------------------------------------------------------- CLI-style login (no paid plan)

def pkce_pair() -> tuple:
    import hashlib
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(32)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


def cli_authorize_url(challenge: str) -> str:
    q = urllib.parse.urlencode({
        "scope": CLI_SCOPE, "response_type": "code", "client_id": CLI_CLIENT_ID,
        "code_challenge": challenge, "code_challenge_method": "S256",
        "redirect_uri": CLI_REDIRECT_URI, "client_type": "USER_LEVEL",
    })
    return f"{CLI_AUTH_BASE}/authorize?{q}"


def cli_exchange_code(token_file: Path, code: str, verifier: str) -> TokenData:
    resp = net.request("POST", f"{CLI_AUTH_BASE}/token",
                       form={"grant_type": "authorization_code", "client_id": CLI_CLIENT_ID,
                             "code_verifier": verifier, "code": code, "redirect_uri": CLI_REDIRECT_URI})
    data = _apply_token_response(TokenData(CLI_CLIENT_ID, "", CLI_REDIRECT_URI, token_url=CLI_REFRESH_URL), resp)
    if not data.refresh_token:
        raise AuthError("Token response had no refresh_token")
    with _locked(token_file):
        save_tokens(token_file, data)
    return data


def import_cli_credentials(token_file: Path, cli_file: Path, profile: str = "default") -> TokenData:
    """Take over the SmartThings CLI's saved login (credentials.json).

    Refresh tokens are single-use, so after the first refresh here the CLI on
    the machine the file came from will ask you to log in again. That's fine.
    """
    raw = json.loads(Path(cli_file).read_text())
    key = next((k for k in raw if k.split(":", 1)[0] == profile), None)
    if not key:
        raise AuthError(f"No '{profile}' profile in {cli_file}")
    info = raw[key]
    import datetime as _dt
    exp = _dt.datetime.fromisoformat(info["expires"].replace("Z", "+00:00")).timestamp()
    data = TokenData(CLI_CLIENT_ID, "", CLI_REDIRECT_URI, refresh_token=info["refreshToken"],
                     access_token=info["accessToken"], expires_at=exp, scope=info.get("scope", ""),
                     refreshed_at=time.time(), token_url=CLI_REFRESH_URL)
    with _locked(token_file):
        save_tokens(token_file, data)
    return data

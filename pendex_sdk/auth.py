"""Device authorization flow for CLI environments.

Flow (no localhost server needed — works on remote machines):
1. SDK calls POST /auth/device → gets device_code + user_code
2. SDK prints a URL for the user to visit in their browser
3. User visits URL, logs in, approves the code
4. SDK polls POST /auth/device/token until approved
5. SDK stores tokens in ~/.pendex/credentials.json

Auto-refreshes expired tokens using the stored refresh_token.
"""

import json
import logging
import os
import time
from pathlib import Path

import httpx

logger = logging.getLogger(__name__)

CREDENTIALS_DIR = Path.home() / ".pendex"
CREDENTIALS_FILE = CREDENTIALS_DIR / "credentials.json"


def _secure_chmod(path: Path):
    try:
        os.chmod(path, 0o600)
    except (OSError, NotImplementedError):
        pass


def _store_credentials(creds: dict):
    """Store credentials to ~/.pendex/credentials.json"""
    CREDENTIALS_DIR.mkdir(parents=True, exist_ok=True)
    CREDENTIALS_FILE.write_text(json.dumps(creds, indent=2))
    _secure_chmod(CREDENTIALS_FILE)


def _is_token_expired(token: str) -> bool:
    """Check if a JWT is expired (with 5 min buffer)."""
    try:
        import base64
        payload_b64 = token.split(".")[1]
        payload_b64 += "=" * (4 - len(payload_b64) % 4)
        claims = json.loads(base64.urlsafe_b64decode(payload_b64))
        exp = claims.get("exp", 0)
        return time.time() > (exp - 300)  # 5 min buffer
    except Exception:
        return True  # Assume expired if we can't decode


def _refresh_tokens(creds: dict) -> dict | None:
    """Use the refresh_token to get new id/access tokens from the server."""
    refresh_token = creds.get("refresh_token")
    base_url = creds.get("base_url", "http://localhost:8000")

    if not refresh_token:
        return None

    try:
        resp = httpx.post(
            f"{base_url}/api/v1/auth/refresh",
            json={"refresh_token": refresh_token},
            timeout=10.0,
        )
        if resp.status_code == 200:
            new_creds = resp.json()
            new_creds["base_url"] = base_url
            _store_credentials(new_creds)
            logger.info(f"Token refreshed for {new_creds.get('email', 'unknown')}")
            return new_creds
        else:
            logger.warning(f"Token refresh failed: {resp.status_code}")
            return None
    except Exception as e:
        logger.warning(f"Token refresh error: {e}")
        return None


def login(base_url: str = "http://localhost:8000", timeout: int = 600) -> dict:
    """Authenticate via device authorization flow."""
    resp = httpx.post(f"{base_url}/api/v1/auth/device")
    resp.raise_for_status()
    data = resp.json()

    device_code = data["device_code"]
    user_code = data["user_code"]
    poll_interval = data.get("interval", 3)

    approval_url = f"{base_url}/device?code={user_code}"
    print()
    print("=" * 50)
    print("  To authenticate, visit:")
    print(f"  {approval_url}")
    print()
    print(f"  Code: {user_code}")
    print("=" * 50)
    print()
    print(f"Waiting for approval (timeout: {timeout}s)...")

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(poll_interval)

        try:
            token_resp = httpx.post(
                f"{base_url}/api/v1/auth/device/token",
                json={"device_code": device_code},
            )

            if token_resp.status_code == 200:
                creds = token_resp.json()
                creds["base_url"] = base_url
                _store_credentials(creds)
                print(f"\nAuthenticated as {creds.get('email', 'unknown')}")
                return creds

            if token_resp.status_code == 202:
                continue

            raise RuntimeError(f"Device auth failed: {token_resp.text}")

        except httpx.ConnectError:
            continue

    raise TimeoutError(f"Device auth timed out after {timeout} seconds")


def get_stored_token() -> str | None:
    """Get a valid stored ID token, auto-refreshing if expired.

    Returns None if not logged in or refresh fails.
    """
    if not CREDENTIALS_FILE.exists():
        return None
    try:
        creds = json.loads(CREDENTIALS_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return None

    token = creds.get("id_token")
    if not token:
        return None

    # Check if token is expired
    if _is_token_expired(token):
        # Try to refresh
        new_creds = _refresh_tokens(creds)
        if new_creds:
            return new_creds.get("id_token")
        return None  # Refresh failed — need to re-login

    return token


def get_stored_credentials() -> dict | None:
    """Get all stored credentials, refreshing token if needed."""
    if not CREDENTIALS_FILE.exists():
        return None
    try:
        creds = json.loads(CREDENTIALS_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return None

    token = creds.get("id_token")
    if token and _is_token_expired(token):
        new_creds = _refresh_tokens(creds)
        if new_creds:
            return new_creds
        return None

    return creds


def logout():
    """Remove stored credentials."""
    if CREDENTIALS_FILE.exists():
        CREDENTIALS_FILE.unlink()
        print("Logged out.")
    else:
        print("Not logged in.")

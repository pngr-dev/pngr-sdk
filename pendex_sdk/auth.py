"""Device authorization flow for CLI environments.

Flow (no localhost server needed — works on remote machines):
1. SDK calls POST /auth/device → gets device_code + user_code
2. SDK prints a URL for the user to visit in their browser
3. User visits URL, logs in, approves the code
4. SDK polls POST /auth/device/token until approved
5. SDK stores tokens in ~/.pendex/credentials.json

Works from any terminal: Claude Code, Cursor, SSH, remote machines.
Same pattern as `gh auth login`, `az login`, Chromecast pairing.

Usage:
    from pendex_sdk.auth import login, get_stored_token

    # Interactive login (prints URL, polls for approval)
    token = login(base_url="https://your-pendex.com")

    # Use stored token
    token = get_stored_token()
"""

import json
import os
import time
from pathlib import Path

import httpx

CREDENTIALS_DIR = Path.home() / ".pendex"
CREDENTIALS_FILE = CREDENTIALS_DIR / "credentials.json"


def login(base_url: str = "http://localhost:8000", timeout: int = 600) -> dict:
    """Authenticate via device authorization flow.

    Prints a URL + code for the user to visit in their browser.
    Polls until the user approves or timeout is reached.

    Returns dict with: id_token, access_token, refresh_token, email, sub
    """
    # Step 1: Request a device code
    resp = httpx.post(f"{base_url}/api/v1/auth/device")
    resp.raise_for_status()
    data = resp.json()

    device_code = data["device_code"]
    user_code = data["user_code"]
    poll_interval = data.get("interval", 3)

    # Step 2: Show the user the approval URL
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

    # Step 3: Poll for approval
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
                creds["base_url"] = base_url  # Remember which server we logged into
                _store_credentials(creds)
                print(f"\nAuthenticated as {creds.get('email', 'unknown')}")
                return creds

            if token_resp.status_code == 202:
                continue

            raise RuntimeError(f"Device auth failed: {token_resp.text}")

        except httpx.ConnectError:
            continue

    raise TimeoutError(f"Device auth timed out after {timeout} seconds")


def _secure_chmod(path: Path):
    """Set file to owner-only access. No-op on Windows (NTFS ACLs handle this differently)."""
    try:
        os.chmod(path, 0o600)
    except (OSError, NotImplementedError):
        pass  # Windows or unsupported filesystem


def _store_credentials(creds: dict):
    """Store credentials to ~/.pendex/credentials.json"""
    CREDENTIALS_DIR.mkdir(parents=True, exist_ok=True)
    CREDENTIALS_FILE.write_text(json.dumps(creds, indent=2))
    _secure_chmod(CREDENTIALS_FILE)


def get_stored_token() -> str | None:
    """Get the stored ID token, or None if not logged in."""
    if not CREDENTIALS_FILE.exists():
        return None
    try:
        creds = json.loads(CREDENTIALS_FILE.read_text())
        return creds.get("id_token")
    except (json.JSONDecodeError, OSError):
        return None


def get_stored_credentials() -> dict | None:
    """Get all stored credentials, or None if not logged in."""
    if not CREDENTIALS_FILE.exists():
        return None
    try:
        return json.loads(CREDENTIALS_FILE.read_text())
    except (json.JSONDecodeError, OSError):
        return None


def logout():
    """Remove stored credentials."""
    if CREDENTIALS_FILE.exists():
        CREDENTIALS_FILE.unlink()
        print("Logged out.")
    else:
        print("Not logged in.")

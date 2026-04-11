"""Browser-based OAuth authentication for CLI environments.

Flow:
1. SDK starts a temporary local HTTP server on a random port
2. Opens the user's browser to the Pendex login page
3. User logs in via the web UI
4. Web UI redirects to localhost with the token
5. SDK captures the token, stores it locally
6. All subsequent SDK calls use the token

This works from any terminal: Claude Code, Cursor, VS Code, raw shell.
Same pattern as `gh auth login`, `aws sso login`, `gcloud auth login`.

Usage:
    from pendex_sdk.auth import login, get_stored_token

    # Interactive login (opens browser)
    token = login(base_url="https://pendex.dev")

    # Use stored token
    token = get_stored_token()
"""

import http.server
import json
import os
import secrets
import threading
import webbrowser
from pathlib import Path
from urllib.parse import parse_qs, urlparse

CREDENTIALS_DIR = Path.home() / ".pendex"
CREDENTIALS_FILE = CREDENTIALS_DIR / "credentials.json"


def _find_free_port() -> int:
    import socket
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("", 0))
        return s.getsockname()[1]


def login(base_url: str = "http://localhost:8000", timeout: int = 120) -> dict:
    """Open browser for authentication and wait for callback.

    Returns dict with: id_token, access_token, refresh_token, email, sub
    """
    port = _find_free_port()
    callback_url = f"http://localhost:{port}/callback"
    state = secrets.token_urlsafe(32)
    result_holder: dict = {}
    error_holder: dict = {}

    class CallbackHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            parsed = urlparse(self.path)
            if parsed.path != "/callback":
                self.send_response(404)
                self.end_headers()
                return

            params = parse_qs(parsed.query)

            # Check state
            received_state = params.get("state", [""])[0]
            if received_state != state:
                error_holder["error"] = "State mismatch — possible CSRF attack"
                self.send_response(400)
                self.end_headers()
                self.wfile.write(b"Authentication failed: state mismatch")
                return

            # Extract token data from query params
            result_holder["id_token"] = params.get("id_token", [""])[0]
            result_holder["access_token"] = params.get("access_token", [""])[0]
            result_holder["refresh_token"] = params.get("refresh_token", [""])[0]
            result_holder["email"] = params.get("email", [""])[0]
            result_holder["sub"] = params.get("sub", [""])[0]

            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"""
            <html><body style="background:#0a0a0a;color:#e5e5e5;font-family:sans-serif;
            display:flex;align-items:center;justify-content:center;height:100vh;margin:0">
            <div style="text-align:center">
            <h1 style="color:#06b6d4">Authenticated!</h1>
            <p>You can close this tab and return to your terminal.</p>
            </div></body></html>
            """)

        def log_message(self, format, *args):
            pass  # Suppress default logging

    server = http.server.HTTPServer(("127.0.0.1", port), CallbackHandler)
    server.timeout = timeout

    # Open browser to the login page with callback params
    login_url = f"{base_url}/auth/cli-login?callback_url={callback_url}&state={state}"
    print(f"Opening browser for authentication...")
    print(f"If the browser doesn't open, visit: {login_url}")
    webbrowser.open(login_url)

    # Wait for callback (single request)
    server.handle_request()
    server.server_close()

    if error_holder:
        raise RuntimeError(error_holder["error"])

    if not result_holder.get("id_token"):
        raise RuntimeError("Authentication failed — no token received")

    # Store credentials
    _store_credentials(result_holder)
    print(f"Authenticated as {result_holder.get('email', 'unknown')}")

    return result_holder


def _store_credentials(creds: dict):
    """Store credentials to ~/.pendex/credentials.json"""
    CREDENTIALS_DIR.mkdir(parents=True, exist_ok=True)
    CREDENTIALS_FILE.write_text(json.dumps(creds, indent=2))
    # Restrict permissions
    os.chmod(CREDENTIALS_FILE, 0o600)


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

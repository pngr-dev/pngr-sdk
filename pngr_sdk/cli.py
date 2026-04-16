"""Pngr CLI — authentication and utilities.

Usage:
    pngr login                    # Authenticate via browser
    pngr login --url https://...  # Custom server URL
    pngr logout                   # Remove stored credentials
    pngr whoami                   # Show current user
    pngr pending                  # Check pending items from previous sessions
    pngr pending --clear          # Clear all pending items
"""

import argparse
import sys

from pngr_sdk.auth import get_stored_credentials, login, logout
from pngr_sdk.pending import clear_pending, list_pending


def main():
    parser = argparse.ArgumentParser(prog="pngr", description="Pngr CLI")
    sub = parser.add_subparsers(dest="command")

    login_parser = sub.add_parser("login", help="Authenticate via browser")
    login_parser.add_argument("--url", default="http://localhost:8000", help="Pngr server URL")

    sub.add_parser("logout", help="Remove stored credentials")
    sub.add_parser("whoami", help="Show current user")

    pending_parser = sub.add_parser("pending", help="Check pending items from previous sessions")
    pending_parser.add_argument("--clear", action="store_true", help="Clear all pending items")
    pending_parser.add_argument("--url", default="http://localhost:8000", help="Pngr server URL")

    args = parser.parse_args()

    if args.command == "login":
        try:
            login(base_url=args.url)
        except Exception as e:
            print(f"Error: {e}", file=sys.stderr)
            sys.exit(1)

    elif args.command == "logout":
        logout()

    elif args.command == "whoami":
        creds = get_stored_credentials()
        if creds:
            print(f"Email: {creds.get('email', 'unknown')}")
            print(f"Sub:   {creds.get('sub', 'unknown')}")
        else:
            print("Not logged in. Run: pngr login")

    elif args.command == "pending":
        if args.clear:
            clear_pending()
            print("Pending items cleared.")
            return

        pending = list_pending()
        if not pending:
            print("No pending items.")
            return

        print(f"{len(pending)} pending item(s):\n")
        for entry in pending:
            print(f"  [{entry['type']}] {entry['title']}")
            print(f"    ID: {entry['item_id']}")
            print(f"    Created: {entry['created_at']}")
            print()

        print("To check their current status, use the SDK:")
        print("  d = Pngr(api_key='...')")
        print("  results = d.check_pending()")

    else:
        parser.print_help()


if __name__ == "__main__":
    main()

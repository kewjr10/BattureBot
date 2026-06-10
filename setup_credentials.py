"""
setup_credentials.py — One-time credential setup for BattureBot.

Run this once on each machine:
    pip install keyring
    python setup_credentials.py

Credentials are stored in Windows Credential Manager (encrypted).
They are never written to disk in plaintext.
On a new machine, run this script again to re-enter them.
"""

import getpass
import sys

try:
    import keyring
except ImportError:
    print("keyring not installed. Run: pip install keyring")
    sys.exit(1)

SERVICE = "BattureBot"

CREDENTIALS = [
    # (key_name, display_name, is_optional)
    ("SCHWAB_CLIENT_ID",      "Schwab Client ID",           False),
    ("SCHWAB_CLIENT_SECRET",  "Schwab Client Secret",       False),
    ("SCHWAB_ACCOUNT_ID",     "Schwab Account ID",          False),
    ("ANTHROPIC_API_KEY",     "Anthropic API Key",          False),
    ("ALPACA_API_KEY",        "Alpaca API Key",             False),
    ("ALPACA_SECRET_KEY",     "Alpaca Secret Key",          False),
    ("AIS_API_KEY",           "AIS Stream API Key",         False),
    ("FINNHUB_API_KEY",       "Finnhub API Key",            True),
    ("EIA_API_KEY",           "EIA API Key",                True),
    ("FRED_API_KEY",          "FRED API Key",               True),
    ("CLOUDFLARE_API_TOKEN",  "Cloudflare API Token",       True),
    ("ACLED_EMAIL",           "ACLED Email",                True),
    ("ACLED_PASSWORD",        "ACLED Password",             True),
    ("REDDIT_CLIENT_ID",      "Reddit Client ID",           True),
    ("REDDIT_CLIENT_SECRET",  "Reddit Client Secret",       True),
    ("GMAIL_SENDER",          "Gmail Sender Address",       True),
    ("GMAIL_APP_PASSWORD",    "Gmail App Password",         True),
    ("GMAIL_RECIPIENT",       "Gmail Recipient Address",    True),
    ("SLACK_WEBHOOK_URL",     "Slack Webhook URL",          True),
    ("UNUSUAL_WHALES_API_KEY","Unusual Whales API Key",     True),
    ("ADSB_API_KEY",          "ADS-B API Key",              True),
    ("BLUESKY_HANDLE",        "Bluesky Handle",             True),
    ("BLUESKY_APP_PASSWORD",  "Bluesky App Password",       True),
]

def prompt(display_name: str, is_optional: bool) -> str:
    tag = " (optional, press Enter to skip)" if is_optional else ""
    try:
        value = getpass.getpass(f"{display_name}{tag}: ")
    except (KeyboardInterrupt, EOFError):
        print("\nAborted.")
        sys.exit(0)
    return value.strip()

def main():
    print("\n=== BattureBot Credential Setup ===")
    print("Credentials will be stored in Windows Credential Manager.")
    print("Nothing is written to disk in plaintext.\n")

    stored = 0
    skipped = 0

    for key, display, optional in CREDENTIALS:
        existing = keyring.get_password(SERVICE, key)
        if existing:
            overwrite = input(f"{display} already stored. Overwrite? [y/N]: ").strip().lower()
            if overwrite != "y":
                skipped += 1
                continue

        value = prompt(display, optional)
        if not value and optional:
            skipped += 1
            continue
        if not value and not optional:
            print(f"  ! {display} is required — skipping for now, bot may fail without it.")
            skipped += 1
            continue

        keyring.set_password(SERVICE, key, value)
        print(f"  ✓ {display} stored.")
        stored += 1

    print(f"\nDone. {stored} credential(s) stored, {skipped} skipped.")
    print("Run again at any time to update individual values.")

if __name__ == "__main__":
    main()

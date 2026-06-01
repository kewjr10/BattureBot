"""
schwab_auth.py — Schwab OAuth 2.0 Token Manager
================================================
Run this script once to authenticate:
    python schwab_auth.py

It will:
  1. Open your browser to Schwab's login page
  2. Ask you to paste the redirect URL after login
  3. Exchange the auth code for tokens
  4. Save tokens to schwab_tokens.json

The SwingTradingBot will use this module to load and auto-refresh tokens.
Tokens expire every 30 minutes; refresh tokens last 7 days.
After 7 days, re-run this script.
"""

import os
import json
import base64
import time
import webbrowser
import requests
import logging
from datetime import datetime, timedelta
from urllib.parse import urlencode, urlparse, parse_qs
from typing import Optional, Dict

logger = logging.getLogger(__name__)

TOKEN_FILE = "schwab_tokens.json"
AUTH_BASE  = "https://api.schwabapi.com/v1/oauth"


class SchwabTokenManager:
    def __init__(self, client_id: str, client_secret: str, redirect_uri: str = "https://127.0.0.1"):
        self.client_id = client_id
        self.client_secret = client_secret
        self.redirect_uri = redirect_uri
        self._tokens: Optional[Dict] = None

    # ── Internal helpers ─────────────────────────────────────

    def _basic_header(self) -> str:
        creds = f"{self.client_id}:{self.client_secret}"
        return "Basic " + base64.b64encode(creds.encode()).decode()

    def _save_tokens(self, token_data: Dict):
        token_data["saved_at"] = datetime.now().isoformat()
        with open(TOKEN_FILE, "w") as f:
            json.dump(token_data, f, indent=2)
        self._tokens = token_data
        logger.info(f"Tokens saved to {TOKEN_FILE}")

    def _load_tokens(self) -> Optional[Dict]:
        if not os.path.exists(TOKEN_FILE):
            return None
        with open(TOKEN_FILE, "r") as f:
            return json.load(f)

    def _is_access_token_valid(self, tokens: Dict) -> bool:
        saved_at = datetime.fromisoformat(tokens["saved_at"])
        expires_in = tokens.get("expires_in", 1800)  # Schwab tokens = 30 min
        return datetime.now() < saved_at + timedelta(seconds=expires_in - 60)

    def _is_refresh_token_valid(self, tokens: Dict) -> bool:
        saved_at = datetime.fromisoformat(tokens["saved_at"])
        # Refresh tokens last 7 days
        return datetime.now() < saved_at + timedelta(days=7)

    # ── OAuth Step 1: Authorization URL ─────────────────────

    def get_auth_url(self) -> str:
        params = {
            "client_id": self.client_id,
            "redirect_uri": self.redirect_uri,
            "response_type": "code",
            "scope": "readonly trading",
        }
        return f"{AUTH_BASE}/authorize?" + urlencode(params)

    # ── OAuth Step 2: Exchange auth code for tokens ──────────

    def exchange_code(self, auth_code: str) -> bool:
        resp = requests.post(
            f"{AUTH_BASE}/token",
            headers={
                "Authorization": self._basic_header(),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={
                "grant_type": "authorization_code",
                "code": auth_code,
                "redirect_uri": self.redirect_uri,
            },
            timeout=15,
        )
        if resp.status_code == 200:
            self._save_tokens(resp.json())
            return True
        logger.error(f"Token exchange failed: {resp.status_code} {resp.text}")
        return False

    # ── OAuth Step 3: Refresh access token ──────────────────

    def refresh_access_token(self) -> bool:
        tokens = self._load_tokens()
        if not tokens or not tokens.get("refresh_token"):
            logger.error("No refresh token available. Re-run schwab_auth.py.")
            return False

        if not self._is_refresh_token_valid(tokens):
            logger.error("Refresh token expired (>7 days). Re-run schwab_auth.py.")
            return False

        resp = requests.post(
            f"{AUTH_BASE}/token",
            headers={
                "Authorization": self._basic_header(),
                "Content-Type": "application/x-www-form-urlencoded",
            },
            data={
                "grant_type": "refresh_token",
                "refresh_token": tokens["refresh_token"],
            },
            timeout=15,
        )
        if resp.status_code == 200:
            new_tokens = resp.json()
            # Preserve refresh token if not returned
            if "refresh_token" not in new_tokens:
                new_tokens["refresh_token"] = tokens["refresh_token"]
            self._save_tokens(new_tokens)
            logger.info("Access token refreshed successfully.")
            return True

        logger.error(f"Token refresh failed: {resp.status_code} {resp.text}")
        return False

    # ── Public: Get valid access token ──────────────────────

    def get_access_token(self) -> Optional[str]:
        """Returns a valid access token, refreshing if needed."""
        tokens = self._load_tokens()

        if tokens and self._is_access_token_valid(tokens):
            return tokens["access_token"]

        if tokens and self._is_refresh_token_valid(tokens):
            if self.refresh_access_token():
                return self._load_tokens()["access_token"]

        logger.error("No valid tokens. Run: python schwab_auth.py")
        return None

    # ── Interactive first-time setup ─────────────────────────

    def interactive_setup(self):
        """Run once to authenticate and save tokens."""
        print("\n" + "="*55)
        print("  Schwab API — First-Time Authentication Setup")
        print("="*55)

        auth_url = self.get_auth_url()
        print(f"\nOpening browser to Schwab login...\n")
        print(f"URL: {auth_url}\n")
        webbrowser.open(auth_url)

        print("After logging in, Schwab will redirect to a URL like:")
        print("  https://127.0.0.1/?code=XXXX&session=YYYY\n")
        print("The page will show an error (that's normal — copy the URL anyway).\n")

        redirect_url = input("Paste the full redirect URL here: ").strip()

        # Extract auth code from URL
        try:
            parsed = urlparse(redirect_url)
            params = parse_qs(parsed.query)
            auth_code = params.get("code", [None])[0]
            if not auth_code:
                print("❌ Could not find 'code' in the URL. Please try again.")
                return False
        except Exception as e:
            print(f"❌ Error parsing URL: {e}")
            return False

        print("\nExchanging authorization code for tokens...")
        if self.exchange_code(auth_code):
            print(f"✅ Authentication successful! Tokens saved to {TOKEN_FILE}")
            print("   Access tokens expire every 30 minutes (auto-refreshed).")
            print("   Refresh tokens expire in 7 days — re-run this script then.\n")
            return True
        else:
            print("❌ Authentication failed. Check your Client ID and Secret.")
            return False


# ── Run as standalone setup script ──────────────────────────
if __name__ == "__main__":
    import sys

    import config as _cfg
    client_id     = _cfg.SCHWAB_CLIENT_ID
    client_secret = _cfg.SCHWAB_CLIENT_SECRET

    if not client_id or not client_secret:
        print("❌ SCHWAB_CLIENT_ID and SCHWAB_CLIENT_SECRET must be set in config.py")
        sys.exit(1)

    manager = SchwabTokenManager(client_id, client_secret)
    success = manager.interactive_setup()
    sys.exit(0 if success else 1)

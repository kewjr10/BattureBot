"""
schwab_connection_test.py — Pre-flight check for Schwab paperMoney connectivity.

Usage:
    python schwab_connection_test.py

Expected output (all checks passing):
    ✓ Auth tokens valid  (expires in Xm)
    ✓ Accounts reachable — 2 account(s) found
      [0]  accountNumber=15355489  hashValue=ABCD1234...  (BROKERAGE)
      [1]  accountNumber=PAPER123  hashValue=EFGH5678...  (PAPER)   ← use this hash
    ✓ Account accessible via SCHWAB_PAPER_ACCOUNT_HASH
         Equity:       $100,000.00
         Buying power: $200,000.00
         Open positions: 0
    ✓ Market data: AAPL last=$XXX.XX  bid=$XXX.XX  ask=$XXX.XX
    ✓ All checks passed — ready for paperMoney

On failure, each check prints what is missing and what to do next.
"""

import os
import sys
import json
import requests
from datetime import datetime, timedelta
from pathlib import Path

# ── Make sure we can find project modules ─────────────────────────────────────
sys.path.insert(0, str(Path(__file__).parent))

PASS = "✓"
FAIL = "✗"
WARN = "⚠"

_errors = []


def _ok(msg: str) -> None:
    print(f"  {PASS} {msg}")


def _fail(msg: str, hint: str = "") -> None:
    print(f"  {FAIL} {msg}")
    if hint:
        print(f"    → {hint}")
    _errors.append(msg)


def _warn(msg: str) -> None:
    print(f"  {WARN} {msg}")


# ── Check 1: config keys ───────────────────────────────────────────────────────
print("\n[1] Config keys")
try:
    import config as _cfg
    missing = []
    for key in ("SCHWAB_CLIENT_ID", "SCHWAB_CLIENT_SECRET", "SCHWAB_REDIRECT_URI"):
        if not getattr(_cfg, key, ""):
            missing.append(key)
    if missing:
        _fail(f"Missing config keys: {', '.join(missing)}",
              "Add them to config.py (NEVER commit this file).")
    else:
        _ok("SCHWAB_CLIENT_ID, SCHWAB_CLIENT_SECRET, SCHWAB_REDIRECT_URI are set")

    paper_hash = getattr(_cfg, "SCHWAB_PAPER_ACCOUNT_HASH", "")
    if not paper_hash:
        _warn("SCHWAB_PAPER_ACCOUNT_HASH is not set in config.py — "
              "run this script first to find it, then add it")
except ImportError as e:
    _fail(f"Cannot import config.py: {e}")
    sys.exit(1)


# ── Check 2: token file ────────────────────────────────────────────────────────
print("\n[2] Token file (schwab_tokens.json)")
TOKEN_FILE = Path(__file__).parent / "schwab_tokens.json"
_token_data = None
if not TOKEN_FILE.exists():
    _fail(
        "schwab_tokens.json not found",
        "Run: python schwab_auth.py   to complete the OAuth2 flow and save tokens.",
    )
else:
    try:
        _token_data = json.loads(TOKEN_FILE.read_text())
        saved_at = datetime.fromisoformat(_token_data["saved_at"])
        expires_in = _token_data.get("expires_in", 1800)
        access_expires = saved_at + timedelta(seconds=expires_in)
        refresh_expires = saved_at + timedelta(days=7)
        now = datetime.now()

        if now >= access_expires:
            _warn(f"Access token expired {int((now - access_expires).total_seconds() / 60)}m ago "
                  "(will auto-refresh on first API call)")
        else:
            mins_left = int((access_expires - now).total_seconds() / 60)
            _ok(f"Access token valid  (expires in ~{mins_left}m)")

        if now >= refresh_expires:
            _fail(
                f"Refresh token EXPIRED — expired {(now - refresh_expires).days}d ago",
                "Run: python schwab_auth.py   to re-authenticate.",
            )
        else:
            days_left = (refresh_expires - now).days
            _ok(f"Refresh token valid  (expires in ~{days_left}d)")
    except (KeyError, ValueError) as e:
        _fail(f"schwab_tokens.json is malformed: {e}",
              "Run: python schwab_auth.py   to regenerate tokens.")


# ── Check 3: get a valid access token ─────────────────────────────────────────
print("\n[3] Auth — get valid access token")
_access_token = None
try:
    from schwab_auth import SchwabTokenManager
    _tm = SchwabTokenManager(
        _cfg.SCHWAB_CLIENT_ID,
        _cfg.SCHWAB_CLIENT_SECRET,
        getattr(_cfg, "SCHWAB_REDIRECT_URI", "https://127.0.0.1"),
    )
    _access_token = _tm.get_access_token()
    if _access_token:
        _ok(f"get_access_token() returned a token  (length: {len(_access_token)})")
    else:
        _fail(
            "get_access_token() returned None",
            "Tokens may be expired. Run: python schwab_auth.py",
        )
except Exception as e:
    _fail(f"SchwabTokenManager error: {e}",
          "Check SCHWAB_CLIENT_ID / SCHWAB_CLIENT_SECRET in config.py.")


# ── Check 4: list accounts ─────────────────────────────────────────────────────
print("\n[4] Accounts — GET /trader/v1/accounts/accountNumbers")
TRADER_URL = "https://api.schwabapi.com/trader/v1"
_account_list = []

if _access_token:
    headers = {
        "Authorization": f"Bearer {_access_token}",
        "Content-Type":  "application/json",
    }
    try:
        resp = requests.get(
            f"{TRADER_URL}/accounts/accountNumbers",
            headers=headers,
            timeout=10,
        )
        if resp.ok:
            _account_list = resp.json() or []
            _ok(f"Accounts reachable — {len(_account_list)} account(s) found")
            for i, acct in enumerate(_account_list):
                num  = acct.get("accountNumber", "?")
                hval = acct.get("hashValue", "?")
                # Schwab doesn't expose account type in this endpoint directly
                flag = " ← use this hash for SCHWAB_PAPER_ACCOUNT_HASH" if i == 0 else ""
                print(f"     [{i}]  accountNumber={num}  "
                      f"hashValue={hval[:8]}...{hval[-4:] if len(hval) > 8 else hval}"
                      f"{flag}")
            if _account_list and not paper_hash:
                print()
                print("  *** To proceed, add to config.py:")
                for acct in _account_list:
                    print(f"       SCHWAB_PAPER_ACCOUNT_HASH = \"{acct.get('hashValue', '')}\""
                          f"  # accountNumber={acct.get('accountNumber', '')}")
                print("  *** Then re-run this script.")
        else:
            _fail(
                f"GET /accounts/accountNumbers returned {resp.status_code}: {resp.text[:200]}",
                "Check that your Schwab app has the 'trader' scope enabled in the developer portal.",
            )
    except requests.exceptions.ConnectionError:
        _fail("Cannot reach api.schwabapi.com — check network / proxy.",
              "VPN or corporate proxy may be blocking the connection.")
    except Exception as e:
        _fail(f"Accounts request error: {e}")
else:
    _warn("Skipping — no access token available")


# ── Check 5: account accessible via paper hash ────────────────────────────────
print("\n[5] Paper account — GET /trader/v1/accounts/{hash}")

if _access_token and paper_hash:
    try:
        resp = requests.get(
            f"{TRADER_URL}/accounts/{paper_hash}",
            headers=headers,
            params={"fields": "positions"},
            timeout=10,
        )
        if resp.ok:
            data     = resp.json()
            bal      = (data.get("securitiesAccount", {})
                        .get("currentBalances", {}))
            equity   = float(bal.get("equity", 0.0))
            bp       = float(bal.get("buyingPower", 0.0))
            positions = (data.get("securitiesAccount", {})
                        .get("positions", [])) or []
            _ok(f"Account accessible via SCHWAB_PAPER_ACCOUNT_HASH")
            print(f"       Equity:        ${equity:>12,.2f}")
            print(f"       Buying power:  ${bp:>12,.2f}")
            print(f"       Open positions: {len(positions)}")
            if positions:
                for pos in positions[:5]:
                    sym = pos.get("instrument", {}).get("symbol", "?")
                    qty = float(pos.get("longQuantity", 0)) - float(pos.get("shortQuantity", 0))
                    print(f"         {sym:>6}: {qty:+.0f} shares")
                if len(positions) > 5:
                    print(f"         ... and {len(positions) - 5} more")
        else:
            _fail(
                f"GET /accounts/{paper_hash[:8]}... returned {resp.status_code}: {resp.text[:200]}",
                "Verify SCHWAB_PAPER_ACCOUNT_HASH is the correct hashValue from check [4].",
            )
    except Exception as e:
        _fail(f"Paper account request error: {e}")
elif _access_token and not paper_hash:
    _warn("SCHWAB_PAPER_ACCOUNT_HASH not set — skipping account check. "
          "Set it from the list in check [4] above.")
else:
    _warn("Skipping — no access token available")


# ── Check 6: market data quote ────────────────────────────────────────────────
print("\n[6] Market data — GET /marketdata/v1/quotes?symbols=AAPL")
MARKET_DATA_URL = "https://api.schwabapi.com/marketdata/v1"

if _access_token:
    try:
        resp = requests.get(
            f"{MARKET_DATA_URL}/quotes",
            headers=headers,
            params={"symbols": "AAPL", "fields": "quote"},
            timeout=10,
        )
        if resp.ok:
            data = resp.json()
            if "AAPL" in data:
                q     = data["AAPL"].get("quote", {})
                last  = q.get("lastPrice") or q.get("mark", 0.0)
                bid   = q.get("bidPrice", 0.0)
                ask   = q.get("askPrice", 0.0)
                vol   = q.get("totalVolume", 0)
                _ok(f"Market data: AAPL  last=${last:.2f}  bid=${bid:.2f}  ask=${ask:.2f}  "
                    f"vol={vol:,}")
            else:
                _warn(f"AAPL not in response: {list(data.keys())[:5]}")
        else:
            _fail(
                f"GET /marketdata/v1/quotes returned {resp.status_code}: {resp.text[:200]}",
                "Check that your Schwab app has the 'marketdata' scope enabled.",
            )
    except Exception as e:
        _fail(f"Market data request error: {e}")
else:
    _warn("Skipping — no access token available")


# ── Summary ────────────────────────────────────────────────────────────────────
print()
if not _errors:
    print(f"  {PASS} All checks passed — ready for paperMoney")
    print()
    if not paper_hash:
        print("  Next step: set SCHWAB_PAPER_ACCOUNT_HASH in config.py (see check [4])")
        print("             then change BROKER_MODE = \"SCHWAB_PAPER\" in config.py")
        print("             then restart BattureBot-Main")
    else:
        print("  To activate: set BROKER_MODE = \"SCHWAB_PAPER\" in config.py")
        print("  Then restart: schtasks /run /tn \"batture-service-start\"")
else:
    print(f"  {FAIL} {len(_errors)} check(s) failed — resolve before switching to Schwab:")
    for i, err in enumerate(_errors, 1):
        print(f"    {i}. {err}")
    print()
    print("  See agents/human_action_required.md item 16 for full setup steps.")
    sys.exit(1)

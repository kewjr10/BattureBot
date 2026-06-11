"""
Non-interactive keyring migration for BattureBot.
Reads credentials from the existing config.py (plaintext) and stores them
in Windows Credential Manager via keyring, then replaces config.py with
config_keyring.py content.

Run once:
    pip install keyring --break-system-packages   (or pip install keyring)
    python _migrate_to_keyring.py

No values are printed to stdout — only counts are reported.
"""
import importlib
import os
import shutil
import sys

# Ensure Unicode-safe console output on Windows (cp1252 default chokes on
# box-drawing / arrow glyphs used in status messages below).
try:
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
except (AttributeError, ValueError):
    pass

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, ROOT)

# ── Install keyring if needed ────────────────────────────────────────────────
try:
    import keyring
except ImportError:
    import subprocess
    print("Installing keyring...")
    subprocess.run([sys.executable, "-m", "pip", "install", "keyring", "--quiet"], check=True)
    import keyring
    print("keyring installed.")

# ── Load current config ──────────────────────────────────────────────────────
try:
    import config as _cfg
except Exception as e:
    sys.exit(f"Cannot import config.py: {e}")

SERVICE = "BattureBot"

# All the credentials to migrate — (config_attr, keyring_key, required)
CREDS = [
    ("SCHWAB_CLIENT_ID",        "SCHWAB_CLIENT_ID",        True),
    ("SCHWAB_CLIENT_SECRET",    "SCHWAB_CLIENT_SECRET",    True),
    ("SCHWAB_ACCOUNT_ID",       "SCHWAB_ACCOUNT_ID",       True),
    ("ANTHROPIC_API_KEY",       "ANTHROPIC_API_KEY",       True),
    ("ALPACA_API_KEY",          "ALPACA_API_KEY",           True),
    ("ALPACA_SECRET_KEY",       "ALPACA_SECRET_KEY",        True),
    ("AIS_API_KEY",             "AIS_API_KEY",              True),
    ("FINNHUB_API_KEY",         "FINNHUB_API_KEY",          False),
    ("EIA_API_KEY",             "EIA_API_KEY",              False),
    ("FRED_API_KEY",            "FRED_API_KEY",             False),
    ("CLOUDFLARE_API_TOKEN",    "CLOUDFLARE_API_TOKEN",     False),
    ("ACLED_EMAIL",             "ACLED_EMAIL",              False),
    ("ACLED_PASSWORD",          "ACLED_PASSWORD",           False),
    ("REDDIT_CLIENT_ID",        "REDDIT_CLIENT_ID",         False),
    ("REDDIT_CLIENT_SECRET",    "REDDIT_CLIENT_SECRET",     False),
    ("GMAIL_SENDER",            "GMAIL_SENDER",             False),
    ("GMAIL_APP_PASSWORD",      "GMAIL_APP_PASSWORD",       False),
    ("GMAIL_RECIPIENT",         "GMAIL_RECIPIENT",          False),
    ("SLACK_WEBHOOK_URL",       "SLACK_WEBHOOK_URL",        False),
    ("UNUSUAL_WHALES_API_KEY",  "UNUSUAL_WHALES_API_KEY",   False),
    ("ADSB_API_KEY",            "ADSB_API_KEY",             False),
    ("BLUESKY_HANDLE",          "BLUESKY_HANDLE",           False),
    ("BLUESKY_APP_PASSWORD",    "BLUESKY_APP_PASSWORD",     False),
    # QuantConnect
    ("QC_USER_ID",              "QC_USER_ID",               False),
    ("QC_API_TOKEN",            "QC_API_TOKEN",             False),
    # OANDA (forex/futures broker)
    ("OANDA_API_KEY",           "OANDA_API_KEY",            False),
    ("OANDA_ACCOUNT_ID",        "OANDA_ACCOUNT_ID",         False),
    # NASA FIRMS (wildfire / thermal anomaly)
    ("FIRMS_API_KEY",           "FIRMS_API_KEY",            False),
    # Copernicus / CDSE (Sentinel SAR)
    ("COPERNICUS_USER",         "COPERNICUS_USER",          False),
    ("COPERNICUS_PASS",         "COPERNICUS_PASS",          False),
    # Schwab paper account hash
    ("SCHWAB_PAPER_ACCOUNT_HASH", "SCHWAB_PAPER_ACCOUNT_HASH", False),
]

# ── Migrate ──────────────────────────────────────────────────────────────────
stored = skipped = errors = 0
missing_required = []

print(f"\nMigrating {len(CREDS)} credentials to Windows Credential Manager...")

for attr, key, required in CREDS:
    value = getattr(_cfg, attr, None)
    if not value:
        if required:
            missing_required.append(attr)
        skipped += 1
        continue
    try:
        keyring.set_password(SERVICE, key, str(value))
        stored += 1
    except Exception as e:
        print(f"  ERROR storing {key}: {e}")
        errors += 1

print(f"  Stored:  {stored}")
print(f"  Skipped: {skipped} (empty/missing optional)")
if errors:
    print(f"  Errors:  {errors}")
if missing_required:
    print(f"  WARNING — missing required attrs: {missing_required}")
    print("  The bot will fail to start until these are populated.")

# ── Verify a round-trip on a known-required key ──────────────────────────────
test_attr = "ALPACA_API_KEY"
test_val = getattr(_cfg, test_attr, None)
if test_val:
    rt = keyring.get_password(SERVICE, test_attr)
    if rt != test_val:
        sys.exit(f"\nRound-trip check FAILED for {test_attr} — aborting config swap.")
    print(f"\nRound-trip check passed ({test_attr}).")
else:
    print("\nSkipping round-trip check (ALPACA_API_KEY not in config).")

# ── Backup current config.py then replace with keyring version ───────────────
config_py   = os.path.join(ROOT, "config.py")
backup_py   = os.path.join(ROOT, "config.py.bak")
keyring_src = os.path.join(ROOT, "config_keyring.py")

if not os.path.exists(keyring_src):
    sys.exit(f"\nconfig_keyring.py not found at {keyring_src} — aborting swap.")

# Make backup
shutil.copy2(config_py, backup_py)
print(f"Backup: config.py → config.py.bak")

# Overwrite config.py with keyring-backed version
shutil.copy2(keyring_src, config_py)
print(f"Swapped config.py with config_keyring.py content.")

# ── Quick smoke-test: import the new config.py ────────────────────────────────
# Unload the old module so reimport hits the new file
if "config" in sys.modules:
    del sys.modules["config"]

try:
    import config as _new_cfg
    # Spot-check a required attr resolves to a non-empty string
    ak = getattr(_new_cfg, "ALPACA_API_KEY", "")
    if not ak:
        raise ValueError("ALPACA_API_KEY resolved to empty string")
    print(f"Smoke-test: new config.py imported OK (ALPACA_API_KEY present).")
except Exception as e:
    # Rollback
    shutil.copy2(backup_py, config_py)
    sys.exit(
        f"\nSmoke-test FAILED — rolled back to original config.py.\n"
        f"Error: {e}\n"
        f"Run 'python setup_credentials.py' to interactively fill missing values, "
        f"then retry this script."
    )

print(
    "\nMigration complete.\n"
    "  • Credentials are now in Windows Credential Manager.\n"
    "  • config.py now reads from keyring (no plaintext secrets).\n"
    "  • Backup saved as config.py.bak (delete when satisfied).\n"
    "  • Restart the bot to verify: python restart_bot.py\n"
)

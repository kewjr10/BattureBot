# ============================================================
# config.template.py — copy to config.py and fill in values.
# config.py is in .gitignore and must never be committed.
# ============================================================

# ── Schwab ───────────────────────────────────────────────────────────────────
SCHWAB_CLIENT_ID     = ""
SCHWAB_CLIENT_SECRET = ""
SCHWAB_ACCOUNT_ID    = ""
SCHWAB_REDIRECT_URI  = "https://127.0.0.1"

# ── Anthropic ─────────────────────────────────────────────────────────────────
ANTHROPIC_API_KEY = ""

# ── Finnhub ───────────────────────────────────────────────────────────────────
FINNHUB_API_KEY = ""

# ── Reddit ────────────────────────────────────────────────────────────────────
REDDIT_CLIENT_ID     = ""
REDDIT_CLIENT_SECRET = ""
REDDIT_USER_AGENT    = "BattureBot/1.0"
REDDIT_SUBREDDITS    = [
    "worldnews", "geopolitics", "investing", "stocks", "economy",
    "wallstreetbets", "MacroEconomics", "options", "SecurityAnalysis", "ThetaGang",
    "Intelligence", "StockMarket", "OptionsWheel", "Forex"
]

# ── Gmail ─────────────────────────────────────────────────────────────────────
GMAIL_SENDER       = ""
GMAIL_APP_PASSWORD = ""
GMAIL_RECIPIENT    = ""

# ── Slack ─────────────────────────────────────────────────────────────────────
SLACK_WEBHOOK_URL = ""

# ── Maritime & Aviation ───────────────────────────────────────────────────────
AIS_API_KEY  = ""
ADSB_API_KEY = ""

# ── Geopolitical / Economic ───────────────────────────────────────────────────
ACLED_ACCESS_TOKEN   = ""   # deprecated — kept for reference
ACLED_EMAIL          = ""
ACLED_PASSWORD       = ""
EIA_API_KEY          = ""
FRED_API_KEY         = ""
CLOUDFLARE_API_TOKEN = ""

# ── Options Flow ──────────────────────────────────────────────────────────────
UNUSUAL_WHALES_API_KEY = ""

# ── Macro risk thresholds (0–100 scale) ───────────────────────────────────────
MACRO_RISK_HALT  = 65
MACRO_RISK_CLOSE = 85

# ── Alpaca (paper trading) ────────────────────────────────────────────────────
ALPACA_API_KEY    = ""
ALPACA_SECRET_KEY = ""

# ── Broker selection ──────────────────────────────────────────────────────────
# BACKTEST = SimBroker (no network), PAPER = AlpacaBroker, LIVE = SchwabBroker
BROKER_MODE = "PAPER"

# ── Futures bot kill-switch ───────────────────────────────────────────────────
# futures_bot.py paper-simulates only while this is False. Keep False until the
# Schwab futures account is live AND coordinator sign-off is recorded.
FUTURES_LIVE = False

# ── Live-trading safety checks ────────────────────────────────────────────────
EXPECTED_ACCOUNT_SUFFIX = ""   # last 4 digits of live Schwab account number; "" skips check
TRADING_MODE            = "PAPER"  # must be set to "LIVE" to activate SchwabBroker

# ── Legacy flag ───────────────────────────────────────────────────────────────
DRY_RUN = True

# ── Watchlist ─────────────────────────────────────────────────────────────────
WATCHLIST = None

"""resume_bot.py — clear the poison-pill stop for swing_trading_bot_v2.

Removes data/HALT so the bot can be restarted normally. Removing the file
does NOT restart a stopped bot; relaunch the bot/service after clearing.
"""
from pathlib import Path

h = Path("data/HALT")
if h.exists():
    h.unlink()
    print("HALT file removed.")
else:
    print("No HALT file present.")

"""halt_bot.py — poison-pill stop for swing_trading_bot_v2.

Creates data/HALT. The live bot checks for this file first thing each
scheduler cycle and shuts down cleanly on the next pass (within ~30s).
Run tools/resume_bot.py to clear it before restarting.
"""
from pathlib import Path

Path("data/HALT").touch()
print("HALT file created. Bot will stop on next cycle.")

"""One-shot live test for trade_decider.ClaudeDecider.

Builds a minimal signal block centered on JPM (the symbol that scored 9.0
today on EMA-bearish + MACD cross + ADX 41 + RSI 42 + ROC negative) and
calls decide_batch. Pass criteria:
  - returns a list (parser worked; not the empty-list-on-parse-fail sentinel)
  - decision dict was non-None (no error log line)
Run: python _test_decider_jpm.py
"""

import json
import logging
import sys

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    stream=sys.stdout,
)

import trade_decider


def main():
    signal_block = {
        "timestamp": "2026-05-28T16:00:00-04:00",
        "watchlist": ["JPM", "BAC", "SMH", "FXY", "GLD"],
        "geopolitical_events": [
            {
                "source": "GDELT",
                "summary": "US-Iran tentative 60-day ceasefire MOU pending Trump approval",
                "severity": "HIGH",
            }
        ],
        "aviation_anomalies": {"count": 240, "notes": "ADS-B healthy"},
        "maritime_anomalies": [],
        "satellite_intelligence": [],
        "infrastructure_alerts": [],
        "gps_jamming_zones": [],
        "news_sentiment": {"market": "neutral_to_bullish", "spx_at_record": True},
        "reddit_trading_sentiment": {
            "wsb_extreme_bullish": False,
            "top_tickers": ["NVDA", "TSLA"],
        },
        "reddit_conflict_signals": [],
        "unusual_options_flow": {
            "JPM": [{"type": "PUT", "vol_oi_ratio": 4.1}],
            "put_call_ratios": {"JPM": 1.8},
            "high_skew_tickers": [],
        },
        "earnings_calendar": {"earnings_in_3_days": []},
        "macro_events": [
            {
                "event": "PCE_RELEASED",
                "headline_mom": 0.4,
                "headline_yoy": 3.8,
                "core_mom": 0.2,
                "core_yoy": 3.3,
            }
        ],
        "fred_indicators": {"T10Y2Y": 0.48, "UNRATE": 4.3, "CPI": 332.407},
        "eia_energy": {"crude_change_mbbl": -17.78, "regime": "BULLISH_OIL"},
        "technical_signals": [
            {
                "symbol": "JPM",
                "direction": "SHORT",
                "score": 9.0,
                "ema_trend": "BEARISH",
                "macd": "BEARISH_CROSS",
                "adx": 41,
                "rsi": 42,
                "roc": "NEGATIVE",
                "notes": "Confluence bearish on financials; rates pressure + skew",
            }
        ],
    }

    decider = trade_decider.ClaudeDecider()
    print(f"MODEL_ROUTINE={decider.MODEL_ROUTINE!r}  MODEL_HIGH_CONVICTION={decider.MODEL_HIGH_CONVICTION!r}")
    candidates = decider.decide_batch(signal_block)

    print("---- RESULT ----")
    print(f"halt_trading: {decider.halt_trading}")
    print(f"candidates returned: {len(candidates)}")
    print(json.dumps(candidates, indent=2, default=str))


if __name__ == "__main__":
    main()

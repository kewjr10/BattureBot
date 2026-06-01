# Agent EDGAR Queue

## Task E-000: Daily filing scan (STANDING — run every session first)

Scan SEC EDGAR for material filings on the BattureBot watchlist and related companies.
No API key required — use https://data.sec.gov/ with User-Agent header.

### Symbols to monitor
Read current watchlist from C:\Users\kewjr\BattureBot\watchlist.json (symbols array) — but do not
limit yourself to it. Scan for any material filing from any liquid US-listed company. If a non-watchlist
symbol has a HIGH confidence signal, add a WATCHLIST_CANDIDATE flag so the coordinator can evaluate it.

### Filing types to prioritize

**8-K (Material Events)** — highest priority, scan daily
- Earnings announcements / guidance changes
- M&A activity (merger agreements, acquisitions)
- Leadership changes (CEO/CFO departures)
- Material contracts, debt issuance, credit events
- Regulatory actions, SEC investigations
- Any "Item 8.01 Other Events" with unusual language
API: https://efts.sec.gov/LATEST/search-index?q=%22{TICKER}%22&dateRange=custom&startdt={YESTERDAY}&enddt={TODAY}&forms=8-K

**Form 4 (Insider Transactions)** — scan daily
- Large insider buys (bullish signal) or cluster sells (bearish signal)
- Flag any transaction > $500K
- Flag CEO/CFO transactions specifically
API: https://efts.sec.gov/LATEST/search-index?q=%22{TICKER}%22&forms=4&dateRange=custom&startdt={YESTERDAY}&enddt={TODAY}

**13F (Institutional Holdings)** — scan weekly (flag if new filing detected)
- Large position increases/decreases by major institutions
- New positions from known activist investors
API: https://efts.sec.gov/LATEST/search-index?q=%22{TICKER}%22&forms=13F

**S-1/S-11 (IPO/Offering)** — flag if detected for any watchlist company
- Secondary offerings dilute existing holders

### How to fetch
```python
import requests
headers = {"User-Agent": "BattureBot research kewjr10@gmail.com"}
# Search recent filings
url = f"https://efts.sec.gov/LATEST/search-index?q=%22{symbol}%22&forms=8-K&dateRange=custom&startdt={yesterday}&enddt={today}"
resp = requests.get(url, headers=headers)
filings = resp.json().get("hits", {}).get("hits", [])
```

### Output format
For each material filing found, write to agent_edgar_log.md:
```
EDGAR SIGNAL: [DATE]
SYMBOL: [ticker]
FILING TYPE: [8-K / Form 4 / 13F / etc.]
FILED: [timestamp]
SUMMARY: [1-2 sentence summary of what was filed]
SIGNAL: [BULLISH / BEARISH / NEUTRAL / WATCH]
CONFIDENCE: [HIGH / MEDIUM / LOW]
ACTION: [optional — suggest trade setup if high confidence]
```

## Task E-001: Google Trends watchlist extension (one-time)
The current _TRENDS_WATCHLIST in macro_sentinel.py covers geopolitical signals only.
Extend it to also monitor anomalous search spikes for:
1. Watchlist company names and ticker symbols (sudden spike = retail attention, potential volatility)
2. Sector-specific risk terms: "bank run", "chip shortage", "recall", "data breach", "strike"
3. Market structure terms: "market crash", "short squeeze", "margin call"

Write the extended watchlist as a PENDING_REVIEW proposal to agent_edgar_log.md.
Include the new entries in the exact _TRENDS_WATCHLIST dict format used in macro_sentinel.py.
NEVER modify macro_sentinel.py directly.

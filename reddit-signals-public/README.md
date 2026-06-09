# reddit-signals

Read-only Reddit sentiment signal fetcher for personal use. Scans public post listings across financial subreddits to produce ticker mention counts, sentiment scores, and DD post detection.

## What it does

- **`symbol_scan(symbol)`** — scans the last 24h of `/new` across 5 subreddits for posts mentioning a given ticker. Returns mention count, weighted mention count (trusted authors 2×), average sentiment, top post, and any DD-flagged posts.
- **`trend_scan(watchlist)`** — scans the last 2h across all subreddits for any ticker in a watchlist. Useful for catching early-breaking sentiment.

## Subreddits monitored

- r/wallstreetbets
- r/investing
- r/stocks
- r/options
- r/SecurityAnalysis
- r/pennystocks (turnaround/small-cap keyword scan)

## Usage

```bash
pip install requests

# Scan a single ticker
python reddit_signals.py symbol AAPL

# Trend scan across a watchlist
python reddit_signals.py trend AAPL MSFT NVDA JPM
```

## Trusted authors

Add Reddit usernames to `data/reddit_trusted_authors.json` to give their posts 2× signal weight:

```json
{
  "trusted_authors": ["username1", "username2"]
}
```

## Notes

- Uses Reddit's public `.json` endpoint — no OAuth, no credentials required
- 15-minute local cache per scan to avoid hammering the API
- 429 / network errors return empty results and log a warning — never raises
- Read-only: does not post, vote, comment, or perform any write operations

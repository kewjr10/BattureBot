# BattureBot — Rainmeter Dashboard

A compact desktop widget that shows the BattureBot live trading metrics on your
Windows desktop, refreshing every 30 seconds:

- **Account equity** — latest row of `data/equity_log.csv`
- **Today's P&L** — equity day-over-day delta, falling back to today's realized
  P&L from `data/trade_log.jsonl` when the equity log has fewer than 2 rows
- **Bot status** — whether the `BattureBot-Main` Windows service is running
- **Open positions** — net share exposure per symbol derived from the
  `action="entry"` records in `data/trade_log.jsonl`

It's a thin display layer over a companion Python script — the skin never reads
the data files directly. Everything is **read-only**: no orders, no broker
calls, no edits to `config.py`.

## Files

| File | Role |
|------|------|
| `BattureBot.ini` | The Rainmeter skin (layout + 30 s refresh logic) |
| `fetch_dashboard_data.py` | Reads BattureBot data files, writes `BattureData.inc` |
| `BattureData.inc` | `[Variables]` file the skin reads (regenerated each refresh) |
| `rmskin_package/` | Folder structure for building an installable `.rmskin` |

## How it works

```
every 30 s:
  Rainmeter (RunCommand plugin) --> python fetch_dashboard_data.py
                                       reads data/equity_log.csv
                                       reads data/trade_log.jsonl
                                       queries `sc query BattureBot-Main`
                                       writes BattureData.inc  ([Variables])
                                  --> [!Refresh] re-reads BattureData.inc
                                  --> meters update on screen
```

## Prerequisites

1. **Rainmeter** installed — <https://www.rainmeter.net/>
   (The skin uses the `RunCommand` plugin, which ships with Rainmeter.)
2. **Python 3** on the machine. Find your interpreter with:
   ```powershell
   where python
   ```

## Install

1. Copy the skin folder into Rainmeter's skins directory:
   ```powershell
   Copy-Item -Recurse -Force `
     "C:\Users\kewjr\BattureBot\dashboard\rmskin_package\Skins\BattureBot" `
     "$env:APPDATA\Rainmeter\Skins\BattureBot"
   ```
   (Or copy `BattureBot.ini` + `fetch_dashboard_data.py` straight into
   `%APPDATA%\Rainmeter\Skins\BattureBot\`.)

2. **Set your Python path.** Open
   `%APPDATA%\Rainmeter\Skins\BattureBot\BattureBot.ini`, find `[Variables]`,
   and set `PythonExe` to your interpreter (use `pythonw.exe` to avoid a console
   window flashing every 30 s):
   ```ini
   PythonExe=C:\Users\kewjr\AppData\Local\Programs\Python\Python313\pythonw.exe
   ```

3. **Confirm the project root.** When the skin lives under `%APPDATA%`, the
   data files are no longer alongside the script, so the script falls back to a
   hard-coded `BATTURE_ROOT` near the top of `fetch_dashboard_data.py`. Make sure
   it points at your project:
   ```python
   BATTURE_ROOT = r"C:\Users\kewjr\BattureBot"
   ```

4. Load the skin in Rainmeter:
   - Right-click the Rainmeter tray icon → **Refresh all**, **or**
   - Open **Manage** → expand **BattureBot** → select `BattureBot.ini` → **Load**.

The first values appear within a second or two of loading.

## Build an installable `.rmskin` (optional)

You don't need this to use the skin, but to share it as a one-click installer:

1. Zip the **contents** of `rmskin_package/` so that `RMSKIN.ini` and the
   `Skins/` folder sit at the archive root.
2. Rename the resulting `.zip` to `BattureBot.rmskin`.
3. Double-click it — the Rainmeter Skin Installer takes over.

## Tuning

In `[Variables]` of `BattureBot.ini`:

- `RefreshSeconds` — how often the data is re-fetched (default `30`).
- `PythonExe` — your Python interpreter path.

## Troubleshooting

- **Values stuck on `loading...`** — `PythonExe` is wrong, or the script can't
  find the data files. Run it manually to see the output:
  ```powershell
  & "C:\path\to\python.exe" "$env:APPDATA\Rainmeter\Skins\BattureBot\fetch_dashboard_data.py"
  ```
- **Equity shows `N/A (equity_log.csv not found)`** — the bot hasn't written an
  EOD equity snapshot yet. Today's P&L still works (it falls back to realized
  trades from `trade_log.jsonl`).
- **Bot status `UNKNOWN`** — the `BattureBot-Main` service name didn't resolve;
  confirm it exists with `Get-Service BattureBot-Main`.

## Note on the open-positions figure

The number is derived from the **local trade log**, which records order intent
(many rows are `pending_fill` retries) and same-day round-trips. It's a
trade-log-derived view of net exposure per symbol, not a broker reconciliation.
The live bot reconciles authoritative fills against Alpaca `/v2/positions`
(see `widget_server.py`).

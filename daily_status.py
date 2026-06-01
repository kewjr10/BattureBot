"""
daily_status.py — Generate a daily HTML status report for BattureBot.
Output: C:\\Users\\kewjr\\BattureBot\\reports\\status_YYYY-MM-DD.html
Run:    python daily_status.py
"""

import html
import json
import os
import sys
from datetime import date, datetime
from typing import Optional

try:
    from alpaca.trading.client import TradingClient
    from alpaca.data.historical import StockHistoricalDataClient
    from alpaca.data.requests import StockLatestQuoteRequest
except ImportError:
    print("alpaca-py not installed. Run: pip install alpaca-py")
    sys.exit(1)

import config
from performance_tracker import (
    append_equity_snapshot,
    compute_sharpe,
    compute_trade_sharpe,
)

REPORT_DIR          = os.path.join(os.path.dirname(os.path.abspath(__file__)), "reports")
TRADE_LOG_PATH      = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "trade_log.jsonl")
SCAN_CANDIDATES_PATH = os.path.join(REPORT_DIR, "scan_candidates.json")
MACRO_CACHE_PATH    = os.path.join(REPORT_DIR, "macro_cache.json")

# ── Alpaca clients ────────────────────────────────────────────────────────────

def _clients():
    tc = TradingClient(
        api_key=config.ALPACA_API_KEY,
        secret_key=config.ALPACA_SECRET_KEY,
        paper=True,
    )
    dc = StockHistoricalDataClient(
        api_key=config.ALPACA_API_KEY,
        secret_key=config.ALPACA_SECRET_KEY,
    )
    return tc, dc


def _latest_prices(dc: StockHistoricalDataClient, symbols: list) -> dict:
    if not symbols:
        return {}
    try:
        req = StockLatestQuoteRequest(symbol_or_symbols=symbols)
        quotes = dc.get_stock_latest_quote(req)
        out = {}
        for sym, q in quotes.items():
            ask = float(q.ask_price or 0)
            bid = float(q.bid_price or 0)
            out[sym] = (ask + bid) / 2 if ask and bid else (ask or bid)
        return out
    except Exception:
        return {}

# ── Data readers ──────────────────────────────────────────────────────────────

def _read_today_trades() -> list:
    today = date.today().isoformat()
    trades = []
    if not os.path.exists(TRADE_LOG_PATH):
        return trades
    try:
        with open(TRADE_LOG_PATH, "r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    t = json.loads(line)
                    if t.get("exit_date") == today:
                        trades.append(t)
                except Exception:
                    pass
    except Exception:
        pass
    return trades


def _read_scan_candidates() -> list:
    if not os.path.exists(SCAN_CANDIDATES_PATH):
        return []
    try:
        with open(SCAN_CANDIDATES_PATH, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        return data[:5] if isinstance(data, list) else []
    except Exception:
        return []


def _read_macro_cache() -> Optional[dict]:
    if not os.path.exists(MACRO_CACHE_PATH):
        return None
    try:
        with open(MACRO_CACHE_PATH, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:
        return None

# ── CSS ───────────────────────────────────────────────────────────────────────

_CSS = """
* { box-sizing: border-box; }
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
       background: #f0f2f5; margin: 0; padding: 24px; color: #1a1a2e; }
.container { max-width: 1120px; margin: 0 auto; }
h1 { font-size: 26px; border-bottom: 3px solid #0d6efd; padding-bottom: 12px; margin-bottom: 4px; }
.subtitle { color: #6c757d; font-size: 14px; margin-bottom: 24px; }
h2 { font-size: 18px; color: #1a1a2e; margin: 28px 0 10px;
     border-left: 4px solid #0d6efd; padding-left: 10px; }
.card { background: #fff; border-radius: 10px; padding: 22px;
        box-shadow: 0 1px 4px rgba(0,0,0,0.08); margin-bottom: 6px; }
.grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); gap: 14px; }
.metric { background: #f8f9fa; border-radius: 8px; padding: 16px; text-align: center; }
.metric-label { font-size: 11px; color: #6c757d; text-transform: uppercase; letter-spacing: .6px; }
.metric-value { font-size: 24px; font-weight: 700; margin-top: 6px; }
table { width: 100%; border-collapse: collapse; font-size: 13.5px; }
th { background: #1a1a2e; color: #fff; padding: 10px 13px; text-align: left;
     font-size: 12px; font-weight: 600; text-transform: uppercase; letter-spacing: .4px; }
td { padding: 9px 13px; border-bottom: 1px solid #e9ecef; vertical-align: middle; }
tr:last-child td { border-bottom: none; }
tr:hover td { background: #f8f9fa; }
.pos { color: #198754; font-weight: 600; }
.neg { color: #dc3545; font-weight: 600; }
.neu { color: #6c757d; }
.badge { display: inline-block; padding: 2px 9px; border-radius: 5px;
         font-size: 11px; font-weight: 700; text-transform: uppercase; }
.bl { background: #d1e7dd; color: #0f5132; }
.bs { background: #f8d7da; color: #58151c; }
.nodata { color: #6c757d; font-style: italic; padding: 8px 0; }
.risk-score { font-size: 52px; font-weight: 800; line-height: 1; }
.halt-badge { display: inline-block; padding: 4px 12px; border-radius: 6px;
              font-weight: 700; font-size: 13px; }
.halt-yes { background: #f8d7da; color: #58151c; }
.halt-no  { background: #d1e7dd; color: #0f5132; }
.footer { text-align: center; color: #adb5bd; font-size: 12px; margin-top: 32px; }
"""

# ── HTML section builders ─────────────────────────────────────────────────────

def _h(v) -> str:
    return html.escape(str(v))


def _sign(v: float) -> str:
    return "+" if v >= 0 else ""


def _pnl_cls(v: float) -> str:
    return "pos" if v > 0 else ("neg" if v < 0 else "neu")


def _section_account(acct, daily_pnl: float, equity_sharpe: Optional[dict]) -> str:
    """Render the four headline metric tiles plus a Sharpe tile.

    The Sharpe tile shows "—" when fewer than 5 equity points have been
    logged (the first few EOD snapshots after rollout); thereafter it shows
    the annualized equity Sharpe with a sample-size sub-label so the reader
    knows how thin the estimate is.
    """
    equity = float(acct.equity)
    cash = float(acct.cash)
    bp = float(acct.buying_power)
    pnl_cls = _pnl_cls(daily_pnl)
    sign = _sign(daily_pnl)

    if equity_sharpe is None:
        sharpe_value_html = '<div class="metric-value neu">—</div>'
        sharpe_sub        = "need 5+ daily snapshots"
    else:
        s = equity_sharpe["sharpe"]
        cls = _pnl_cls(s)
        sharpe_value_html = f'<div class="metric-value {cls}">{s:+.2f}</div>'
        sharpe_sub        = f"n={equity_sharpe['n_returns']} returns"

    return f"""
<div class="card"><div class="grid">
  <div class="metric">
    <div class="metric-label">Total Equity</div>
    <div class="metric-value">${equity:,.2f}</div>
  </div>
  <div class="metric">
    <div class="metric-label">Cash</div>
    <div class="metric-value">${cash:,.2f}</div>
  </div>
  <div class="metric">
    <div class="metric-label">Buying Power</div>
    <div class="metric-value">${bp:,.2f}</div>
  </div>
  <div class="metric">
    <div class="metric-label">Daily P&amp;L</div>
    <div class="metric-value {pnl_cls}">{sign}${daily_pnl:,.2f}</div>
  </div>
  <div class="metric">
    <div class="metric-label">Sharpe (annualized)</div>
    {sharpe_value_html}
    <div style="font-size:10px;color:#adb5bd;margin-top:4px">{sharpe_sub}</div>
  </div>
</div></div>"""


def _section_sharpe_detail(
    equity_sharpe: Optional[dict],
    trade_sharpe:  Optional[dict],
) -> str:
    """Detailed Sharpe card — both the equity-series and per-trade variants.

    Helps a human reader spot the common failure mode where per-trade
    quality looks fine but the equity curve is choppy (or vice versa).
    """
    rows = []
    if equity_sharpe is not None:
        rows.append(f"""
  <tr>
    <td><strong>Equity Sharpe (annualized)</strong></td>
    <td class="{_pnl_cls(equity_sharpe['sharpe'])}">{equity_sharpe['sharpe']:+.2f}</td>
    <td>n={equity_sharpe['n_returns']} daily returns</td>
    <td>{_h(equity_sharpe['first_date'])} → {_h(equity_sharpe['last_date'])}</td>
    <td>rf={equity_sharpe['risk_free_rate']*100:.2f}%</td>
  </tr>""")
    else:
        rows.append("""
  <tr>
    <td><strong>Equity Sharpe (annualized)</strong></td>
    <td class="neu">—</td>
    <td colspan="3" class="nodata">Need at least 5 daily equity snapshots; keep running the bot at EOD.</td>
  </tr>""")

    if trade_sharpe is not None:
        rows.append(f"""
  <tr>
    <td><strong>Trade Sharpe (proxy)</strong></td>
    <td class="{_pnl_cls(trade_sharpe['trade_sharpe'])}">{trade_sharpe['trade_sharpe']:+.2f}</td>
    <td>n={trade_sharpe['n_trades']} closed trades</td>
    <td>win rate {trade_sharpe['win_rate']*100:.1f}%</td>
    <td>mean pnl% {trade_sharpe['mean_pnl_pct']*100:+.2f}%</td>
  </tr>""")
    else:
        rows.append("""
  <tr>
    <td><strong>Trade Sharpe (proxy)</strong></td>
    <td class="neu">—</td>
    <td colspan="3" class="nodata">Need at least 5 closed trades with pnl_pct in trade_log.jsonl.</td>
  </tr>""")

    return f"""
<div class="card"><table>
  <thead><tr><th>Metric</th><th>Value</th><th>Sample</th><th>Window</th><th>Notes</th></tr></thead>
  <tbody>{''.join(rows)}</tbody>
</table></div>"""


def _section_positions(positions, prices: dict) -> str:
    if not positions:
        return '<div class="card"><p class="nodata">No open positions.</p></div>'

    rows = []
    for p in positions:
        sym = p.symbol
        side = str(p.side).split(".")[-1].lower()
        qty = int(float(p.qty))
        avg = float(p.avg_entry_price)
        curr_fb = float(p.current_price) if p.current_price else avg
        curr = prices.get(sym, curr_fb)
        upl = float(p.unrealized_pl)
        uplpc = float(p.unrealized_plpc) * 100  # fraction → percent
        pc = _pnl_cls(upl)
        s = _sign(upl)
        badge = "bl" if "long" in side else "bs"
        rows.append(f"""
  <tr>
    <td><strong>{_h(sym)}</strong></td>
    <td><span class="badge {badge}">{side}</span></td>
    <td>{qty:,}</td>
    <td>${avg:.2f}</td>
    <td>${curr:.2f}</td>
    <td class="{pc}">{_sign(uplpc)}{uplpc:.2f}%</td>
    <td class="{pc}">{s}${upl:,.2f}</td>
    <td style="color:#adb5bd">—</td>
    <td style="color:#adb5bd">—</td>
  </tr>""")

    return f"""
<div class="card"><table>
  <thead><tr>
    <th>Symbol</th><th>Side</th><th>Qty</th>
    <th>Avg Entry</th><th>Current</th>
    <th>P&amp;L %</th><th>P&amp;L $</th>
    <th>Stop</th><th>Target</th>
  </tr></thead>
  <tbody>{''.join(rows)}</tbody>
</table></div>"""


def _section_closed_trades(trades: list) -> str:
    if not trades:
        return '<div class="card"><p class="nodata">No closed trades today.</p></div>'

    rows = []
    for t in trades:
        sym = t.get("symbol", "")
        entry = float(t.get("entry_price", 0))
        exit_p = float(t.get("exit_price", 0))
        pnl = float(t.get("pnl", 0))
        pnl_pct = float(t.get("pnl_pct", 0)) * 100
        reason = t.get("exit_reason", "")
        hold = t.get("hold_days", "?")
        pc = _pnl_cls(pnl)
        s = _sign(pnl)
        rows.append(f"""
  <tr>
    <td><strong>{_h(sym)}</strong></td>
    <td>${entry:.2f}</td>
    <td>${exit_p:.2f}</td>
    <td class="{pc}">{s}${pnl:,.2f}</td>
    <td class="{pc}">{_sign(pnl_pct)}{pnl_pct:.2f}%</td>
    <td>{_h(reason)}</td>
    <td>{hold}d</td>
  </tr>""")

    return f"""
<div class="card"><table>
  <thead><tr>
    <th>Symbol</th><th>Entry</th><th>Exit</th>
    <th>P&amp;L $</th><th>P&amp;L %</th>
    <th>Exit Reason</th><th>Hold</th>
  </tr></thead>
  <tbody>{''.join(rows)}</tbody>
</table></div>"""


def _section_candidates(candidates: list) -> str:
    if not candidates:
        return (
            '<div class="card"><p class="nodata">'
            'No morning scan data. The bot writes <code>reports/scan_candidates.json</code> '
            'during each scan cycle.'
            '</p></div>'
        )

    rows = []
    for c in candidates[:5]:
        sym = c.get("symbol", "")
        direction = c.get("action", c.get("direction", ""))
        score = c.get("confluence_score", c.get("score", ""))
        regime = c.get("regime", "")
        rr = c.get("risk_reward", "")
        sigs = c.get("signals_triggered", [])
        top_sig = _h(", ".join(sigs[:2])) if sigs else "—"
        badge = "bl" if direction == "BUY" else "bs"
        rows.append(f"""
  <tr>
    <td><strong>{_h(sym)}</strong></td>
    <td><span class="badge {badge}">{_h(direction)}</span></td>
    <td>{score}</td>
    <td>{_h(regime)}</td>
    <td>{rr}</td>
    <td style="font-size:12px;color:#495057">{top_sig}</td>
  </tr>""")

    return f"""
<div class="card"><table>
  <thead><tr>
    <th>Symbol</th><th>Direction</th><th>Score</th>
    <th>Regime</th><th>R/R</th><th>Top Signals</th>
  </tr></thead>
  <tbody>{''.join(rows)}</tbody>
</table></div>"""


def _section_macro(macro: Optional[dict]) -> str:
    if not macro:
        return (
            '<div class="card"><p class="nodata">'
            'No macro data. The bot writes <code>reports/macro_cache.json</code> '
            'during scan cycles.'
            '</p></div>'
        )

    score = int(macro.get("risk_score", 0))
    halt = macro.get("halt_trading", False)
    events = macro.get("geopolitical_events", [])
    ts = macro.get("timestamp", "")

    if score < 40:
        score_color = "#198754"
    elif score < 65:
        score_color = "#fd7e14"
    else:
        score_color = "#dc3545"

    halt_cls = "halt-yes" if halt else "halt-no"
    halt_txt = "HALT — No New Entries" if halt else "ACTIVE"

    event_rows = ""
    for ev in events[:5]:
        src = ev.get("source", "")
        desc = ev.get("description", "")
        ev_score = ev.get("score", "")
        opp = ev.get("opportunity", "")
        event_rows += f"""
  <tr>
    <td>{_h(src)}</td>
    <td>{_h(desc)}</td>
    <td>{ev_score}</td>
    <td>{_h(opp)}</td>
  </tr>"""

    events_block = ""
    if event_rows:
        events_block = f"""
<table style="margin-top:16px">
  <thead><tr><th>Source</th><th>Description</th><th>Risk Score</th><th>Opportunity</th></tr></thead>
  <tbody>{event_rows}</tbody>
</table>"""

    ts_html = f'<div style="color:#6c757d;font-size:12px;margin-top:4px">Updated: {_h(ts)}</div>' if ts else ""

    return f"""
<div class="card">
  <div style="display:flex;align-items:center;gap:28px;margin-bottom:10px">
    <div>
      <div class="risk-score" style="color:{score_color}">{score}</div>
      <div style="color:#6c757d;font-size:12px;margin-top:2px">/ 100 Aggregate Risk</div>
    </div>
    <div>
      <span class="halt-badge {halt_cls}">{halt_txt}</span>
      {ts_html}
    </div>
  </div>
  {events_block}
</div>"""

# ── Report generator ──────────────────────────────────────────────────────────

def generate() -> tuple:
    """Build the full HTML status report.

    Returns
    -------
    tuple
        ``(html_doc, account_snapshot)`` where ``account_snapshot`` is a
        dict ``{"date", "equity", "cash", "portfolio_value"}`` so the
        caller can persist the EOD snapshot to ``equity_log.csv`` after
        the HTML file has been written to disk (see :func:`main`).

    Sharpe metrics shown in the HTML are computed from the equity series
    as it exists **before** today's snapshot is appended — the snapshot is
    written post-report. Today's equity therefore enters the Sharpe window
    starting with tomorrow's report.
    """
    tc, dc = _clients()

    acct = tc.get_account()
    equity = float(acct.equity)
    last_equity = float(acct.last_equity)
    daily_pnl = equity - last_equity
    cash = float(acct.cash)
    portfolio_value = float(getattr(acct, "portfolio_value", equity - cash))

    equity_sharpe = compute_sharpe()
    trade_sharpe  = compute_trade_sharpe()

    positions = tc.get_all_positions()
    symbols = [p.symbol for p in positions]
    prices = _latest_prices(dc, symbols)

    today_trades = _read_today_trades()
    candidates = _read_scan_candidates()
    macro = _read_macro_cache()

    today_str = date.today().strftime("%A, %B %d, %Y")
    gen_time = datetime.now().strftime("%H:%M:%S")

    html_doc = f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>BattureBot Status — {date.today().isoformat()}</title>
  <style>{_CSS}</style>
</head>
<body><div class="container">
  <h1>BattureBot Daily Status</h1>
  <p class="subtitle">{today_str} &nbsp;&bull;&nbsp; Generated {gen_time} ET &nbsp;&bull;&nbsp; Paper Trading</p>

  <h2>Account Summary</h2>
  {_section_account(acct, daily_pnl, equity_sharpe)}

  <h2>Risk-Adjusted Performance</h2>
  {_section_sharpe_detail(equity_sharpe, trade_sharpe)}

  <h2>Open Positions ({len(positions)})</h2>
  {_section_positions(positions, prices)}

  <h2>Today's Closed Trades ({len(today_trades)})</h2>
  {_section_closed_trades(today_trades)}

  <h2>Top Morning Scan Candidates</h2>
  {_section_candidates(candidates)}

  <h2>Macro Sentiment</h2>
  {_section_macro(macro)}

  <div class="footer">
    BattureBot v2.1 &nbsp;&bull;&nbsp; Paper Trading Only &nbsp;&bull;&nbsp;
    {datetime.now().strftime("%Y-%m-%dT%H:%M:%S")}
  </div>
</div></body>
</html>"""

    snapshot = {
        "date":            date.today().isoformat(),
        "equity":          equity,
        "cash":            cash,
        "portfolio_value": portfolio_value,
    }
    return html_doc, snapshot


def main() -> None:
    """Generate the EOD report, write it to disk, then append the equity snapshot.

    The snapshot append happens **after** the HTML write so the report on
    disk reflects the Sharpe metrics as computed from the equity series
    that existed when generation started. ``append_equity_snapshot`` is
    idempotent, so repeated runs in a single day do not duplicate rows.
    """
    os.makedirs(REPORT_DIR, exist_ok=True)
    out_path = os.path.join(REPORT_DIR, f"status_{date.today().isoformat()}.html")
    print(f"Generating daily status report...")
    doc, snapshot = generate()
    with open(out_path, "w", encoding="utf-8") as fh:
        fh.write(doc)
    print(f"Report saved: {out_path}")

    # EOD equity persistence — idempotent, safe to rerun.
    append_equity_snapshot(
        snapshot_date=snapshot["date"],
        equity=snapshot["equity"],
        cash=snapshot["cash"],
        portfolio_value=snapshot["portfolio_value"],
    )


if __name__ == "__main__":
    main()

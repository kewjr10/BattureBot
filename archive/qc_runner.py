"""
qc_runner.py — BattureBot QuantConnect backtest automation
Uploads quantconnect_swing.py, runs a backtest, polls until done, prints summary.

Credentials: keyring service="BattureBot", keys QC_USER_ID and QC_API_TOKEN
"""

import hashlib
import base64
import time
import json
import sys
import os
import requests

# ── Config ────────────────────────────────────────────────────────────────────

ALGO_FILE     = os.path.join(os.path.dirname(__file__), "quantconnect_swing.py")
PROJECT_NAME  = "BattureSwing"
BACKTEST_NAME = f"Run_{time.strftime('%Y%m%d_%H%M%S')}"
BASE_URL      = "https://www.quantconnect.com/api/v2"
POLL_INTERVAL = 30   # seconds between status checks

# ── Auth ──────────────────────────────────────────────────────────────────────

def _headers(user_id: str, api_token: str) -> dict:
    ts   = str(int(time.time()))
    h    = hashlib.sha256(f"{api_token}:{ts}".encode()).hexdigest()
    cred = base64.b64encode(f"{user_id}:{h}".encode()).decode()
    return {
        "Authorization": f"Basic {cred}",
        "Timestamp": ts,
    }

def get_credentials():
    """Read QC credentials directly from config_keyring.py without importing it."""
    import re
    cfg = os.path.join(os.path.dirname(__file__), "config_keyring.py")
    if not os.path.exists(cfg):
        sys.exit("ERROR: config_keyring.py not found.")
    text = open(cfg).read()
    def extract(key):
        m = re.search(rf'^{key}\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
        if not m:
            sys.exit(f"ERROR: {key} not found in config_keyring.py")
        return m.group(1)
    return extract("QC_USER_ID"), extract("QC_API_TOKEN")

# ── API helpers ───────────────────────────────────────────────────────────────

def api(method: str, endpoint: str, uid: str, tok: str, **kwargs):
    url  = f"{BASE_URL}/{endpoint}"
    hdrs = _headers(uid, tok)
    resp = getattr(requests, method)(url, headers=hdrs, **kwargs)
    resp.raise_for_status()
    data = resp.json()
    if not data.get("success", True):
        sys.exit(f"API error at {endpoint}: {data.get('errors', data)}")
    return data

# ── Project / file management ─────────────────────────────────────────────────

def get_or_create_project(uid, tok):
    projects = api("get", "projects/read", uid, tok).get("projects", [])
    for p in projects:
        if p["name"] == PROJECT_NAME:
            print(f"  Using existing project: {PROJECT_NAME} (id={p['projectId']})")
            return p["projectId"]
    data = api("post", "projects/create", uid, tok,
               json={"name": PROJECT_NAME, "language": "Py"})
    pid = data["projects"][0]["projectId"]
    print(f"  Created project: {PROJECT_NAME} (id={pid})")
    return pid

def upload_algorithm(pid, uid, tok):
    with open(ALGO_FILE, "r") as f:
        code = f.read()
    # Try update first; create if it fails
    try:
        api("post", "files/update", uid, tok,
            json={"projectId": pid, "name": "main.py", "content": code})
        print("  Algorithm file updated.")
    except Exception:
        api("post", "files/create", uid, tok,
            json={"projectId": pid, "name": "main.py", "content": code})
        print("  Algorithm file created.")

# ── Compile ───────────────────────────────────────────────────────────────────

def compile_project(pid, uid, tok):
    data = api("post", "compile/create", uid, tok, json={"projectId": pid})
    cid  = data["compileId"]
    print(f"  Compiling (id={cid})", end="", flush=True)
    while True:
        result = api("post", "compile/read", uid, tok,
                     json={"projectId": pid, "compileId": cid})
        state = result.get("state", "")
        print(".", end="", flush=True)
        if state == "BuildSuccess":
            print()
            print("  Compile succeeded.")
            return cid
        if state == "BuildError":
            print()
            sys.exit(f"Compile error: {result.get('logs', result)}")
        time.sleep(5)

# ── Backtest ──────────────────────────────────────────────────────────────────

def run_backtest(pid, cid, uid, tok):
    data = api("post", "backtests/create", uid, tok,
               json={"projectId": pid, "compileId": cid, "backtestName": BACKTEST_NAME})
    # Walk the response to find backtestId regardless of nesting
    bt  = data.get("backtest") or (data.get("backtests") or [{}])[0] or data
    bid = bt.get("backtestId") or bt.get("id") or bt.get("BacktestId")
    if not bid:
        sys.exit(f"Could not find backtestId in response: {json.dumps(data, indent=2)}")
    print(f"  Backtest started: {BACKTEST_NAME} (id={bid})")
    return bid

def poll_backtest(pid, bid, uid, tok):
    print("  Polling", end="", flush=True)
    while True:
        data = api("post", "backtests/read", uid, tok,
                   json={"projectId": pid, "backtestId": bid})
        bt = data["backtests"][0] if isinstance(data.get("backtests"), list) else data
        progress = bt.get("progress", 0)
        status   = bt.get("status", "")
        print(f".", end="", flush=True)
        if progress >= 1.0 or status.lower() in ("completed", "error"):
            print()
            if status.lower() == "error":
                sys.exit(f"\nBacktest error: {bt.get('runtimeError', 'unknown')}")
            return bt
        time.sleep(POLL_INTERVAL)

# ── Results ───────────────────────────────────────────────────────────────────

def print_summary(bt):
    stats = bt.get("statistics", {}) or {}

    def g(key):
        return stats.get(key, "n/a")

    print("\n" + "=" * 56)
    print(f"  {BACKTEST_NAME}")
    print("=" * 56)
    print(f"  CAGR              {g('Compounding Annual Return')}")
    print(f"  Total Return      {g('Total Net Profit')}")
    print(f"  Sharpe            {g('Sharpe Ratio')}")
    print(f"  Max Drawdown      {g('Drawdown')}")
    print(f"  Win Rate          {g('Win Rate')}")
    print(f"  Avg Win           {g('Average Win')}")
    print(f"  Avg Loss          {g('Average Loss')}")
    print(f"  P/L Ratio         {g('Profit-Loss Ratio')}")
    print(f"  Total Trades      {g('Total Trades')}")
    print("=" * 56)

    # Save full result JSON
    out_path = os.path.join(os.path.dirname(__file__), f"bt_result_{BACKTEST_NAME}.json")
    with open(out_path, "w") as f:
        json.dump(bt, f, indent=2)
    print(f"\n  Full results saved → {out_path}")

# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    print("\n── BattureBot QC Runner ────────────────────────────────")
    uid, tok = get_credentials()
    print("  Credentials loaded.")

    pid = get_or_create_project(uid, tok)
    upload_algorithm(pid, uid, tok)
    cid = compile_project(pid, uid, tok)
    bid = run_backtest(pid, cid, uid, tok)
    bt  = poll_backtest(pid, bid, uid, tok)
    print_summary(bt)

if __name__ == "__main__":
    main()

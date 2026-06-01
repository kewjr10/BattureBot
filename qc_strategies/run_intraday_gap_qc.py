"""
run_intraday_gap_qc.py — Drive the intraday gap backtest on QuantConnect via REST.

Reuses the repo's QC auth scheme (config_keyring.py). Uploads the LEAN wrapper
(intraday_gap_main.py -> main.py) plus the shipped intraday_gap.py helper into a
single project, then runs backtests.

Modes:
  validate  — one baseline backtest (gap=0.5%, exit=10:30, R:R=1.5). Use first to
              confirm the algorithm compiles and runs on QC.
  sweep     — the full 27-combo grid (gap {0.3,0.5,0.75}% x exit {10:00,10:30,
              11:00} x R:R {1.0,1.5,2.0}). Results saved incrementally so a
              crash never loses completed runs.

Usage:
  python qc_strategies/run_intraday_gap_qc.py --mode validate
  python qc_strategies/run_intraday_gap_qc.py --mode sweep
"""
import argparse
import base64
import hashlib
import json
import os
import re
import sys
import time

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STRAT_DIR = os.path.join(ROOT, "qc_strategies")
RESULTS_DIR = os.path.join(STRAT_DIR, "results")
os.makedirs(RESULTS_DIR, exist_ok=True)
RESULTS_JSON = os.path.join(RESULTS_DIR, "intraday_gap_results.json")

BASE_URL = "https://www.quantconnect.com/api/v2"
PROJECT_NAME = "Batture-IntradayGap"
MAIN_TEMPLATE = os.path.join(STRAT_DIR, "intraday_gap_main.py")
HELPER_SRC = os.path.join(ROOT, "intraday_gap.py")
POLL_INTERVAL = 20
START_TIMEOUT_SEC = 240
STUCK_TIMEOUT_SEC = 1200

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass


# ---- auth + transport (mirrors qc_strategies/run_qc_batch.py) --------------
def get_credentials():
    cfg = os.path.join(ROOT, "config_keyring.py")
    text = open(cfg, encoding="utf-8", errors="ignore").read()

    def ex(key):
        m = re.search(rf'^{key}\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
        if not m:
            sys.exit(f"ERROR: {key} not found in config_keyring.py")
        return m.group(1)

    return ex("QC_USER_ID"), ex("QC_API_TOKEN")


def _headers(uid, tok):
    ts = str(int(time.time()))
    h = hashlib.sha256(f"{tok}:{ts}".encode()).hexdigest()
    cred = base64.b64encode(f"{uid}:{h}".encode()).decode()
    return {"Authorization": f"Basic {cred}", "Timestamp": ts}


def api(method, endpoint, uid, tok, **kwargs):
    url = f"{BASE_URL}/{endpoint}"
    resp = getattr(requests, method)(url, headers=_headers(uid, tok), timeout=60, **kwargs)
    resp.raise_for_status()
    data = resp.json()
    if not data.get("success", True):
        raise RuntimeError(f"API error at {endpoint}: {data.get('errors', data)}")
    return data


def get_or_create_project(name, uid, tok):
    for p in api("get", "projects/read", uid, tok).get("projects", []):
        if p["name"] == name:
            return p["projectId"]
    return api("post", "projects/create", uid, tok,
               json={"name": name, "language": "Py"})["projects"][0]["projectId"]


def upload_file(pid, name, code, uid, tok):
    try:
        api("post", "files/update", uid, tok,
            json={"projectId": pid, "name": name, "content": code})
    except Exception:
        api("post", "files/create", uid, tok,
            json={"projectId": pid, "name": name, "content": code})


def compile_(pid, uid, tok):
    cid = api("post", "compile/create", uid, tok, json={"projectId": pid}).get("compileId")
    if not cid:
        raise RuntimeError("no compileId")
    while True:
        r = api("post", "compile/read", uid, tok, json={"projectId": pid, "compileId": cid})
        st = r.get("state")
        if st == "BuildSuccess":
            return cid
        if st == "BuildError":
            raise RuntimeError(f"compile failed: {str(r.get('logs', ''))[:1500]}")
        time.sleep(5)


def start_bt(pid, cid, name, uid, tok):
    data = api("post", "backtests/create", uid, tok,
               json={"projectId": pid, "compileId": cid, "backtestName": name})
    bt = data.get("backtest") or (data.get("backtests") or [{}])[0] or data
    bid = bt.get("backtestId") or bt.get("id")
    if not bid:
        raise RuntimeError(f"no backtestId: {data}")
    return bid


def poll(pid, bid, uid, tok):
    start = time.time()
    last_p, last_pt = -1.0, start
    while True:
        data = api("post", "backtests/read", uid, tok,
                   json={"projectId": pid, "backtestId": bid})
        bt = data.get("backtest") or (data.get("backtests") or [{}])[0] or data
        progress = bt.get("progress", 0) or 0
        status = (bt.get("status", "") or "")
        sl = status.lower().rstrip(".")
        print(f"      {progress*100:5.1f}%  {status}")
        if progress >= 1.0 or sl in ("completed", "error", "runtime error"):
            if sl in ("error", "runtime error") or bt.get("error"):
                raise RuntimeError(f"backtest error: status={status!r} "
                                   f"error={bt.get('error')!r} "
                                   f"rt={str(bt.get('runtimeError'))[:400]!r}")
            return bt
        now = time.time()
        if progress > last_p:
            last_p, last_pt = progress, now
        if (now - start) > START_TIMEOUT_SEC and progress == 0 and not status.strip():
            raise TimeoutError(f"never started after {int(now - start)}s")
        if (now - last_pt) > STUCK_TIMEOUT_SEC:
            raise TimeoutError(f"stuck at {progress*100:.1f}% for {int(now - last_pt)}s")
        time.sleep(POLL_INTERVAL)


def parse_stats(bt):
    s = bt.get("statistics", {}) or {}

    def pct(k):
        try:
            return float(str(s.get(k, "")).replace("%", "").replace(",", "").strip())
        except Exception:
            return None

    def flt(k):
        try:
            return float(str(s.get(k, "")).replace("$", "").replace(",", "").strip())
        except Exception:
            return None

    return {
        "sharpe": flt("Sharpe Ratio"),
        "psr": pct("Probabilistic Sharpe Ratio"),
        "cagr": pct("Compounding Annual Return"),
        "net_profit": pct("Net Profit"),
        "max_dd": pct("Drawdown"),
        "win_rate": pct("Win Rate"),
        "loss_rate": pct("Loss Rate"),
        "total_trades": flt("Total Trades") or flt("Total Orders"),
        "pl_ratio": flt("Profit-Loss Ratio"),
        "expectancy": flt("Expectancy"),
    }


# ---- code templating -------------------------------------------------------
def render_main(template, gap, exit_hh, exit_mm, rr):
    code = re.sub(r"^GAP_THRESHOLD = .*$", f"GAP_THRESHOLD = {gap}", template, flags=re.M)
    code = re.sub(r"^EXIT_HH, EXIT_MM = .*$",
                  f"EXIT_HH, EXIT_MM = {exit_hh}, {exit_mm}", code, flags=re.M)
    code = re.sub(r"^MIN_RR = .*$", f"MIN_RR = {rr}", code, flags=re.M)
    return code


def combos(mode):
    if mode == "validate":
        return [(0.005, 10, 30, 1.5)]
    out = []
    for gap in (0.003, 0.005, 0.0075):
        for (hh, mm) in ((10, 0), (10, 30), (11, 0)):
            for rr in (1.0, 1.5, 2.0):
                out.append((gap, hh, mm, rr))
    return out


def load_results():
    if os.path.exists(RESULTS_JSON):
        try:
            return json.load(open(RESULTS_JSON, encoding="utf-8"))
        except Exception:
            return {}
    return {}


def save_results(d):
    json.dump(d, open(RESULTS_JSON, "w", encoding="utf-8"), indent=2, default=str)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["validate", "sweep"], default="validate")
    args = ap.parse_args()

    uid, tok = get_credentials()
    template = open(MAIN_TEMPLATE, encoding="utf-8").read()
    helper = open(HELPER_SRC, encoding="utf-8").read()

    pid = get_or_create_project(PROJECT_NAME, uid, tok)
    print(f"project {PROJECT_NAME} -> {pid}")
    upload_file(pid, "intraday_gap.py", helper, uid, tok)   # helper module
    print("uploaded helper intraday_gap.py")

    results = load_results()
    for (gap, hh, mm, rr) in combos(args.mode):
        key = f"gap{gap}_exit{hh:02d}{mm:02d}_rr{rr}"
        if results.get(key, {}).get("status") == "ok":
            print(f"[skip] {key} — already complete")
            continue
        print(f"\n[run] {key}")
        entry = {"params": {"gap": gap, "exit": f"{hh:02d}:{mm:02d}", "rr": rr},
                 "projectId": pid}
        try:
            upload_file(pid, "main.py", render_main(template, gap, hh, mm, rr), uid, tok)
            cid = compile_(pid, uid, tok)
            bid = start_bt(pid, cid, key, uid, tok)
            entry["backtestId"] = bid
            bt = poll(pid, bid, uid, tok)
            entry["metrics"] = parse_stats(bt)
            entry["status"] = "ok"
            m = entry["metrics"]
            print(f"      DONE: Sharpe={m['sharpe']} PSR={m['psr']}% "
                  f"NetProfit={m['net_profit']}% Win={m['win_rate']}% "
                  f"Trades={m['total_trades']} P/L={m['pl_ratio']}")
        except Exception as e:
            entry["status"] = "failed"
            entry["error"] = str(e)[:1500]
            print(f"      FAILED: {e}")
        results[key] = entry
        save_results(results)

    print(f"\n== done ({args.mode}). results -> {RESULTS_JSON} ==")


if __name__ == "__main__":
    main()

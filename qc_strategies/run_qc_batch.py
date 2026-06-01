"""
run_qc_batch.py - Run the 10 weekend strategy ideas through QuantConnect.

For each qc_strategies/sNN_*.py file:
  get/create a dedicated project -> upload as main.py -> compile -> backtest -> poll -> parse stats.
Results are written incrementally to qc_strategies/results/batch1_results.json so a
crash/timeout on one strategy never loses the others.

Usage:  python qc_strategies/run_qc_batch.py
"""
import hashlib, base64, time, json, re, os, sys, logging

import requests

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STRAT_DIR = os.path.join(ROOT, "qc_strategies")
RESULTS_DIR = os.path.join(STRAT_DIR, "results")
os.makedirs(RESULTS_DIR, exist_ok=True)
RESULTS_JSON = os.path.join(RESULTS_DIR, "batch1_results.json")
LOG_FILE = os.path.join(RESULTS_DIR, "batch1.log")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(message)s",
    handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8"), logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger(__name__)

BASE_URL = "https://www.quantconnect.com/api/v2"
POLL_INTERVAL = 30
START_TIMEOUT_SEC = 180
STUCK_TIMEOUT_SEC = 900

# strategy file -> (project name, human label)
STRATEGIES = [
    ("s01_momentum.py",       "Batture-W1-01-Momentum",      "1. Momentum long (ADX>25,RSI>50,>EMA200,vol>1.5x, 2xATR stop)"),
    ("s02_meanrev.py",        "Batture-W1-02-MeanRev",       "2. BB-lower mean reversion (RSI<35,ADX<20, exit mid-band)"),
    ("s03_regime.py",         "Batture-W1-03-Regime",        "3. Regime switch (ADX>25 mom / ADX<20 MR / else cash)"),
    ("s04_preearnings.py",    "Batture-W1-04-PreEarnings",   "4. Pre-earnings momentum [CALENDAR PROXY]"),
    ("s05_sectorrotation.py", "Batture-W1-05-SectorRot",     "5. Top-2 sector ETFs by 20d momentum, weekly rebal"),
    ("s06_vixgate.py",        "Batture-W1-06-VixGate",       "6. VIX<20 long SPY / VIX>25 cash"),
    ("s07_breakout.py",       "Batture-W1-07-Breakout",      "7. 20d-high breakout + vol 2x, 2xATR stop"),
    ("s08_rsipullback.py",    "Batture-W1-08-RsiPullback",   "8. RSI<35 & >EMA200 long, exit RSI>50"),
    ("s09_zscore.py",         "Batture-W1-09-ZScore",        "9. -2 std below 10d mean, exit at mean, max 5d"),
    ("s10_taa.py",            "Batture-W1-10-TAA",           "10. SPY>12m SMA -> stocks, else -> TLT bonds"),
]


def _headers(uid, tok):
    ts = str(int(time.time()))
    h = hashlib.sha256(f"{tok}:{ts}".encode()).hexdigest()
    cred = base64.b64encode(f"{uid}:{h}".encode()).decode()
    return {"Authorization": f"Basic {cred}", "Timestamp": ts}


def get_credentials():
    cfg = os.path.join(ROOT, "config_keyring.py")
    text = open(cfg, encoding="utf-8", errors="ignore").read()
    def ex(key):
        m = re.search(rf'^{key}\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
        if not m:
            sys.exit(f"ERROR: {key} not found in config_keyring.py")
        return m.group(1)
    return ex("QC_USER_ID"), ex("QC_API_TOKEN")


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
    data = api("post", "projects/create", uid, tok, json={"name": name, "language": "Py"})
    return data["projects"][0]["projectId"]


def upload(pid, code, uid, tok):
    try:
        api("post", "files/update", uid, tok,
            json={"projectId": pid, "name": "main.py", "content": code})
    except Exception:
        api("post", "files/create", uid, tok,
            json={"projectId": pid, "name": "main.py", "content": code})


def compile_(pid, uid, tok):
    data = api("post", "compile/create", uid, tok, json={"projectId": pid})
    cid = data.get("compileId")
    if not cid:
        raise RuntimeError(f"No compileId: {data}")
    while True:
        r = api("post", "compile/read", uid, tok, json={"projectId": pid, "compileId": cid})
        state = r.get("state")
        if state == "BuildSuccess":
            return cid
        if state == "BuildError":
            raise RuntimeError(f"Compile failed: {str(r.get('logs',''))[:1500]}")
        time.sleep(5)


def start_bt(pid, cid, name, uid, tok):
    data = api("post", "backtests/create", uid, tok,
               json={"projectId": pid, "compileId": cid, "backtestName": name})
    bt = data.get("backtest") or (data.get("backtests") or [{}])[0] or data
    bid = bt.get("backtestId") or bt.get("id")
    if not bid:
        raise RuntimeError(f"No backtestId: {data}")
    return bid


def poll(pid, bid, uid, tok):
    start = time.time()
    last_p, last_pt = -1.0, start
    while True:
        data = api("post", "backtests/read", uid, tok, json={"projectId": pid, "backtestId": bid})
        bt = data.get("backtest") or (data.get("backtests") or [{}])[0] or data
        progress = bt.get("progress", 0) or 0
        status = (bt.get("status", "") or "")
        sl = status.lower().rstrip(".")
        log.info(f"      {progress*100:5.1f}%  {status}")
        if progress >= 1.0 or sl in ("completed", "completed.", "error", "runtime error"):
            if sl in ("error", "runtime error") or bt.get("error"):
                raise RuntimeError(f"Backtest error: status={status!r} error={bt.get('error')!r} "
                                   f"runtimeError={str(bt.get('runtimeError'))[:500]!r}")
            return bt
        now = time.time()
        if progress > last_p:
            last_p, last_pt = progress, now
        if (now - start) > START_TIMEOUT_SEC and progress == 0 and not status.strip():
            raise TimeoutError(f"never started after {int(now-start)}s")
        if (now - last_pt) > STUCK_TIMEOUT_SEC:
            raise TimeoutError(f"stuck at {progress*100:.1f}% for {int(now-last_pt)}s")
        time.sleep(POLL_INTERVAL)


def parse_stats(bt):
    s = bt.get("statistics", {}) or {}
    rs = (bt.get("runtimeStatistics") or {})
    def pct(k):
        try: return float(str(s.get(k, "")).replace("%", "").replace(",", "").strip())
        except: return None
    def flt(k):
        try: return float(str(s.get(k, "")).replace("$", "").replace(",", "").strip())
        except: return None
    return {
        "cagr": pct("Compounding Annual Return"),
        "sharpe": flt("Sharpe Ratio"),
        "sortino": flt("Sortino Ratio"),
        "max_dd": pct("Drawdown"),
        "win_rate": pct("Win Rate"),
        "total_trades": flt("Total Trades") or flt("Total Orders"),
        "net_profit": pct("Net Profit"),
        "psr": pct("Probabilistic Sharpe Ratio"),
        "pl_ratio": flt("Profit-Loss Ratio"),
    }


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
    uid, tok = get_credentials()
    log.info("== QC Weekend Batch 1: 10 strategies ==")
    results = load_results()
    for fname, pname, label in STRATEGIES:
        if results.get(fname, {}).get("status") == "ok":
            log.info(f"\n[skip] {label} — already complete")
            continue
        log.info(f"\n[run] {label}")
        entry = {"file": fname, "project": pname, "label": label}
        try:
            code = open(os.path.join(STRAT_DIR, fname), encoding="utf-8").read()
            pid = get_or_create_project(pname, uid, tok)
            entry["projectId"] = pid
            log.info(f"      project {pid}; uploading + compiling...")
            upload(pid, code, uid, tok)
            cid = compile_(pid, uid, tok)
            run_name = f"{pname}_{time.strftime('%Y%m%d_%H%M%S')}"
            log.info(f"      compiled; starting backtest {run_name}")
            bid = start_bt(pid, cid, run_name, uid, tok)
            entry["backtestId"] = bid
            bt = poll(pid, bid, uid, tok)
            entry["metrics"] = parse_stats(bt)
            entry["status"] = "ok"
            m = entry["metrics"]
            log.info(f"      DONE: CAGR={m['cagr']}%  Sharpe={m['sharpe']}  "
                     f"MaxDD={m['max_dd']}%  WinRate={m['win_rate']}%  Trades={m['total_trades']}")
        except Exception as e:
            entry["status"] = "failed"
            entry["error"] = str(e)[:1500]
            log.error(f"      FAILED: {e}")
        results[fname] = entry
        save_results(results)
    log.info(f"\n== Batch complete. Results -> {RESULTS_JSON} ==")


if __name__ == "__main__":
    main()

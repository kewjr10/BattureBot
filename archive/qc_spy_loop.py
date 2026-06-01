"""
qc_spy_loop.py — Autonomous intraday SPY backtest loop
Mirrors qc_loop.py but targets qc_spy_intraday.py.
Results saved to: BattureBot/bt_spy_results/

Usage:
    python qc_spy_loop.py
"""

import hashlib, base64, time, json, re, os, sys, shutil, logging
import requests

ROOT       = os.path.dirname(os.path.abspath(__file__))
ALGO_FILE  = os.path.join(ROOT, "qc_spy_intraday.py")
RESULTS    = os.path.join(ROOT, "bt_spy_results")
LOG_FILE   = os.path.join(RESULTS, "loop.log")
STATE_FILE = os.path.join(RESULTS, "loop_state.json")
os.makedirs(RESULTS, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(message)s",
    handlers=[logging.FileHandler(LOG_FILE), logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger(__name__)

TARGET_SHARPE  = 1.75
TARGET_OVERFIT = 30
BASE_URL       = "https://www.quantconnect.com/api/v2"
PROJECT_NAME   = "BattureSPY"
POLL_INTERVAL  = 45
MAX_RUNS       = 999

# ── Parameter search space ────────────────────────────────────────────────────
# Varying: ORB window, ATR stop/target multipliers, RSI bands, volume threshold

PARAM_CANDIDATES = [
    # Baseline
    dict(ORB=30, STOP_MULT=2.0, TP_MULT=3.0, RISK=0.01, VOL=1.5, RSI_LO=45, RSI_HI=70),
    # Shorter ORB — catch moves earlier
    dict(ORB=15, STOP_MULT=2.0, TP_MULT=3.0, RISK=0.01, VOL=1.5, RSI_LO=45, RSI_HI=70),
    # Longer ORB — let range establish more firmly
    dict(ORB=60, STOP_MULT=2.0, TP_MULT=3.0, RISK=0.01, VOL=1.5, RSI_LO=45, RSI_HI=70),
    # Tighter stop / same target — better R:R
    dict(ORB=30, STOP_MULT=1.5, TP_MULT=3.0, RISK=0.01, VOL=1.5, RSI_LO=45, RSI_HI=70),
    # Wider target — let winners run
    dict(ORB=30, STOP_MULT=2.0, TP_MULT=4.0, RISK=0.01, VOL=1.5, RSI_LO=45, RSI_HI=70),
    # Higher volume filter — only trade on conviction
    dict(ORB=30, STOP_MULT=2.0, TP_MULT=3.0, RISK=0.01, VOL=2.0, RSI_LO=45, RSI_HI=70),
    # Tighter RSI band — higher quality entries
    dict(ORB=30, STOP_MULT=2.0, TP_MULT=3.0, RISK=0.01, VOL=1.5, RSI_LO=50, RSI_HI=65),
    # Best combo from early runs (placeholder — updated as results come in)
    dict(ORB=15, STOP_MULT=1.5, TP_MULT=4.0, RISK=0.01, VOL=2.0, RSI_LO=50, RSI_HI=65),
    dict(ORB=30, STOP_MULT=1.5, TP_MULT=4.0, RISK=0.01, VOL=2.0, RSI_LO=50, RSI_HI=65),
    dict(ORB=15, STOP_MULT=2.0, TP_MULT=4.0, RISK=0.01, VOL=2.0, RSI_LO=45, RSI_HI=65),
]

# ── Auth / API (identical to qc_loop.py) ─────────────────────────────────────

def _headers(uid, tok):
    ts   = str(int(time.time()))
    h    = hashlib.sha256(f"{tok}:{ts}".encode()).hexdigest()
    cred = base64.b64encode(f"{uid}:{h}".encode()).decode()
    return {"Authorization": f"Basic {cred}", "Timestamp": ts}

def get_credentials():
    cfg  = os.path.join(ROOT, "config_keyring.py")
    text = open(cfg, encoding="utf-8", errors="ignore").read()
    def ex(key):
        m = re.search(rf'^{key}\s*=\s*["\']([^"\']+)["\']', text, re.MULTILINE)
        if not m: sys.exit(f"ERROR: {key} not found in config_keyring.py")
        return m.group(1)
    return ex("QC_USER_ID"), ex("QC_API_TOKEN")

def api(method, endpoint, uid, tok, **kwargs):
    url  = f"{BASE_URL}/{endpoint}"
    hdrs = _headers(uid, tok)
    resp = getattr(requests, method)(url, headers=hdrs, **kwargs)
    resp.raise_for_status()
    data = resp.json()
    if not data.get("success", True):
        raise RuntimeError(f"API error at {endpoint}: {data.get('errors', data)}")
    return data

def get_or_create_project(uid, tok):
    for p in api("get", "projects/read", uid, tok).get("projects", []):
        if p["name"] == PROJECT_NAME:
            return p["projectId"]
    data = api("post", "projects/create", uid, tok,
               json={"name": PROJECT_NAME, "language": "Py"})
    return data["projects"][0]["projectId"]

def upload_algorithm(pid, uid, tok):
    code = open(ALGO_FILE, encoding="utf-8").read()
    try:
        api("post", "files/update", uid, tok,
            json={"projectId": pid, "name": "main.py", "content": code})
    except Exception:
        api("post", "files/create", uid, tok,
            json={"projectId": pid, "name": "main.py", "content": code})

def compile_project(pid, uid, tok):
    data = api("post", "compile/create", uid, tok, json={"projectId": pid})
    cid  = data["compileId"]
    log.info(f"  Compiling ({cid[:16]}…)")
    while True:
        result = api("post", "compile/read", uid, tok,
                     json={"projectId": pid, "compileId": cid})
        state = result.get("state", "")
        if state == "BuildSuccess": return cid
        if state == "BuildError":
            raise RuntimeError(f"Compile error: {result.get('logs', result)}")
        time.sleep(5)

def run_backtest(pid, cid, name, uid, tok):
    data = api("post", "backtests/create", uid, tok,
               json={"projectId": pid, "compileId": cid, "backtestName": name})
    bt  = data.get("backtest") or (data.get("backtests") or [{}])[0] or data
    bid = bt.get("backtestId") or bt.get("id")
    if not bid:
        raise RuntimeError(f"No backtestId in response: {data}")
    return bid

def poll_backtest(pid, bid, uid, tok):
    log.info("  Polling…")
    while True:
        data     = api("post", "backtests/read", uid, tok,
                       json={"projectId": pid, "backtestId": bid})
        bt       = data.get("backtests", [{}])[0] if data.get("backtests") else data
        progress = bt.get("progress", 0)
        status   = bt.get("status", "")
        log.info(f"  {progress*100:.1f}%  {status}")
        if progress >= 1.0 or status.lower() in ("completed", "error"):
            if status.lower() == "error":
                raise RuntimeError(f"Backtest error: {bt.get('runtimeError')}")
            return bt
        time.sleep(POLL_INTERVAL)

# ── Parameter patching ────────────────────────────────────────────────────────

def patch_params(params):
    code = open(ALGO_FILE, encoding="utf-8").read()
    replacements = {
        r"ORB_MINUTES\s*=\s*[\d.]+":   f"ORB_MINUTES   = {params['ORB']}",
        r"ATR_STOP_MULT\s*=\s*[\d.]+": f"ATR_STOP_MULT = {params['STOP_MULT']}",
        r"ATR_TP_MULT\s*=\s*[\d.]+":   f"ATR_TP_MULT   = {params['TP_MULT']}",
        r"RISK_PCT\s*=\s*[\d.]+":      f"RISK_PCT      = {params['RISK']}",
        r"VOL_MULT\s*=\s*[\d.]+":      f"VOL_MULT      = {params['VOL']}",
        r"RSI_LO_LONG\s*=\s*[\d.]+":   f"RSI_LO_LONG   = {params['RSI_LO']}",
        r"RSI_HI_LONG\s*=\s*[\d.]+":   f"RSI_HI_LONG   = {params['RSI_HI']}",
    }
    for pattern, replacement in replacements.items():
        code = re.sub(pattern, replacement, code)
    with open(ALGO_FILE, "w", encoding="utf-8") as f:
        f.write(code)

# ── Result parsing ────────────────────────────────────────────────────────────

def parse_stats(bt):
    stats = bt.get("statistics", {}) or {}
    def pct(k):
        try: return float(str(stats.get(k,"")).replace("%","").replace(",","").strip())
        except: return None
    def flt(k):
        try: return float(str(stats.get(k,"")).replace(",","").strip())
        except: return None
    return {
        "sharpe": flt("Sharpe Ratio"), "cagr": pct("Compounding Annual Return"),
        "max_dd": pct("Drawdown"), "win_rate": pct("Win Rate"),
        "avg_win": flt("Average Win"), "avg_loss": flt("Average Loss"),
        "pl_ratio": flt("Profit-Loss Ratio"), "total_trades": flt("Total Trades"),
        "overfit": flt("Probabilistic Sharpe Ratio"),
    }

def load_state():
    if os.path.exists(STATE_FILE):
        return json.load(open(STATE_FILE))
    return {"run_index": 0, "best_sharpe": -999, "best_run": None, "history": []}

def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)

# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    log.info("\n══ BattureBot SPY Intraday Loop ══════════════════════════")
    log.info(f"  Target: Sharpe > {TARGET_SHARPE}  |  Candidates: {len(PARAM_CANDIDATES)}")

    uid, tok = get_credentials()
    pid = get_or_create_project(uid, tok)
    log.info(f"  Project: {PROJECT_NAME} (id={pid})")

    state = load_state()
    log.info(f"  Resuming from run index {state['run_index']}")

    for _ in range(MAX_RUNS):
        idx = state["run_index"]
        if idx >= len(PARAM_CANDIDATES):
            log.info("  All candidates exhausted.")
            break

        params    = PARAM_CANDIDATES[idx]
        run_name  = f"SPY_{time.strftime('%Y%m%d_%H%M%S')}_r{idx}"
        log.info(f"\n── Candidate {idx}: {params}")

        patch_params(params)
        upload_algorithm(pid, uid, tok)
        cid = compile_project(pid, uid, tok)
        bid = run_backtest(pid, cid, run_name, uid, tok)
        log.info(f"  Backtest: {bid}")

        bt      = poll_backtest(pid, bid, uid, tok)
        metrics = parse_stats(bt)

        log.info(f"  CAGR={metrics['cagr']}%  Sharpe={metrics['sharpe']}  "
                 f"DD={metrics['max_dd']}%  Trades={metrics['total_trades']}  "
                 f"WR={metrics['win_rate']}%  P/L={metrics['pl_ratio']}")

        result_path = os.path.join(RESULTS, f"{run_name}.json")
        with open(result_path, "w") as f:
            json.dump({"params": params, "metrics": metrics, "raw": bt}, f, indent=2)

        state["history"].append({"run": run_name, "idx": idx,
                                  "params": params, "metrics": metrics})
        sharpe = metrics["sharpe"] or -999
        if sharpe > state["best_sharpe"]:
            state["best_sharpe"] = sharpe
            state["best_run"]    = run_name
            shutil.copy(ALGO_FILE, os.path.join(RESULTS, f"best_algo_{run_name}.py"))
            log.info(f"  ★ New best: {sharpe}")

        state["run_index"] = idx + 1
        save_state(state)

        overfit_ok = (metrics["overfit"] is None or metrics["overfit"] < TARGET_OVERFIT)
        if sharpe >= TARGET_SHARPE and overfit_ok:
            log.info(f"\n✓ TARGET REACHED — Sharpe={sharpe}")
            break

        time.sleep(10)

    log.info(f"\n── Done  |  Best Sharpe: {state['best_sharpe']}  ({state['best_run']})")

if __name__ == "__main__":
    main()

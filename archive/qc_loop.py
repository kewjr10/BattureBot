"""
qc_loop.py — BattureBot autonomous backtest iteration loop
Runs backtests, analyzes results, adjusts parameters, repeats.
Target: Sharpe > 1.75, overfit score < 30.

Usage:
    python qc_loop.py

Results saved to: BattureBot/bt_results/
Logs saved to:    BattureBot/bt_results/loop.log
"""

import hashlib, base64, time, json, re, os, sys, shutil, logging
import requests

# ── Paths ─────────────────────────────────────────────────────────────────────

ROOT       = os.path.dirname(os.path.abspath(__file__))
ALGO_FILE  = os.path.join(ROOT, "quantconnect_swing.py")
RESULTS    = os.path.join(ROOT, "bt_results")
LOG_FILE   = os.path.join(RESULTS, "loop.log")
STATE_FILE = os.path.join(RESULTS, "loop_state.json")
os.makedirs(RESULTS, exist_ok=True)

# ── Logging ───────────────────────────────────────────────────────────────────

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger(__name__)

# ── Targets ───────────────────────────────────────────────────────────────────

TARGET_SHARPE  = 1.75
TARGET_OVERFIT = 30      # lower is better; None means not available
MAX_RUNS       = 999  # effectively unlimited — stops when candidates exhausted or target hit
BASE_URL       = "https://www.quantconnect.com/api/v2"
PROJECT_NAME   = "BattureSwing"
POLL_INTERVAL  = 45

# ── Parameter search space (iterated systematically) ─────────────────────────
# Each dict is one candidate configuration.  Loop starts at index 0 and
# advances after each run based on results.

PARAM_CANDIDATES = [
    # Phase 1 — tighten scorer, keep current TP/stop
    dict(MIN_SCORE=8.0, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.20, TIME_STOP=45, ADX_STRONG=30, VOL_MULT=1.5, MAX_POS=3),
    dict(MIN_SCORE=8.5, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.20, TIME_STOP=45, ADX_STRONG=30, VOL_MULT=1.5, MAX_POS=3),
    dict(MIN_SCORE=9.0, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.20, TIME_STOP=45, ADX_STRONG=30, VOL_MULT=1.5, MAX_POS=3),
    # Phase 2 — tighter TP/stop with best scorer from phase 1
    dict(MIN_SCORE=8.5, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.15, TIME_STOP=35, ADX_STRONG=30, VOL_MULT=1.5, MAX_POS=3),
    dict(MIN_SCORE=8.5, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.12, TIME_STOP=28, ADX_STRONG=30, VOL_MULT=1.5, MAX_POS=3),
    # Phase 3 — tighten trend filter
    dict(MIN_SCORE=8.5, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.15, TIME_STOP=35, ADX_STRONG=35, VOL_MULT=1.5, MAX_POS=3),
    dict(MIN_SCORE=8.5, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.15, TIME_STOP=35, ADX_STRONG=35, VOL_MULT=2.0, MAX_POS=3),
    # Phase 4 — looser stop to let winners run
    dict(MIN_SCORE=8.5, ATR_MULT=2.5, PARTIAL=0.08, FULL_TP=0.25, TIME_STOP=40, ADX_STRONG=35, VOL_MULT=2.0, MAX_POS=3),
    dict(MIN_SCORE=9.0, ATR_MULT=2.5, PARTIAL=0.08, FULL_TP=0.25, TIME_STOP=40, ADX_STRONG=35, VOL_MULT=2.0, MAX_POS=3),
    # Phase 5 — more concurrent positions (diversification)
    dict(MIN_SCORE=8.5, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.15, TIME_STOP=35, ADX_STRONG=35, VOL_MULT=2.0, MAX_POS=5),
    dict(MIN_SCORE=9.0, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.15, TIME_STOP=35, ADX_STRONG=35, VOL_MULT=2.0, MAX_POS=5),
]

# ── Auth ──────────────────────────────────────────────────────────────────────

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

# ── API ───────────────────────────────────────────────────────────────────────

def api(method, endpoint, uid, tok, **kwargs):
    url  = f"{BASE_URL}/{endpoint}"
    hdrs = _headers(uid, tok)
    resp = getattr(requests, method)(url, headers=hdrs, **kwargs)
    resp.raise_for_status()
    data = resp.json()
    if not data.get("success", True):
        raise RuntimeError(f"API error at {endpoint}: {data.get('errors', data)}")
    return data

# ── Project ───────────────────────────────────────────────────────────────────

def get_or_create_project(uid, tok):
    projects = api("get", "projects/read", uid, tok).get("projects", [])
    for p in projects:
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
        if state == "BuildSuccess":
            return cid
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
    log.info("  Polling backtest…")
    while True:
        data = api("post", "backtests/read", uid, tok,
                   json={"projectId": pid, "backtestId": bid})
        bt       = data.get("backtests", [{}])[0] if data.get("backtests") else data
        progress = bt.get("progress", 0)
        status   = bt.get("status", "")
        log.info(f"  Progress: {progress*100:.1f}%  status={status}")
        if progress >= 1.0 or status.lower() in ("completed", "error"):
            if status.lower() == "error":
                raise RuntimeError(f"Backtest error: {bt.get('runtimeError')}")
            return bt
        time.sleep(POLL_INTERVAL)

# ── Parameter patching ────────────────────────────────────────────────────────

def patch_params(params: dict):
    """Update constants in quantconnect_swing.py in-place."""
    code = open(ALGO_FILE, encoding="utf-8").read()

    replacements = {
        r"MIN_SCORE\s*=\s*[\d.]+":      f"MIN_SCORE      = {params['MIN_SCORE']}",
        r"ATR_MULT_STOP\s*=\s*[\d.]+":  f"ATR_MULT_STOP  = {params['ATR_MULT']}",
        r"PARTIAL_TP\s*=\s*[\d.]+":     f"PARTIAL_TP     = {params['PARTIAL']}",
        r"FULL_TP\s*=\s*[\d.]+":        f"FULL_TP        = {params['FULL_TP']}",
        r"TIME_STOP_DAYS\s*=\s*[\d.]+": f"TIME_STOP_DAYS = {params['TIME_STOP']}",
        r"ADX_STRONG\s*=\s*[\d.]+":     f"ADX_STRONG     = {params['ADX_STRONG']}",
        r"VOL_MULT\s*=\s*[\d.]+":       f"VOL_MULT       = {params['VOL_MULT']}",
        r"MAX_POSITIONS\s*=\s*[\d.]+":  f"MAX_POSITIONS  = {params['MAX_POS']}",
    }
    for pattern, replacement in replacements.items():
        code = re.sub(pattern, replacement, code)

    with open(ALGO_FILE, "w", encoding="utf-8") as f:
        f.write(code)

# ── Result parsing ────────────────────────────────────────────────────────────

def parse_stats(bt: dict) -> dict:
    stats = bt.get("statistics", {}) or {}

    def pct(key):
        v = stats.get(key, "")
        try: return float(str(v).replace("%","").replace(",","").strip())
        except: return None

    def flt(key):
        v = stats.get(key, "")
        try: return float(str(v).replace(",","").strip())
        except: return None

    return {
        "sharpe":       flt("Sharpe Ratio"),
        "cagr":         pct("Compounding Annual Return"),
        "total_return": pct("Total Net Profit"),
        "max_dd":       pct("Drawdown"),
        "win_rate":     pct("Win Rate"),
        "avg_win":      flt("Average Win"),
        "avg_loss":     flt("Average Loss"),
        "pl_ratio":     flt("Profit-Loss Ratio"),
        "total_trades": flt("Total Trades"),
        "overfit":      flt("Probabilistic Sharpe Ratio") or flt("Out-of-Sample Sharpe"),
    }

def print_summary(run_name, params, metrics):
    log.info(f"\n{'='*60}")
    log.info(f"  {run_name}")
    log.info(f"  Params: score={params['MIN_SCORE']} atr={params['ATR_MULT']} "
             f"tp={params['FULL_TP']} stop={params['TIME_STOP']}d "
             f"adx={params['ADX_STRONG']} vol={params['VOL_MULT']}x pos={params['MAX_POS']}")
    log.info(f"  CAGR={metrics['cagr']}%  Sharpe={metrics['sharpe']}  "
             f"MaxDD={metrics['max_dd']}%  Trades={metrics['total_trades']}")
    log.info(f"  WinRate={metrics['win_rate']}%  AvgWin={metrics['avg_win']}  "
             f"AvgLoss={metrics['avg_loss']}  P/L={metrics['pl_ratio']}")
    if metrics['overfit'] is not None:
        log.info(f"  Overfit proxy={metrics['overfit']:.3f}")
    log.info(f"{'='*60}\n")

# ── State persistence ─────────────────────────────────────────────────────────

def load_state():
    if os.path.exists(STATE_FILE):
        return json.load(open(STATE_FILE))
    return {"run_index": 0, "best_sharpe": -999, "best_run": None, "history": []}

def save_state(state):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2)

# ── Main loop ─────────────────────────────────────────────────────────────────

def main():
    log.info("\n══ BattureBot QC Autonomous Loop ══════════════════════════")
    log.info(f"  Target: Sharpe > {TARGET_SHARPE}  |  Candidates: {len(PARAM_CANDIDATES)}")

    uid, tok = get_credentials()
    log.info("  Credentials loaded.")
    pid = get_or_create_project(uid, tok)
    log.info(f"  Project: {PROJECT_NAME} (id={pid})")

    state = load_state()
    log.info(f"  Resuming from run index {state['run_index']}  "
             f"(best Sharpe so far: {state['best_sharpe']})")

    for run_num in range(MAX_RUNS):
        idx = state["run_index"]
        if idx >= len(PARAM_CANDIDATES):
            log.info("  All parameter candidates exhausted.")
            break

        params = PARAM_CANDIDATES[idx]
        run_name = f"Loop_{time.strftime('%Y%m%d_%H%M%S')}_r{idx}"
        log.info(f"\n── Run {run_num+1} (candidate {idx}) ─────────────────────────────")
        log.info(f"  {params}")

        # Patch algorithm and upload
        patch_params(params)
        upload_algorithm(pid, uid, tok)
        cid = compile_project(pid, uid, tok)
        log.info("  Compiled.")

        bid = run_backtest(pid, cid, run_name, uid, tok)
        log.info(f"  Backtest started: {bid}")

        bt      = poll_backtest(pid, bid, uid, tok)
        metrics = parse_stats(bt)
        print_summary(run_name, params, metrics)

        # Save full result
        result_path = os.path.join(RESULTS, f"{run_name}.json")
        with open(result_path, "w") as f:
            json.dump({"params": params, "metrics": metrics, "raw": bt}, f, indent=2)

        # Update state
        entry = {"run": run_name, "idx": idx, "params": params, "metrics": metrics}
        state["history"].append(entry)

        sharpe = metrics["sharpe"] or -999
        if sharpe > state["best_sharpe"]:
            state["best_sharpe"] = sharpe
            state["best_run"]    = run_name
            # Keep a copy of the best algorithm
            shutil.copy(ALGO_FILE, os.path.join(RESULTS, f"best_algo_{run_name}.py"))
            log.info(f"  ★ New best Sharpe: {sharpe}")

        state["run_index"] = idx + 1
        save_state(state)

        # Check targets
        overfit_ok = (
            metrics["overfit"] is None or
            TARGET_OVERFIT is None or
            metrics["overfit"] < TARGET_OVERFIT
        )
        if sharpe >= TARGET_SHARPE and overfit_ok:
            log.info(f"\n✓ TARGET REACHED — Sharpe={sharpe}  Run={run_name}")
            log.info(f"  Best algorithm saved to: bt_results/best_algo_{run_name}.py")
            break

        # Brief pause between runs
        time.sleep(10)

    log.info(f"\n── Loop complete ──────────────────────────────────────────")
    log.info(f"  Best Sharpe: {state['best_sharpe']}  ({state['best_run']})")
    log.info(f"  Results: {RESULTS}")

if __name__ == "__main__":
    main()

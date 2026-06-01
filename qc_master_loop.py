"""
qc_master_loop.py — BattureBot sequential backtest loop
Runs all swing candidates first, then all SPY intraday candidates.
Only one backtest runs on QC at a time — no queue congestion.

Usage:
    python qc_master_loop.py

Results:
    BattureBot/bt_results/       — swing runs
    BattureBot/bt_spy_results/   — SPY intraday runs
    BattureBot/bt_results/master_loop.log — combined log
"""

import hashlib, base64, time, json, re, os, sys, shutil, logging
import requests

ROOT = os.path.dirname(os.path.abspath(__file__))

SWING_ALGO   = os.path.join(ROOT, "quantconnect_swing.py")
SPY_ALGO     = os.path.join(ROOT, "qc_spy_intraday.py")
SWING_RESULTS = os.path.join(ROOT, "bt_results")
SPY_RESULTS   = os.path.join(ROOT, "bt_spy_results")
LOG_FILE      = os.path.join(SWING_RESULTS, "master_loop.log")

os.makedirs(SWING_RESULTS, exist_ok=True)
os.makedirs(SPY_RESULTS,   exist_ok=True)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(message)s",
    handlers=[
        logging.FileHandler(LOG_FILE, encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger(__name__)

TARGET_SHARPE  = 1.75
TARGET_OVERFIT = 30
BASE_URL       = "https://www.quantconnect.com/api/v2"
POLL_INTERVAL  = 45
START_TIMEOUT_SEC = 120     # if backtest hasn't started (status="" and progress=0) by then, skip
STUCK_TIMEOUT_SEC = 600     # if progress hasn't advanced for 10 min, cancel and skip

# ── Swing parameter candidates ────────────────────────────────────────────────

SWING_CANDIDATES = [
    dict(MIN_SCORE=8.0, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.20, TIME_STOP=45, ADX_STRONG=30, VOL_MULT=1.5, MAX_POS=3),
    dict(MIN_SCORE=8.5, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.20, TIME_STOP=45, ADX_STRONG=30, VOL_MULT=1.5, MAX_POS=3),
    dict(MIN_SCORE=9.0, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.20, TIME_STOP=45, ADX_STRONG=30, VOL_MULT=1.5, MAX_POS=3),
    dict(MIN_SCORE=8.5, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.15, TIME_STOP=35, ADX_STRONG=30, VOL_MULT=1.5, MAX_POS=3),
    dict(MIN_SCORE=8.5, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.12, TIME_STOP=28, ADX_STRONG=30, VOL_MULT=1.5, MAX_POS=3),
    dict(MIN_SCORE=8.5, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.15, TIME_STOP=35, ADX_STRONG=35, VOL_MULT=1.5, MAX_POS=3),
    dict(MIN_SCORE=8.5, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.15, TIME_STOP=35, ADX_STRONG=35, VOL_MULT=2.0, MAX_POS=3),
    dict(MIN_SCORE=8.5, ATR_MULT=2.5, PARTIAL=0.08, FULL_TP=0.25, TIME_STOP=40, ADX_STRONG=35, VOL_MULT=2.0, MAX_POS=3),
    dict(MIN_SCORE=9.0, ATR_MULT=2.5, PARTIAL=0.08, FULL_TP=0.25, TIME_STOP=40, ADX_STRONG=35, VOL_MULT=2.0, MAX_POS=3),
    dict(MIN_SCORE=8.5, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.15, TIME_STOP=35, ADX_STRONG=35, VOL_MULT=2.0, MAX_POS=5),
    dict(MIN_SCORE=9.0, ATR_MULT=3.0, PARTIAL=0.06, FULL_TP=0.15, TIME_STOP=35, ADX_STRONG=35, VOL_MULT=2.0, MAX_POS=5),
]

# ── SPY intraday parameter candidates ─────────────────────────────────────────

SPY_CANDIDATES = [
    dict(ORB=30, STOP_MULT=2.0, TP_MULT=3.0, RISK=0.01, VOL=1.5, RSI_LO=45, RSI_HI=70),
    dict(ORB=15, STOP_MULT=2.0, TP_MULT=3.0, RISK=0.01, VOL=1.5, RSI_LO=45, RSI_HI=70),
    dict(ORB=60, STOP_MULT=2.0, TP_MULT=3.0, RISK=0.01, VOL=1.5, RSI_LO=45, RSI_HI=70),
    dict(ORB=30, STOP_MULT=1.5, TP_MULT=3.0, RISK=0.01, VOL=1.5, RSI_LO=45, RSI_HI=70),
    dict(ORB=30, STOP_MULT=2.0, TP_MULT=4.0, RISK=0.01, VOL=1.5, RSI_LO=45, RSI_HI=70),
    dict(ORB=30, STOP_MULT=2.0, TP_MULT=3.0, RISK=0.01, VOL=2.0, RSI_LO=45, RSI_HI=70),
    dict(ORB=30, STOP_MULT=2.0, TP_MULT=3.0, RISK=0.01, VOL=1.5, RSI_LO=50, RSI_HI=65),
    dict(ORB=15, STOP_MULT=1.5, TP_MULT=4.0, RISK=0.01, VOL=2.0, RSI_LO=50, RSI_HI=65),
    dict(ORB=30, STOP_MULT=1.5, TP_MULT=4.0, RISK=0.01, VOL=2.0, RSI_LO=50, RSI_HI=65),
    dict(ORB=15, STOP_MULT=2.0, TP_MULT=4.0, RISK=0.01, VOL=2.0, RSI_LO=45, RSI_HI=65),
]

# ── Auth / API ────────────────────────────────────────────────────────────────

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

def get_or_create_project(name, uid, tok):
    for p in api("get", "projects/read", uid, tok).get("projects", []):
        if p["name"] == name:
            return p["projectId"]
    data = api("post", "projects/create", uid, tok,
               json={"name": name, "language": "Py"})
    return data["projects"][0]["projectId"]

def upload(pid, algo_file, uid, tok):
    code = open(algo_file, encoding="utf-8").read()
    try:
        api("post", "files/update", uid, tok,
            json={"projectId": pid, "name": "main.py", "content": code})
    except Exception:
        api("post", "files/create", uid, tok,
            json={"projectId": pid, "name": "main.py", "content": code})

def compile_(pid, uid, tok):
    data = api("post", "compile/create", uid, tok, json={"projectId": pid})
    log.info(f"    compile/create response: {json.dumps(data)[:500]}")
    cid  = data.get("compileId")
    if not cid:
        raise RuntimeError(f"No compileId in compile/create response: {data}")
    while True:
        r = api("post", "compile/read", uid, tok,
                json={"projectId": pid, "compileId": cid})
        state = r.get("state")
        if state == "BuildSuccess": return cid
        if state == "BuildError":
            raise RuntimeError(f"Compile failed: {r.get('logs','')}")
        time.sleep(5)

def start_bt(pid, cid, name, uid, tok):
    data = api("post", "backtests/create", uid, tok,
               json={"projectId": pid, "compileId": cid, "backtestName": name})
    log.info(f"    backtests/create response: {json.dumps(data)[:500]}")
    bt  = data.get("backtest") or (data.get("backtests") or [{}])[0] or data
    bid = bt.get("backtestId") or bt.get("id")
    if not bid: raise RuntimeError(f"No backtestId: {data}")
    return bid

def cancel_bt(pid, bid, uid, tok):
    """Best-effort cancel of a stuck backtest on QC. Swallows errors."""
    for endpoint in ("backtests/delete", "backtests/update"):
        try:
            payload = {"projectId": pid, "backtestId": bid}
            if endpoint == "backtests/update":
                payload["note"] = "cancelled by master loop (stuck)"
            api("post", endpoint, uid, tok, json=payload)
            return
        except Exception:
            continue

def poll(pid, bid, uid, tok):
    start              = time.time()
    last_progress      = -1.0
    last_progress_time = start
    while True:
        data = api("post", "backtests/read", uid, tok,
                   json={"projectId": pid, "backtestId": bid})
        # QC returns the backtest under singular "backtest"; fall back to
        # plural "backtests" list or the raw payload for any odd shape.
        bt = (data.get("backtest")
              or (data.get("backtests") or [{}])[0]
              or data)
        progress = bt.get("progress", 0) or 0
        status   = bt.get("status", "") or ""
        log.info(f"    {progress*100:.1f}%  {status}")
        status_l = status.lower().rstrip(".")
        if progress >= 1.0 or status_l in ("completed", "error", "runtime error"):
            if status_l in ("error", "runtime error") or bt.get("error"):
                raise RuntimeError(
                    f"Backtest error: status={status!r} "
                    f"error={bt.get('error')!r} runtimeError={bt.get('runtimeError')!r}")
            return bt

        now     = time.time()
        elapsed = now - start
        if progress > last_progress:
            last_progress      = progress
            last_progress_time = now

        # Never-started guard: empty status AND 0% after START_TIMEOUT_SEC → skip.
        if elapsed > START_TIMEOUT_SEC and progress == 0 and not status.strip():
            cancel_bt(pid, bid, uid, tok)
            raise TimeoutError(
                f"backtest {bid} never started "
                f"(status='' progress=0% after {int(elapsed)}s)")

        # Stuck guard: progress hasn't advanced for STUCK_TIMEOUT_SEC.
        if (now - last_progress_time) > STUCK_TIMEOUT_SEC:
            cancel_bt(pid, bid, uid, tok)
            raise TimeoutError(
                f"backtest {bid} stuck at {progress*100:.1f}% "
                f"for {int(now - last_progress_time)}s")

        time.sleep(POLL_INTERVAL)

def parse_stats(bt):
    s = bt.get("statistics", {}) or {}
    def pct(k):
        try: return float(str(s.get(k,"")).replace("%","").replace(",","").strip())
        except: return None
    def flt(k):
        try: return float(str(s.get(k,"")).replace(",","").strip())
        except: return None
    return {
        "sharpe": flt("Sharpe Ratio"), "cagr": pct("Compounding Annual Return"),
        "max_dd": pct("Drawdown"), "win_rate": pct("Win Rate"),
        "avg_win": flt("Average Win"), "avg_loss": flt("Average Loss"),
        "pl_ratio": flt("Profit-Loss Ratio"), "total_trades": flt("Total Trades"),
        "overfit": flt("Probabilistic Sharpe Ratio"),
    }

# ── Parameter patching ────────────────────────────────────────────────────────

def patch_swing(algo_file, p):
    code = open(algo_file, encoding="utf-8").read()
    for pat, val in [
        (r"MIN_SCORE\s*=\s*[\d.]+",      f"MIN_SCORE      = {p['MIN_SCORE']}"),
        (r"ATR_MULT_STOP\s*=\s*[\d.]+",  f"ATR_MULT_STOP  = {p['ATR_MULT']}"),
        (r"PARTIAL_TP\s*=\s*[\d.]+",     f"PARTIAL_TP     = {p['PARTIAL']}"),
        (r"FULL_TP\s*=\s*[\d.]+",        f"FULL_TP        = {p['FULL_TP']}"),
        (r"TIME_STOP_DAYS\s*=\s*[\d.]+", f"TIME_STOP_DAYS = {p['TIME_STOP']}"),
        (r"ADX_STRONG\s*=\s*[\d.]+",     f"ADX_STRONG     = {p['ADX_STRONG']}"),
        (r"VOL_MULT\s*=\s*[\d.]+",       f"VOL_MULT       = {p['VOL_MULT']}"),
        (r"MAX_POSITIONS\s*=\s*[\d.]+",  f"MAX_POSITIONS  = {p['MAX_POS']}"),
    ]:
        code = re.sub(pat, val, code)
    open(algo_file, "w", encoding="utf-8").write(code)

def patch_spy(algo_file, p):
    code = open(algo_file, encoding="utf-8").read()
    for pat, val in [
        (r"ORB_MINUTES\s*=\s*[\d.]+",   f"ORB_MINUTES   = {p['ORB']}"),
        (r"ATR_STOP_MULT\s*=\s*[\d.]+", f"ATR_STOP_MULT = {p['STOP_MULT']}"),
        (r"ATR_TP_MULT\s*=\s*[\d.]+",   f"ATR_TP_MULT   = {p['TP_MULT']}"),
        (r"RISK_PCT\s*=\s*[\d.]+",      f"RISK_PCT      = {p['RISK']}"),
        (r"VOL_MULT\s*=\s*[\d.]+",      f"VOL_MULT      = {p['VOL']}"),
        (r"RSI_LO_LONG\s*=\s*[\d.]+",   f"RSI_LO_LONG   = {p['RSI_LO']}"),
        (r"RSI_HI_LONG\s*=\s*[\d.]+",   f"RSI_HI_LONG   = {p['RSI_HI']}"),
    ]:
        code = re.sub(pat, val, code)
    open(algo_file, "w", encoding="utf-8").write(code)

# ── State ─────────────────────────────────────────────────────────────────────

def load_state(path):
    if os.path.exists(path):
        return json.load(open(path))
    return {"run_index": 0, "best_sharpe": -999, "best_run": None, "history": []}

def save_state(state, path):
    json.dump(state, open(path, "w"), indent=2)

# ── Run one backtest ──────────────────────────────────────────────────────────

def run_one(label, pid, algo_file, patch_fn, params, results_dir, uid, tok):
    run_name = f"{label}_{time.strftime('%Y%m%d_%H%M%S')}"
    patch_fn(algo_file, params)
    upload(pid, algo_file, uid, tok)
    log.info(f"  Compiling...")
    cid = compile_(pid, uid, tok)
    log.info(f"  Compiled. Starting backtest...")
    bid = start_bt(pid, cid, run_name, uid, tok)
    log.info(f"  Polling {bid}")
    bt = poll(pid, bid, uid, tok)
    metrics = parse_stats(bt)
    path = os.path.join(results_dir, f"{run_name}.json")
    json.dump({"params": params, "metrics": metrics, "raw": bt},
              open(path, "w"), indent=2)
    return run_name, metrics

# ── Phase runner ──────────────────────────────────────────────────────────────

def run_phase(label, project_name, algo_file, patch_fn, candidates,
              results_dir, state_file, uid, tok):
    pid   = get_or_create_project(project_name, uid, tok)
    state = load_state(state_file)
    log.info(f"\n{'='*60}")
    log.info(f"  PHASE: {label}  ({len(candidates)} candidates)")
    log.info(f"  Resuming from index {state['run_index']}")

    target_hit = False
    for idx in range(state["run_index"], len(candidates)):
        params = candidates[idx]
        log.info(f"\n  Candidate {idx}: {params}")
        try:
            run_name, metrics = run_one(
                label, pid, algo_file, patch_fn, params, results_dir, uid, tok)
        except TimeoutError as e:
            log.error(f"  TIMEOUT: candidate {idx} stuck at 0% for 10 min - skipping ({e})")
            state["run_index"] = idx + 1
            save_state(state, state_file)
            continue
        except Exception as e:
            log.error(f"  Run failed: {e}")
            state["run_index"] = idx + 1
            save_state(state, state_file)
            continue

        sharpe = metrics.get("sharpe", -999) or -999
        cagr   = metrics.get("cagr",   0)    or 0
        dd     = metrics.get("max_dd", 0)    or 0
        wr     = metrics.get("win_rate", 0)  or 0
        log.info(f"  Result: Sharpe={sharpe:.3f}  CAGR={cagr:.1f}%  MaxDD={dd:.1f}%  WinRate={wr:.0f}%")

        if sharpe > state["best_sharpe"]:
            state["best_sharpe"] = sharpe
            state["best_run"]    = run_name
            shutil.copy(algo_file, os.path.join(results_dir, f"best_{run_name}.py"))
            log.info(f"  *** New best: {run_name}  Sharpe={sharpe:.3f} ***")

        state.setdefault("history", []).append({"run": run_name, "params": params, "metrics": metrics})
        state["run_index"] = idx + 1
        save_state(state, state_file)

        if sharpe >= TARGET_SHARPE:
            log.info(f"\n  TARGET HIT: Sharpe={sharpe:.3f} >= {TARGET_SHARPE}")
            target_hit = True
            break

    log.info(f"\n  Phase {label} complete. Best Sharpe: {state['best_sharpe']:.3f}  ({state['best_run']})")
    return target_hit, state["best_sharpe"], state["best_run"]


# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    uid, tok = get_credentials()
    log.info("\n== BattureBot Master Loop ==================================")
    log.info(f"   Target: Sharpe > {TARGET_SHARPE}  |  Overfit < {TARGET_OVERFIT}")
    log.info(f"   Swing candidates: {len(SWING_CANDIDATES)}")
    log.info(f"   SPY candidates:   {len(SPY_CANDIDATES)}")
    log.info("   Credentials loaded.")

    swing_state_file = os.path.join(SWING_RESULTS, "master_state_swing.json")
    spy_state_file   = os.path.join(SPY_RESULTS,   "master_state_spy.json")

    # ── Swing phase ───────────────────────────────────────────────────────────
    hit, best_sharpe, best_run = run_phase(
        "SWING", "BattureBot-Swing", SWING_ALGO, patch_swing,
        SWING_CANDIDATES, SWING_RESULTS, swing_state_file, uid, tok,
    )
    if hit:
        log.info(f"\n  SWING target achieved — skipping SPY phase.")
        log.info(f"  Best config: {best_run}  Sharpe={best_sharpe:.3f}")
        return

    log.info(f"\n  Swing best Sharpe: {best_sharpe:.3f} (target {TARGET_SHARPE}) — moving to SPY phase.")

    # ── SPY intraday phase ────────────────────────────────────────────────────
    hit, best_sharpe, best_run = run_phase(
        "SPY", "BattureBot-SPY", SPY_ALGO, patch_spy,
        SPY_CANDIDATES, SPY_RESULTS, spy_state_file, uid, tok,
    )
    if hit:
        log.info(f"\n  SPY target achieved!")
        log.info(f"  Best config: {best_run}  Sharpe={best_sharpe:.3f}")
    else:
        log.info(f"\n  All candidates exhausted. Best overall Sharpe: {best_sharpe:.3f}")
        log.info("  Review bt_results/ and bt_spy_results/ for next iteration ideas.")


if __name__ == "__main__":
    main()
"run_index"] = idx + 1
            save_state(state, state_file)
            continue

        log.info(f"  -> Sharpe={metrics['sharpe']}  CAGR={metrics['cagr']}%  "
                 f"DD={metrics['max_dd']}%  Trades={metrics['total_trades']}  "
                 f"WR={metrics['win_rate']}%  P/L={metrics['pl_ratio']}")

        entry = {"run": run_name, "idx": idx, "params": params, "metrics": metrics}
        state["history"].append(entry)
        sharpe = metrics["sharpe"] or -999
        if sharpe > state["best_sharpe"]:
            state["best_sharpe"] = sharpe
            state["best_run"]    = run_name
            shutil.copy(algo_file, os.path.join(results_dir, f"best_{run_name}.py"))
            log.info(f"  * New best: Sharpe={sharpe}")

        state["run_index"] = idx + 1
        save_state(state, state_file)

        overfit_ok = (metrics["overfit"] is None or
                      metrics["overfit"] < TARGET_OVERFIT)
        if sharpe >= TARGET_SHARPE and overfit_ok:
            log.info(f"\n  OK TARGET REACHED - Sharpe={sharpe}")
            target_hit = True
            break

        time.sleep(10)

    log.info(f"\n  {label} done. Best Sharpe: {state['best_sharpe']} ({state['best_run']})")
    return target_hit

# ── Main ──────────────────────────────────────────────────────────────────────

def main():
    log.info("\n== BattureBot Master Loop ==================================")
    log.info(f"  Target: Sharpe > {TARGET_SHARPE}  |  Overfit < {TARGET_OVERFIT}")
    log.info(f"  Swing candidates: {len(SWING_CANDIDATES)}")
    log.info(f"  SPY candidates:   {len(SPY_CANDIDATES)}")

    uid, tok = get_credentials()
    log.info("  Credentials loaded.")

    # Phase 1: Swing strategy
    swing_state = os.path.join(SWING_RESULTS, "master_state_swing.json")
    hit = run_phase("SWING", "BattureSwing", SWING_ALGO, patch_swing,
                    SWING_CANDIDATES, SWING_RESULTS, swing_state, uid, tok)

    if hit:
        log.info("\n  Target already hit in swing phase. Skipping SPY phase.")
        return

    # Phase 2: SPY intraday
    spy_state = os.path.join(SPY_RESULTS, "master_state_spy.json")
    run_phase("SPY", "BattureSPY", SPY_ALGO, patch_spy,
              SPY_CANDIDATES, SPY_RESULTS, spy_state, uid, tok)

    log.info("\n== Master loop complete ====================================")

if __name__ == "__main__":
    main()
["run_index"] = idx + 1
            save_state(state, state_file)
            continue

        sharpe = metrics.get("sharpe", -999) or -999
        cagr   = metrics.get("cagr",   0)    or 0
        dd     = metrics.get("max_dd", 0)    or 0
        wr     = metrics.get("win_rate", 0)  or 0
        log.info(f"  Result: Sharpe={sharpe:.3f}  CAGR={cagr:.1f}%  MaxDD={dd:.1f}%  WinRate={wr:.0f}%")

        if sharpe > state["best_sharpe"]:
            state["best_sharpe"] = sharpe
            state["best_run"]    = run_name
            shutil.copy(algo_file, os.path.join(results_dir, f"best_{run_name}.py"))
            log.info(f"  *** New best: {run_name}  Sharpe={sharpe:.3f} ***")

        state.setdefault("history", []).append({"run": run_name, "params": params, "metrics": metrics})
        state["run_index"] = idx + 1
        save_state(state, state_file)

        if sharpe >= TARGET_SHARPE:
            log.info(f"\n  TARGET HIT: Sharpe={sharpe:.3f} >= {TARGET_SHARPE}")
            target_hit = True
            break

    log.info(f"\n  Phase {label} complete. Best Sharpe: {state['best_sharpe']:.3f}  ({state['best_run']})")
    return target_hit, state["best_sharpe"], state["best_run"]


# -- Main ---------------------------------------------------------------------

def main():
    uid, tok = get_credentials()
    log.info("\n== BattureBot Master Loop ==================================")
    log.info(f"   Target: Sharpe > {TARGET_SHARPE}  |  Overfit < {TARGET_OVERFIT}")
    log.info(f"   Swing candidates: {len(SWING_CANDIDATES)}")
    log.info(f"   SPY candidates:   {len(SPY_CANDIDATES)}")
    log.info("   Credentials loaded.")

    swing_state_file = os.path.join(SWING_RESULTS, "master_state_swing.json")
    spy_state_file   = os.path.join(SPY_RESULTS,   "master_state_spy.json")

    hit, best_sharpe, best_run = run_phase(
        "SWING", "BattureBot-Swing", SWING_ALGO, patch_swing,
        SWING_CANDIDATES, SWING_RESULTS, swing_state_file, uid, tok,
    )
    if hit:
        log.info(f"\n  SWING target achieved -- skipping SPY phase.")
        log.info(f"  Best config: {best_run}  Sharpe={best_sharpe:.3f}")
        return

    log.info(f"\n  Swing best Sharpe: {best_sharpe:.3f} (target {TARGET_SHARPE}) -- moving to SPY phase.")

    hit, best_sharpe, best_run = run_phase(
        "SPY", "BattureBot-SPY", SPY_ALGO, patch_spy,
        SPY_CANDIDATES, SPY_RESULTS, spy_state_file, uid, tok,
    )
    if hit:
        log.info(f"\n  SPY target achieved!")
        log.info(f"  Best config: {best_run}  Sharpe={best_sharpe:.3f}")
    else:
        log.info(f"\n  All candidates exhausted. Best overall Sharpe: {best_sharpe:.3f}")
        log.info("  Review bt_results/ and bt_spy_results/ for next iteration ideas.")


if __name__ == "__main__":
    main()

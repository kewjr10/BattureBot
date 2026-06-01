"""
qc_swing_sweep.py — Parameter sweep of the SWING strategy on QuantConnect.

WEEKEND_RESEARCH. Read-only w.r.t. the live system: never touches config.py,
broker paths, watchlist.json, or the repo's quantconnect_swing.py (read as a
template only). Places NO orders — QC backtests only.

Grid (3 x 3 x 3 = 27 full-period runs):
    MIN_SCORE (entry threshold) : 7.0, 7.5, 8.0
    ADX_TREND (trend-entry gate): 20, 25, 30
    ATR_MULT_STOP (stop mult)   : 1.5, 2.0, 2.5

Phase A: all 27 over full period (2000-2024)  -> CAGR, Sharpe, MaxDD, WinRate
Phase B: top N by Sharpe, split IS (2000-2013) vs OOS (2014-2024) for overfit check
         (WF_SPLIT_DATE = 2014-01-01, per CLAUDE.md)

Resumable: state in agents/scratch/sweep_out/state.json. Re-running skips
completed runs. Per-run raw JSON + a consolidated results.json are written to
agents/scratch/sweep_out/.

Usage:
    python agents/scratch/qc_swing_sweep.py            # run full sweep
    python agents/scratch/qc_swing_sweep.py --smoke    # one run, measure timing
"""

import hashlib, base64, time, json, re, os, sys, logging
import requests

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
ALGO_TEMPLATE = os.path.join(ROOT, "quantconnect_swing.py")
OUT = os.path.join(ROOT, "agents", "scratch", "sweep_out")
os.makedirs(OUT, exist_ok=True)
STATE_FILE = os.path.join(OUT, "state.json")
RESULTS_FILE = os.path.join(OUT, "results.json")
LOG_FILE = os.path.join(OUT, "sweep.log")

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(message)s",
    handlers=[logging.FileHandler(LOG_FILE, encoding="utf-8"),
              logging.StreamHandler(sys.stdout)],
)
log = logging.getLogger("sweep")

BASE_URL = "https://www.quantconnect.com/api/v2"
PROJECT_NAME = "BattureBot-Sweep"
POLL_INTERVAL = 20
START_TIMEOUT_SEC = 180
STUCK_TIMEOUT_SEC = 900
TOP_N_FOR_SPLIT = 6

FULL_START, FULL_END = (2000, 1, 1), (2024, 12, 31)
IS_START, IS_END = (2000, 1, 1), (2013, 12, 31)
OOS_START, OOS_END = (2014, 1, 1), (2024, 12, 31)

MIN_SCORE_GRID = [7.0, 7.5, 8.0]
ADX_TREND_GRID = [20, 25, 30]
ATR_MULT_GRID = [1.5, 2.0, 2.5]

# ── Auth / API ────────────────────────────────────────────────────────────────

def get_credentials():
    text = open(os.path.join(ROOT, "config_keyring.py"), encoding="utf-8").read()
    uid = re.search(r'QC_USER_ID\s*=\s*"([^"]+)"', text).group(1)
    tok = re.search(r'QC_API_TOKEN\s*=\s*"([^"]+)"', text).group(1)
    return uid, tok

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
    cid = api("post", "compile/create", uid, tok, json={"projectId": pid}).get("compileId")
    if not cid:
        raise RuntimeError("no compileId")
    while True:
        r = api("post", "compile/read", uid, tok, json={"projectId": pid, "compileId": cid})
        state = r.get("state")
        if state == "BuildSuccess":
            return cid
        if state == "BuildError":
            raise RuntimeError(f"compile failed: {str(r.get('logs',''))[:800]}")
        time.sleep(4)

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
    last_prog, last_prog_t = -1.0, start
    while True:
        data = api("post", "backtests/read", uid, tok,
                   json={"projectId": pid, "backtestId": bid})
        bt = data.get("backtest") or (data.get("backtests") or [{}])[0] or data
        progress = bt.get("progress", 0) or 0
        status = (bt.get("status", "") or "")
        sl = status.lower().rstrip(".")
        if progress >= 1.0 or sl in ("completed", "error", "runtime error"):
            if sl in ("error", "runtime error") or bt.get("error"):
                raise RuntimeError(f"bt error: status={status!r} error={bt.get('error')!r} "
                                   f"rt={bt.get('runtimeError')!r}")
            return bt
        now = time.time()
        if progress > last_prog:
            last_prog, last_prog_t = progress, now
        if now - start > START_TIMEOUT_SEC and progress == 0 and not status.strip():
            raise TimeoutError(f"{bid} never started after {int(now-start)}s")
        if now - last_prog_t > STUCK_TIMEOUT_SEC:
            raise TimeoutError(f"{bid} stuck at {progress*100:.0f}% for {int(now-last_prog_t)}s")
        time.sleep(POLL_INTERVAL)

def parse_stats(bt):
    s = bt.get("statistics", {}) or {}
    def pct(k):
        try: return float(str(s.get(k, "")).replace("%", "").replace(",", "").strip())
        except: return None
    def flt(k):
        try: return float(str(s.get(k, "")).replace(",", "").strip())
        except: return None
    return {
        "sharpe": flt("Sharpe Ratio"),
        "sortino": flt("Sortino Ratio"),
        "cagr": pct("Compounding Annual Return"),
        "max_dd": pct("Drawdown"),
        "win_rate": pct("Win Rate"),
        "total_orders": flt("Total Orders"),
        "pl_ratio": flt("Profit-Loss Ratio"),
        "psr": pct("Probabilistic Sharpe Ratio"),
        "net_profit": pct("Net Profit"),
    }

# ── Source patching (template only; never written back) ─────────────────────────

def patch_source(template, min_score, adx_trend, atr_mult, start, end):
    code = template
    code = re.sub(r"MIN_SCORE\s*=\s*[\d.]+", f"MIN_SCORE      = {min_score}", code, count=1)
    code = re.sub(r"ADX_TREND\s*=\s*[\d.]+", f"ADX_TREND      = {adx_trend}", code, count=1)
    code = re.sub(r"ATR_MULT_STOP\s*=\s*[\d.]+", f"ATR_MULT_STOP  = {atr_mult}", code, count=1)
    code = re.sub(r"self\.set_start_date\([^)]*\)",
                  f"self.set_start_date({start[0]}, {start[1]}, {start[2]})", code, count=1)
    code = re.sub(r"self\.set_end_date\([^)]*\)",
                  f"self.set_end_date({end[0]}, {end[1]}, {end[2]})", code, count=1)
    # sanity: confirm each substitution landed
    assert f"MIN_SCORE      = {min_score}" in code, "MIN_SCORE patch failed"
    assert f"ADX_TREND      = {adx_trend}" in code, "ADX_TREND patch failed"
    assert f"ATR_MULT_STOP  = {atr_mult}" in code, "ATR_MULT_STOP patch failed"
    assert f"set_start_date({start[0]}" in code, "start_date patch failed"
    assert f"set_end_date({end[0]}" in code, "end_date patch failed"
    return code

# ── State ───────────────────────────────────────────────────────────────────────

def load_state():
    if os.path.exists(STATE_FILE):
        return json.load(open(STATE_FILE))
    return {"runs": {}}  # key -> {params, period, metrics}

def save_state(state):
    json.dump(state, open(STATE_FILE, "w"), indent=2)

def run_key(ms, adx, atr, period):
    return f"ms{ms}_adx{adx}_atr{atr}_{period}"

# ── One run ───────────────────────────────────────────────────────────────────

def do_run(pid, template, ms, adx, atr, period, start, end, uid, tok, state):
    key = run_key(ms, adx, atr, period)
    if key in state["runs"] and state["runs"][key].get("metrics"):
        log.info(f"  SKIP {key} (cached)")
        return state["runs"][key]["metrics"]
    code = patch_source(template, ms, adx, atr, start, end)
    upload(pid, code, uid, tok)
    cid = compile_(pid, uid, tok)
    bid = start_bt(pid, cid, key, uid, tok)
    log.info(f"  RUN  {key}  bt={bid}")
    t0 = time.time()
    bt = poll(pid, bid, uid, tok)
    metrics = parse_stats(bt)
    elapsed = int(time.time() - t0)
    json.dump({"key": key, "params": {"min_score": ms, "adx_trend": adx, "atr_mult": atr},
               "period": period, "metrics": metrics},
              open(os.path.join(OUT, f"{key}.json"), "w"), indent=2)
    state["runs"][key] = {"params": {"min_score": ms, "adx_trend": adx, "atr_mult": atr},
                          "period": period, "metrics": metrics, "elapsed_sec": elapsed}
    save_state(state)
    m = metrics
    log.info(f"       Sharpe={m['sharpe']}  Sortino={m['sortino']}  CAGR={m['cagr']}%  "
             f"MaxDD={m['max_dd']}%  WR={m['win_rate']}%  orders={m['total_orders']}  ({elapsed}s)")
    return metrics

# ── Main ────────────────────────────────────────────────────────────────────────

def main():
    smoke = "--smoke" in sys.argv
    uid, tok = get_credentials()
    template = open(ALGO_TEMPLATE, encoding="utf-8").read()
    pid = get_or_create_project(PROJECT_NAME, uid, tok)
    state = load_state()
    log.info(f"== QC SWING SWEEP ==  project={PROJECT_NAME} pid={pid}  smoke={smoke}")

    if smoke:
        do_run(pid, template, 7.5, 25, 2.0, "full", FULL_START, FULL_END, uid, tok, state)
        log.info("smoke done")
        return

    # ── Phase A: full grid ──────────────────────────────────────────────────────
    grid = [(ms, adx, atr) for ms in MIN_SCORE_GRID
            for adx in ADX_TREND_GRID for atr in ATR_MULT_GRID]
    log.info(f"PHASE A: {len(grid)} full-period combos")
    phase_a = []
    for i, (ms, adx, atr) in enumerate(grid):
        log.info(f"[A {i+1}/{len(grid)}] ms={ms} adx={adx} atr={atr}")
        try:
            m = do_run(pid, template, ms, adx, atr, "full", FULL_START, FULL_END, uid, tok, state)
            phase_a.append({"min_score": ms, "adx_trend": adx, "atr_mult": atr, "metrics": m})
        except Exception as e:
            log.error(f"  FAIL {ms}/{adx}/{atr}: {e}")
            phase_a.append({"min_score": ms, "adx_trend": adx, "atr_mult": atr,
                            "metrics": None, "error": str(e)})

    ranked = sorted([r for r in phase_a if r["metrics"] and r["metrics"]["sharpe"] is not None],
                    key=lambda r: r["metrics"]["sharpe"], reverse=True)
    top = ranked[:TOP_N_FOR_SPLIT]
    log.info(f"PHASE A done. Top {len(top)} by Sharpe: "
             + ", ".join(f"{r['min_score']}/{r['adx_trend']}/{r['atr_mult']}={r['metrics']['sharpe']}"
                         for r in top))

    # ── Phase B: IS/OOS split for top N ──────────────────────────────────────────
    log.info(f"PHASE B: IS/OOS split for top {len(top)}")
    phase_b = []
    for i, r in enumerate(top):
        ms, adx, atr = r["min_score"], r["adx_trend"], r["atr_mult"]
        log.info(f"[B {i+1}/{len(top)}] ms={ms} adx={adx} atr={atr}")
        try:
            mis = do_run(pid, template, ms, adx, atr, "is", IS_START, IS_END, uid, tok, state)
            moos = do_run(pid, template, ms, adx, atr, "oos", OOS_START, OOS_END, uid, tok, state)
            phase_b.append({"min_score": ms, "adx_trend": adx, "atr_mult": atr,
                            "full": r["metrics"], "is": mis, "oos": moos})
        except Exception as e:
            log.error(f"  FAIL split {ms}/{adx}/{atr}: {e}")

    json.dump({"phase_a": phase_a, "phase_b": phase_b},
              open(RESULTS_FILE, "w"), indent=2)
    log.info(f"SWEEP COMPLETE. Results -> {RESULTS_FILE}")

if __name__ == "__main__":
    main()

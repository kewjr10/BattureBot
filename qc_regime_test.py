"""
qc_regime_test.py - Single-shot QC backtest runner for the regime-filter variant.

Uploads the supplied algo file as main.py to QC project 32201421, compiles,
runs a backtest, polls until completion, parses metrics, and writes a JSON
result to bt_results/.

ASCII-only logging. Mirrors the REST API pattern from qc_master_loop.py.
"""

import hashlib, base64, time, json, re, os, sys, argparse, logging
import requests

ROOT          = os.path.dirname(os.path.abspath(__file__))
RESULTS_DIR   = os.path.join(ROOT, "bt_results")
PROJECT_ID    = 32201421
BASE_URL      = "https://www.quantconnect.com/api/v2"
POLL_INTERVAL = 45
START_TIMEOUT_SEC = 180
STUCK_TIMEOUT_SEC = 900

os.makedirs(RESULTS_DIR, exist_ok=True)

try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s  %(message)s",
    handlers=[
        logging.FileHandler(os.path.join(RESULTS_DIR, "regime_test.log"),
                            encoding="utf-8"),
        logging.StreamHandler(sys.stdout),
    ],
)
log = logging.getLogger(__name__)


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
        if not m:
            sys.exit(f"ERROR: {key} not found in config_keyring.py")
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


def upload(pid, algo_file, uid, tok):
    code = open(algo_file, encoding="utf-8").read()
    try:
        api("post", "files/update", uid, tok,
            json={"projectId": pid, "name": "main.py", "content": code})
        log.info(f"  Uploaded {algo_file} as main.py (updated)")
    except Exception:
        api("post", "files/create", uid, tok,
            json={"projectId": pid, "name": "main.py", "content": code})
        log.info(f"  Uploaded {algo_file} as main.py (created)")


def compile_(pid, uid, tok):
    data = api("post", "compile/create", uid, tok, json={"projectId": pid})
    cid  = data.get("compileId")
    if not cid:
        raise RuntimeError(f"No compileId in compile/create response: {data}")
    log.info(f"  compileId={cid}")
    while True:
        r = api("post", "compile/read", uid, tok,
                json={"projectId": pid, "compileId": cid})
        state = r.get("state")
        if state == "BuildSuccess":
            return cid
        if state == "BuildError":
            raise RuntimeError(f"Compile failed: {r.get('logs','')}")
        time.sleep(5)


def start_bt(pid, cid, name, uid, tok):
    data = api("post", "backtests/create", uid, tok,
               json={"projectId": pid, "compileId": cid, "backtestName": name})
    bt  = data.get("backtest") or (data.get("backtests") or [{}])[0] or data
    bid = bt.get("backtestId") or bt.get("id")
    if not bid:
        raise RuntimeError(f"No backtestId: {data}")
    log.info(f"  backtestId={bid}")
    return bid


def cancel_bt(pid, bid, uid, tok):
    for endpoint in ("backtests/delete", "backtests/update"):
        try:
            payload = {"projectId": pid, "backtestId": bid}
            if endpoint == "backtests/update":
                payload["note"] = "cancelled by regime test (stuck)"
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

        if elapsed > START_TIMEOUT_SEC and progress == 0 and not status.strip():
            cancel_bt(pid, bid, uid, tok)
            raise TimeoutError(
                f"backtest {bid} never started "
                f"(status='' progress=0% after {int(elapsed)}s)")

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
        "sharpe":       flt("Sharpe Ratio"),
        "cagr":         pct("Compounding Annual Return"),
        "max_dd":       pct("Drawdown"),
        "win_rate":     pct("Win Rate"),
        "avg_win":      flt("Average Win"),
        "avg_loss":     flt("Average Loss"),
        "pl_ratio":     flt("Profit-Loss Ratio"),
        "total_trades": flt("Total Trades"),
        "overfit":      flt("Probabilistic Sharpe Ratio"),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--algo", required=True,
                    help="path to algo file to upload as main.py")
    ap.add_argument("--label", required=True,
                    help="short label used in backtest name and result filename")
    args = ap.parse_args()

    uid, tok = get_credentials()
    log.info("== Regime filter test ============================================")
    log.info(f"  Project ID: {PROJECT_ID}")
    log.info(f"  Algo file:  {args.algo}")
    log.info(f"  Label:      {args.label}")

    run_name = f"{args.label}_{time.strftime('%Y%m%d_%H%M%S')}"

    upload(PROJECT_ID, args.algo, uid, tok)
    log.info("  Compiling...")
    cid = compile_(PROJECT_ID, uid, tok)
    log.info("  Compiled. Starting backtest...")
    bid = start_bt(PROJECT_ID, cid, run_name, uid, tok)
    log.info(f"  Polling {bid}")
    bt = poll(PROJECT_ID, bid, uid, tok)
    metrics = parse_stats(bt)

    sharpe = metrics.get("sharpe") if metrics.get("sharpe") is not None else -999
    cagr   = metrics.get("cagr",   0) or 0
    dd     = metrics.get("max_dd", 0) or 0
    wr     = metrics.get("win_rate", 0) or 0
    trades = metrics.get("total_trades", 0) or 0
    log.info("")
    log.info("  -- RESULT --")
    log.info(f"  Sharpe : {sharpe}")
    log.info(f"  CAGR   : {cagr}%")
    log.info(f"  MaxDD  : {dd}%")
    log.info(f"  WinRate: {wr}%")
    log.info(f"  Trades : {trades}")
    log.info(f"  Baseline (best_SWING_20260528_100432): Sharpe=0.436 CAGR=7.003% MaxDD=10.6% WR=65%")

    out = {
        "run":          run_name,
        "project_id":   PROJECT_ID,
        "backtest_id":  bid,
        "algo_file":    os.path.basename(args.algo),
        "baseline":     {"sharpe": 0.436, "cagr": 7.003,
                         "max_dd": 10.6, "win_rate": 65.0},
        "metrics":      metrics,
        "raw":          bt,
    }
    out_path = os.path.join(RESULTS_DIR, f"{run_name}.json")
    json.dump(out, open(out_path, "w"), indent=2)
    log.info(f"  Wrote {out_path}")


if __name__ == "__main__":
    main()

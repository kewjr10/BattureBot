"""
qc_diagnose.py — One-off QC API diagnosis.
Writes responses to qc_diagnose_out/*.json so we can inspect them.
"""
import hashlib, base64, time, json, os, re, sys
import requests

ROOT = os.path.dirname(os.path.abspath(__file__))
OUT  = os.path.join(ROOT, "qc_diagnose_out")
os.makedirs(OUT, exist_ok=True)

BASE = "https://www.quantconnect.com/api/v2"

def _hdr(uid, tok):
    ts = str(int(time.time()))
    h  = hashlib.sha256(f"{tok}:{ts}".encode()).hexdigest()
    cred = base64.b64encode(f"{uid}:{h}".encode()).decode()
    return {"Authorization": f"Basic {cred}", "Timestamp": ts}

def creds():
    text = open(os.path.join(ROOT, "config_keyring.py"), encoding="utf-8").read()
    uid = re.search(r'QC_USER_ID\s*=\s*"([^"]+)"', text).group(1)
    tok = re.search(r'QC_API_TOKEN\s*=\s*"([^"]+)"', text).group(1)
    return uid, tok

def call(method, endpoint, uid, tok, payload=None, label=None):
    url = f"{BASE}/{endpoint}"
    hdr = _hdr(uid, tok)
    if method == "get":
        r = requests.get(url, headers=hdr)
    else:
        r = requests.post(url, headers=hdr, json=payload or {})
    out = {
        "endpoint": endpoint,
        "payload": payload,
        "status_code": r.status_code,
        "headers_in": {k: v for k, v in r.headers.items() if k.lower() in ("content-type",)},
    }
    try:
        out["json"] = r.json()
    except Exception:
        out["text"] = r.text[:2000]
    name = label or endpoint.replace("/", "_")
    with open(os.path.join(OUT, f"{name}.json"), "w") as f:
        json.dump(out, f, indent=2, default=str)
    return out

def main():
    uid, tok = creds()
    print("Loaded creds.")

    # 1. Authenticate
    print("\n[1] /authenticate")
    a = call("post", "authenticate", uid, tok, {}, "01_authenticate")
    print(f"  status={a['status_code']}  success={a.get('json',{}).get('success')}")
    print(f"  keys: {list(a.get('json',{}).keys())}")

    # 2. List projects
    print("\n[2] /projects/read")
    p = call("post", "projects/read", uid, tok, {}, "02_projects_read")
    print(f"  status={p['status_code']}  success={p.get('json',{}).get('success')}")
    projects = p.get("json", {}).get("projects", [])
    print(f"  {len(projects)} projects:")
    for proj in projects[:30]:
        print(f"    id={proj.get('projectId'):>10}  name={proj.get('name')!r}  lang={proj.get('language')}")

    # Find BattureSwing
    swing = next((x for x in projects if x.get("name") == "BattureSwing"), None)
    if not swing:
        print("  !! BattureSwing project NOT found")
        return
    pid = swing["projectId"]
    print(f"\n  BattureSwing projectId = {pid}")

    # 3. List backtests for the project
    print("\n[3] /backtests/list")
    bl = call("post", "backtests/list", uid, tok, {"projectId": pid}, "03_backtests_list")
    print(f"  status={bl['status_code']}  success={bl.get('json',{}).get('success')}")
    bts = bl.get("json", {}).get("backtests", [])
    print(f"  {len(bts)} backtests on project {pid}")
    for bt in bts[:15]:
        print(f"    id={bt.get('backtestId')}  name={bt.get('name')!r}  "
              f"completed={bt.get('completed')}  progress={bt.get('progress')}  "
              f"status={bt.get('status')!r}  error={bt.get('error')!r}")

    # 4. Read specific backtests mentioned in state file history hint
    target_ids = ["eac7233e97560a02ec6a2478646de931", "efde28b37dcc3578369c3810289da64f"]
    for i, bid in enumerate(target_ids, start=1):
        print(f"\n[4.{i}] /backtests/read  id={bid}")
        rd = call("post", "backtests/read", uid, tok,
                  {"projectId": pid, "backtestId": bid}, f"04_backtests_read_{bid[:10]}")
        j = rd.get("json", {})
        print(f"  status={rd['status_code']}  success={j.get('success')}")
        print(f"  top-level keys: {list(j.keys())}")
        # Check both possible shapes
        if "backtest" in j:
            bt = j["backtest"]
            print(f"  >> SINGULAR 'backtest' key present")
            print(f"     progress={bt.get('progress')}  status={bt.get('status')!r}  "
                  f"completed={bt.get('completed')}  error={bt.get('error')!r}")
        if "backtests" in j:
            print(f"  >> PLURAL 'backtests' key present  (count={len(j['backtests'])})")
        # Also report what the buggy code would see:
        bts_field = j.get("backtests")
        if bts_field:
            shim_bt = bts_field[0]
        else:
            shim_bt = j
        print(f"  WHAT BUGGY CODE READS: progress={shim_bt.get('progress')}  "
              f"status={shim_bt.get('status')!r}")

if __name__ == "__main__":
    main()

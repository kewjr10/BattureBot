"""
BattureBot widget daemon — runs silently in background, refreshes every 10s.
Started once at login via Task Scheduler. Uses pythonw.exe so no console window.
"""
import sys
import time
import os

# Find fetch_dashboard_data.py alongside this file
_HERE = os.path.dirname(os.path.abspath(__file__))
_FETCH = os.path.join(_HERE, "fetch_dashboard_data.py")

# Run the fetch module directly in-process (no subprocess overhead)
import importlib.util

def load_fetch():
    spec = importlib.util.spec_from_file_location("fetch_dashboard_data", _FETCH)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod

def run():
    # Load the fetch module once
    fetch = load_fetch()
    while True:
        try:
            payload = fetch.build_payload()
            fetch.write_outputs(payload)
        except Exception as e:
            # Log silently to a file, never crash
            try:
                log = os.path.join(_HERE, "widget_daemon.log")
                with open(log, "a") as f:
                    f.write("{} ERROR: {}\n".format(
                        __import__("datetime").datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                        e))
            except Exception:
                pass
        time.sleep(5)

if __name__ == "__main__":
    run()

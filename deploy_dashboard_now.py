"""
deploy_dashboard_now.py — one-shot deploy helper.
Copies dashboard/fetch_dashboard_data.py to the live Rainmeter Skins folder
and immediately runs it to refresh BattureData.inc.

Run via:  python deploy_dashboard_now.py
Or via task scheduler for automated deployment.
"""
import os
import shutil
import subprocess
import sys

SRC = r"C:\Users\kewjr\BattureBot\dashboard\fetch_dashboard_data.py"
DST = r"C:\Users\kewjr\OneDrive\Documents\Rainmeter\Skins\BattureBot\fetch_dashboard_data.py"
PYTHON = r"C:\Users\kewjr\AppData\Local\Programs\Python\Python313\python.exe"
REPO_ROOT = r"C:\Users\kewjr\BattureBot"

def main():
    # 1. Copy updated source to Rainmeter Skins
    if not os.path.exists(os.path.dirname(DST)):
        print(f"SKIP: Rainmeter skins dir not found: {os.path.dirname(DST)}")
        sys.exit(0)
    shutil.copy2(SRC, DST)
    print(f"Copied {SRC} -> {DST}")

    # 2. Run the dashboard fetcher to refresh BattureData.inc
    result = subprocess.run(
        [PYTHON, DST],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
    )
    if result.returncode != 0:
        print(f"FAILED: {result.stderr}")
        sys.exit(result.returncode)
    print("BattureData.inc refreshed OK.")
    print(result.stdout[:500] if result.stdout else "(no stdout)")

if __name__ == "__main__":
    main()

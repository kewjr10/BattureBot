#!/bin/bash
# Run this from your WSL terminal:
#   bash /mnt/c/Users/kewjr/BattureBot/run_in_wsl.sh
# Results written to: /mnt/c/Users/kewjr/BattureBot/smart_resume_setup.txt

OUT="/mnt/c/Users/kewjr/BattureBot/smart_resume_setup.txt"
echo "=== smart_resume setup $(date) ===" | tee "$OUT"

# Step 1: clone and install
echo "" | tee -a "$OUT"
echo "--- Step 1: clone + install ---" | tee -a "$OUT"
cd /tmp
rm -rf smart_resume
git clone https://github.com/karthiknitt/smart_resume.git 2>&1 | tee -a "$OUT"
cd smart_resume
printf 'y\n\n' | ./install.sh 2>&1 | tee -a "$OUT"
echo "install exit: $?" | tee -a "$OUT"

# Step 2: configure wrapper
echo "" | tee -a "$OUT"
echo "--- Step 2: configure wrapper ---" | tee -a "$OUT"
WRAPPER="$HOME/.claude/claude-smart-resume-wsl.sh"
if [ -f "$WRAPPER" ]; then
  sed -i 's|WIN_USER=.*|WIN_USER="kewjr"|' "$WRAPPER"
  sed -i 's|CLAUDE_BIN=.*|CLAUDE_BIN="/mnt/c/Users/kewjr/.local/bin/claude.exe"|' "$WRAPPER"
  sed -i 's|PROJECTS_DIR=.*|PROJECTS_DIR="/mnt/c/Users/kewjr/AppData/Roaming/Claude/projects"|' "$WRAPPER"
  chmod +x "$WRAPPER"
  echo "WRAPPER_CONFIGURED: $WRAPPER" | tee -a "$OUT"
else
  echo "NO_WRAPPER_FOUND at $WRAPPER" | tee -a "$OUT"
  echo "Files in ~/.claude/:" | tee -a "$OUT"
  ls -la ~/.claude/ 2>/dev/null | tee -a "$OUT"
fi

# Step 3: verify
echo "" | tee -a "$OUT"
echo "--- Step 3: verify ---" | tee -a "$OUT"
if [ -f "$WRAPPER" ]; then
  echo "Wrapper path: $WRAPPER" | tee -a "$OUT"
  grep -E 'WIN_USER|CLAUDE_BIN|PROJECTS_DIR' "$WRAPPER" | tee -a "$OUT"
  echo "" | tee -a "$OUT"
  echo "LAUNCH COMMAND: wsl -- $WRAPPER" | tee -a "$OUT"
  echo "STATUS: SUCCESS" | tee -a "$OUT"
else
  echo "STATUS: FAILED - wrapper not found after install" | tee -a "$OUT"
fi

echo "" | tee -a "$OUT"
echo "=== Done $(date) ===" | tee -a "$OUT"
echo ""
echo "Results saved to: $OUT"

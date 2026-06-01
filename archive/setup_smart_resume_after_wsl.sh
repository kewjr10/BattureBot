#!/usr/bin/env bash
# Run this AFTER WSL is installed and rebooted:
#   wsl -- bash /mnt/c/Users/kewjr/BattureBot/setup_smart_resume_after_wsl.sh

set -e

echo "=== smart_resume WSL setup ==="

# Clone smart_resume
cd /tmp
if [ -d smart_resume ]; then rm -rf smart_resume; fi
git clone https://github.com/karthiknitt/smart_resume.git
cd smart_resume

# Run installer with defaults (add alias = yes, buffer = 60s)
printf "y\n60\n" | ./install.sh || {
  # If install.sh isn't interactive, just run it directly
  ./install.sh
}

echo "smart_resume installed."

# Configure for Windows Claude Code (Option B)
WRAPPER="$HOME/.claude/claude-smart-resume-wsl.sh"
if [ -f "$WRAPPER" ]; then
  echo "Configuring WSL wrapper at $WRAPPER ..."

  # Patch WIN_USER
  sed -i 's/^WIN_USER=.*/WIN_USER=kewjr/' "$WRAPPER"

  # Patch CLAUDE_BIN — Windows path as WSL sees it
  CLAUDE_WIN_PATH="/mnt/c/Users/kewjr/.local/bin/claude.exe"
  sed -i "s|^CLAUDE_BIN=.*|CLAUDE_BIN=\"$CLAUDE_WIN_PATH\"|" "$WRAPPER"

  # Patch PROJECTS_DIR
  PROJECTS_DIR="/mnt/c/Users/kewjr/AppData/Roaming/Claude/projects"
  sed -i "s|^PROJECTS_DIR=.*|PROJECTS_DIR=\"$PROJECTS_DIR\"|" "$WRAPPER"

  chmod +x "$WRAPPER"
  echo "Wrapper configured."
else
  echo "WARNING: $WRAPPER not found. Installer may use a different path."
  echo "Files in ~/.claude/:"
  ls -la ~/.claude/ 2>/dev/null || echo "(none)"
fi

# Ensure alias is in ~/.bashrc
if ! grep -q "smart.resume" ~/.bashrc 2>/dev/null; then
  echo "alias claude-smart='~/.claude/claude-smart-resume-wsl.sh'" >> ~/.bashrc
  echo "Alias 'claude-smart' added to ~/.bashrc"
fi

echo ""
echo "=== Setup complete ==="
echo "Usage: wsl -- ~/.claude/claude-smart-resume-wsl.sh"
echo "Or use the alias: wsl -e bash -ic 'claude-smart'"
echo ""
echo "To verify config:"
echo "  wsl -- cat ~/.claude/claude-smart-resume-wsl.sh | head -20"

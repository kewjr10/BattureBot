$outFile = "C:\Users\kewjr\BattureBot\smart_resume_install_log.txt"
"=== START $(Get-Date) ===" | Out-File $outFile -Encoding utf8

# Step 1: verify WSL
"--- WSL echo test ---" | Out-File $outFile -Append -Encoding utf8
$r = wsl -- bash -c "echo WSL_READY"
$r | Out-File $outFile -Append -Encoding utf8
"exit: $LASTEXITCODE" | Out-File $outFile -Append -Encoding utf8

# Step 2: clone and install
"--- git clone + install ---" | Out-File $outFile -Append -Encoding utf8
$r2 = wsl -- bash -c "cd /tmp && rm -rf smart_resume && git clone https://github.com/karthiknitt/smart_resume.git 2>&1 && cd smart_resume && printf 'y\n\n' | ./install.sh 2>&1"
$r2 | Out-File $outFile -Append -Encoding utf8
"exit: $LASTEXITCODE" | Out-File $outFile -Append -Encoding utf8

# Step 3: configure wrapper
"--- configure wrapper ---" | Out-File $outFile -Append -Encoding utf8
$r3 = wsl -- bash -c "sed -i 's|WIN_USER=.*|WIN_USER=`"kewjr`"|; s|CLAUDE_BIN=.*|CLAUDE_BIN=`"/mnt/c/Users/kewjr/.local/bin/claude.exe`"|; s|PROJECTS_DIR=.*|PROJECTS_DIR=`"/mnt/c/Users/kewjr/AppData/Roaming/Claude/projects`"|' ~/.claude/claude-smart-resume-wsl.sh 2>&1 || echo NO_WRAPPER_FOUND"
$r3 | Out-File $outFile -Append -Encoding utf8
"exit: $LASTEXITCODE" | Out-File $outFile -Append -Encoding utf8

# Step 4: verify
"--- verify wrapper ---" | Out-File $outFile -Append -Encoding utf8
$r4 = wsl -- bash -c "ls ~/.claude/claude-smart-resume-wsl.sh 2>&1 && grep -E 'WIN_USER|CLAUDE_BIN|PROJECTS_DIR' ~/.claude/claude-smart-resume-wsl.sh 2>&1 | head -5"
$r4 | Out-File $outFile -Append -Encoding utf8
"exit: $LASTEXITCODE" | Out-File $outFile -Append -Encoding utf8

"=== END $(Get-Date) ===" | Out-File $outFile -Append -Encoding utf8
Write-Output "Script complete. Log at $outFile"

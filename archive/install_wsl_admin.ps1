# Run this script as Administrator to install WSL + Ubuntu
# Right-click PowerShell -> Run as Administrator, then: .\install_wsl_admin.ps1

$ErrorActionPreference = "Stop"

Write-Host "Installing WSL and Ubuntu..." -ForegroundColor Cyan

# Enable WSL and Virtual Machine Platform features
Enable-WindowsOptionalFeature -Online -FeatureName Microsoft-Windows-Subsystem-Linux -NoRestart -All
Enable-WindowsOptionalFeature -Online -FeatureName VirtualMachinePlatform -NoRestart -All

Write-Host "Windows features enabled." -ForegroundColor Green
Write-Host "Setting WSL 2 as default..." -ForegroundColor Cyan

# Update WSL to get WSL2 kernel
wsl --update

# Set WSL 2 as default
wsl --set-default-version 2

Write-Host "Installing Ubuntu..." -ForegroundColor Cyan
wsl --install --distribution Ubuntu --no-launch

Write-Host @"

===========================================================
WSL + Ubuntu installation complete.

NEXT STEPS:
1. REBOOT your machine now
2. After reboot, open a terminal and run:
     wsl
   (Ubuntu will finish first-time setup, set a username/password)
3. Then run the post-install setup:
     wsl -- bash /mnt/c/Users/kewjr/BattureBot/setup_smart_resume_after_wsl.sh
===========================================================
"@ -ForegroundColor Yellow

$reboot = Read-Host "Reboot now? (y/n)"
if ($reboot -eq 'y') { Restart-Computer -Force }

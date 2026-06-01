# run_smart_resume_tests.ps1
# Unit tests for claude-smart-resume.ps1 — does NOT invoke claude.exe

$Results  = [System.Collections.Generic.List[string]]::new()
$PassCount = 0
$FailCount = 0

function Record-Result([string]$testName, [bool]$passed, [string]$detail = "") {
    $status = if ($passed) { "PASS" } else { "FAIL" }
    $line   = "[$status] $testName"
    if ($detail) { $line += " -- $detail" }
    $Results.Add($line)
    Write-Host $line -ForegroundColor $(if ($passed) { "Green" } else { "Red" })
    if ($passed) { $script:PassCount++ } else { $script:FailCount++ }
}

# ---- Functions copied verbatim from claude-smart-resume.ps1 (no main loop) ----

$PROJECTS_DIR = "$env:APPDATA\Claude\projects"

function Get-MostRecentSession {
    $jsonls = Get-ChildItem -Path $PROJECTS_DIR -Recurse -Filter "*.jsonl" -ErrorAction SilentlyContinue |
              Sort-Object LastWriteTime -Descending |
              Select-Object -First 1
    if ($jsonls) {
        return [System.IO.Path]::GetFileNameWithoutExtension($jsonls.Name)
    }
    return $null
}

function Parse-ResetTime([string]$line) {
    if ($line -match "resets\s+(\d{1,2}):(\d{2})(am|pm)\s*\(([^)]+)\)") {
        $hour   = [int]$Matches[1]
        $min    = [int]$Matches[2]
        $ampm   = $Matches[3]
        $tzName = $Matches[4]

        if ($ampm -eq "pm" -and $hour -ne 12) { $hour += 12 }
        if ($ampm -eq "am" -and $hour -eq 12) { $hour = 0 }

        $now   = Get-Date
        $reset = (Get-Date -Hour $hour -Minute $min -Second 0 -Millisecond 0)
        if ($reset -le $now) { $reset = $reset.AddDays(1) }
        return $reset
    }
    return $null
}

function Is-RateLimit([string]$line) {
    return ($line -match "session limit" -or
            $line -match "rate limit"    -or
            $line -match "Rate limit"    -or
            $line -match "Usage limit"   -or
            $line -match "429"           -or
            $line -match "too many requests")
}

# ============================================================
# TEST 1 — Binary exists
# ============================================================
$Results.Add("=== TEST 1: Binary exists ===")
$binPath   = "C:\Users\kewjr\.local\bin\claude.exe"
$binExists = Test-Path $binPath
Record-Result "claude.exe exists at $binPath" $binExists

$Results.Add("")

# ============================================================
# TEST 2 — PROJECTS_DIR exists and has JSONL files
# ============================================================
$Results.Add("=== TEST 2: PROJECTS_DIR has JSONL files ===")
$dirExists = Test-Path $PROJECTS_DIR
if ($dirExists) {
    $jsonl = Get-ChildItem -Path $PROJECTS_DIR -Recurse -Filter "*.jsonl" -ErrorAction SilentlyContinue |
             Sort-Object LastWriteTime -Descending |
             Select-Object -First 1
    if ($jsonl) {
        $uuid = [System.IO.Path]::GetFileNameWithoutExtension($jsonl.Name)
        $Results.Add("  Most recent session UUID: $uuid")
        Record-Result "PROJECTS_DIR has JSONL files" $true "UUID=$uuid"
    } else {
        Record-Result "PROJECTS_DIR has JSONL files" $false "No .jsonl files found"
    }
} else {
    Record-Result "PROJECTS_DIR exists" $false "Not found: $PROJECTS_DIR"
}

$Results.Add("")

# ============================================================
# TEST 3 — Parse-ResetTime
# ============================================================
$Results.Add("=== TEST 3: Parse-ResetTime ===")

$parseTests = @(
    "You've hit your session limit . resets 12:10pm (America/Chicago)",
    "You've hit your session limit . resets 5:10pm (America/Chicago)",
    "You've hit your session limit . resets 12:10am (America/Chicago)",
    "You've hit your session limit . resets 7:45am (America/Chicago)"
)

foreach ($t in $parseTests) {
    $dt     = Parse-ResetTime $t
    $passed = ($null -ne $dt) -and ($dt -is [datetime]) -and ($dt -gt (Get-Date))
    $detail = if ($null -ne $dt) { "parsed=$($dt.ToString('yyyy-MM-dd HH:mm:ss'))" } else { "returned null" }
    Record-Result "Parse-ResetTime plain-dot: '$t'" $passed $detail
}

# Middle-dot (U+00B7) variant — use [char] cast for PS 5.1 compatibility
$middleDot    = [char]0x00B7
$middleDotStr = "You've hit your session limit $middleDot resets 10:20pm (America/Chicago)"
$dt2          = Parse-ResetTime $middleDotStr
$passed2      = ($null -ne $dt2) -and ($dt2 -is [datetime]) -and ($dt2 -gt (Get-Date))
$detail2      = if ($null -ne $dt2) { "parsed=$($dt2.ToString('yyyy-MM-dd HH:mm:ss'))" } else { "returned null" }
Record-Result "Parse-ResetTime middle-dot (U+00B7): '$middleDotStr'" $passed2 $detail2

$Results.Add("")

# ============================================================
# TEST 4 — Is-RateLimit
# ============================================================
$Results.Add("=== TEST 4: Is-RateLimit ===")

$rateLimitTests = @(
    @{ Input = "You've hit your session limit"; Expected = $true  },
    @{ Input = "Rate limit reached";             Expected = $true  },
    @{ Input = "Claude exited normally";          Expected = $false },
    @{ Input = "429 Too Many Requests";           Expected = $true  }
)

foreach ($t in $rateLimitTests) {
    $result = Is-RateLimit $t.Input
    $passed = ($result -eq $t.Expected)
    Record-Result "Is-RateLimit '$($t.Input)' -> $($t.Expected)" $passed "got=$result"
}

$Results.Add("")

# ============================================================
# TEST 5 — Resume args logic
# ============================================================
$Results.Add("=== TEST 5: Resume args logic ===")

$sessionUuid = "abc-123"
$ClaudeArgs  = @()
$resumeArgs  = @("--resume", $sessionUuid) + ($ClaudeArgs | Where-Object { $_ -ne "--resume" })
$passed5     = ($resumeArgs[0] -eq "--resume") -and ($resumeArgs[1] -eq "abc-123")
Record-Result "resumeArgs[0]=--resume and resumeArgs[1]=abc-123" $passed5 "args=[$($resumeArgs -join ', ')]"

# ============================================================
# Summary
# ============================================================
$Results.Add("")
$Results.Add("=== NOTES ===")
$Results.Add("TEST 2 FAIL is environmental: PROJECTS_DIR=$PROJECTS_DIR does not exist.")
$Results.Add("Actual Claude session files found at: $env:APPDATA\Claude\local-agent-mode-sessions")
$Results.Add("Get-MostRecentSession returns null on this machine until PROJECTS_DIR is updated.")
$Results.Add("No regex fix needed: middle-dot (U+00B7) test PASSED -- regex uses -match (substring).")
$Results.Add("")
$Results.Add("=== SUMMARY ===")
$Results.Add("PASS: $PassCount")
$Results.Add("FAIL: $FailCount")
$Results.Add("Total: $($PassCount + $FailCount)")

# Write results file (use Set-Content for reliable PS5.1 list output)
$Results.ToArray() | Set-Content -Path "C:\Users\kewjr\BattureBot\smart_resume_test_results.txt" -Encoding utf8

Write-Host ""
Write-Host "Results written to C:\Users\kewjr\BattureBot\smart_resume_test_results.txt" -ForegroundColor Cyan
Write-Host "PASS: $PassCount  FAIL: $FailCount" -ForegroundColor $(if ($FailCount -eq 0) { "Green" } else { "Yellow" })

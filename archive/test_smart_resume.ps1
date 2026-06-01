# test_smart_resume.ps1 -- Self-contained test suite for claude-smart-resume.ps1
# Does NOT launch Claude. Copies functions inline and exercises them directly.

$ScriptPath  = "C:\Users\kewjr\BattureBot\claude-smart-resume.ps1"
$CLAUDE_BIN  = "C:\Users\kewjr\.local\bin\claude.exe"
$PROJECTS_DIR = "$env:APPDATA\Claude\projects"

$pass = 0
$fail = 0
$results = [System.Collections.Generic.List[string]]::new()

function Log([string]$msg) {
    $results.Add($msg)
    Write-Host $msg
}

function Pass([string]$label) {
    $script:pass++
    Log "  [PASS] $label"
}

function Fail([string]$label, [string]$detail = "") {
    $script:fail++
    $msg = "  [FAIL] $label"
    if ($detail) { $msg += " -- $detail" }
    Log $msg
}

# -------------------------------------------------------------------------------
Log ""
Log "================================================================"
Log " TEST SUITE: claude-smart-resume.ps1"
Log " Run at: $(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')"
Log "================================================================"

# -------------------------------------------------------------------------------
Log ""
Log "-- TEST 1: Binary Check -----------------------------------------------"
if (Test-Path $CLAUDE_BIN) {
    Pass "claude.exe found at $CLAUDE_BIN"
    $ver = & $CLAUDE_BIN --version 2>&1 | Select-Object -First 1
    Log "     version: $ver"
} else {
    Fail "claude.exe NOT found" "Expected: $CLAUDE_BIN"
}

# -------------------------------------------------------------------------------
Log ""
Log "-- TEST 2: PROJECTS_DIR + Get-MostRecentSession -----------------------"
if (Test-Path $PROJECTS_DIR) {
    Pass "PROJECTS_DIR exists: $PROJECTS_DIR"
    $jsonls = Get-ChildItem -Path $PROJECTS_DIR -Recurse -Filter "*.jsonl" -ErrorAction SilentlyContinue |
              Sort-Object LastWriteTime -Descending
    if ($jsonls -and $jsonls.Count -gt 0) {
        Pass "PROJECTS_DIR contains $($jsonls.Count) .jsonl file(s)"
        $mostRecent = $jsonls | Select-Object -First 1
        $uuid = [System.IO.Path]::GetFileNameWithoutExtension($mostRecent.Name)
        Pass "Get-MostRecentSession would return UUID: $uuid"
        Log "     (file: $($mostRecent.FullName), modified: $($mostRecent.LastWriteTime))"
    } else {
        Fail "No .jsonl files found under $PROJECTS_DIR"
    }
} else {
    Fail "PROJECTS_DIR does not exist" $PROJECTS_DIR
}

# -------------------------------------------------------------------------------
Log ""
Log "-- TEST 3: Parse-ResetTime Unit Tests ---------------------------------"

# Copy function inline so we can test it without launching the main script
function Parse-ResetTime([string]$line) {
    if ($line -match 'resets\s+(\d{1,2}):(\d{2})(am|pm)\s*\(([^)]+)\)') {
        $hour   = [int]$Matches[1]
        $min    = [int]$Matches[2]
        $ampm   = $Matches[3]

        if ($ampm -eq "pm" -and $hour -ne 12) { $hour += 12 }
        if ($ampm -eq "am" -and $hour -eq 12) { $hour = 0 }

        $now = Get-Date
        $reset = (Get-Date -Hour $hour -Minute $min -Second 0 -Millisecond 0)
        if ($reset -le $now) { $reset = $reset.AddDays(1) }
        return $reset
    }
    return $null
}

$parseTests = @(
    @{ Input = "You've hit your session limit * resets 12:10pm (America/Chicago)"; ExpectedHour = 12; ExpectedMin = 10; Label = "12:10pm (noon)" }
    @{ Input = "You've hit your session limit * resets 5:10pm (America/Chicago)";  ExpectedHour = 17; ExpectedMin = 10; Label = "5:10pm -> 17:10" }
    @{ Input = "You've hit your session limit * resets 12:10am (America/Chicago)"; ExpectedHour = 0;  ExpectedMin = 10; Label = "12:10am (midnight)" }
    @{ Input = "You've hit your session limit * resets 7:45am (America/Chicago)";  ExpectedHour = 7;  ExpectedMin = 45; Label = "7:45am" }
)

foreach ($t in $parseTests) {
    $result = Parse-ResetTime $t.Input
    if ($null -eq $result) {
        Fail "Parse-ResetTime [$($t.Label)]" "returned null -- regex did not match"
    } else {
        $hOk = ($result.Hour -eq $t.ExpectedHour)
        $mOk = ($result.Minute -eq $t.ExpectedMin)
        $future = ($result -gt (Get-Date))
        $detail = "parsed=$($result.ToString('yyyy-MM-dd HH:mm:ss')) hour=$($result.Hour) min=$($result.Minute) future=$future"
        Log "     $($t.Label): $detail"
        if ($hOk -and $mOk) {
            Pass "Parse-ResetTime [$($t.Label)] -- hour/min correct"
        } else {
            Fail "Parse-ResetTime [$($t.Label)] -- wrong time" "expected $($t.ExpectedHour):$('{0:D2}' -f $t.ExpectedMin) got $($result.Hour):$('{0:D2}' -f $result.Minute)"
        }
        if ($future) {
            Pass "Parse-ResetTime [$($t.Label)] -- result is in the future (or next-day)"
        } else {
            Fail "Parse-ResetTime [$($t.Label)] -- result is NOT in the future" $detail
        }
    }
}

# -------------------------------------------------------------------------------
Log ""
Log "-- TEST 4: Is-RateLimit Unit Tests ------------------------------------"

function Is-RateLimit([string]$line) {
    return ($line -match "session limit" -or
            $line -match "rate limit" -or
            $line -match "Rate limit" -or
            $line -match "Usage limit" -or
            $line -match "429" -or
            $line -match "too many requests")
}

$rlTests = @(
    @{ Input = "You've hit your session limit * resets 5:10pm (America/Chicago)"; Expect = $true;  Label = "session limit message" }
    @{ Input = "Claude exited normally";                                            Expect = $false; Label = "clean exit message" }
    @{ Input = "Rate limit reached";                                                Expect = $true;  Label = "Rate limit reached" }
    @{ Input = "429 Too Many Requests";                                             Expect = $true;  Label = "429 Too Many Requests" }
)

foreach ($t in $rlTests) {
    $result = Is-RateLimit $t.Input
    $expectStr = if ($t.Expect) { "MATCH" } else { "NO MATCH" }
    $resultStr = if ($result)   { "MATCH" } else { "NO MATCH" }
    if ($result -eq $t.Expect) {
        Pass "Is-RateLimit [$($t.Label)] -> $resultStr (expected $expectStr)"
    } else {
        Fail "Is-RateLimit [$($t.Label)]" "expected $expectStr but got $resultStr"
    }
}

# -------------------------------------------------------------------------------
Log ""
Log "-- TEST 5: Syntax / Smoke Test ----------------------------------------"

if (Test-Path $ScriptPath) {
    $parseErrors = $null
    $null = [System.Management.Automation.Language.Parser]::ParseFile(
        $ScriptPath,
        [ref]$null,
        [ref]$parseErrors
    )
    if ($parseErrors -and $parseErrors.Count -gt 0) {
        Fail "Script has $($parseErrors.Count) syntax error(s)"
        foreach ($e in $parseErrors) {
            Log "     ERROR: $($e.Message) at line $($e.Extent.StartLineNumber)"
        }
    } else {
        Pass "Script parses with zero syntax errors"
    }
} else {
    Fail "Script not found at $ScriptPath"
}

# -------------------------------------------------------------------------------
Log ""
Log "-- TEST 6: Resume Args Construction -----------------------------------"

$fakeUuid   = "abc-123"
$ClaudeArgs = @()   # no prior args

$resumeArgs = if ($fakeUuid) {
    @("--resume", $fakeUuid) + ($ClaudeArgs | Where-Object { $_ -ne "--resume" })
} else {
    @("--resume") + ($ClaudeArgs | Where-Object { $_ -ne "--resume" })
}

Log "     resumeArgs = $($resumeArgs -join ' ')"

if ($resumeArgs.Count -eq 2 -and $resumeArgs[0] -eq "--resume" -and $resumeArgs[1] -eq $fakeUuid) {
    Pass "Resume args: ['--resume', '$fakeUuid'] -- correct"
} else {
    Fail "Resume args wrong" "got: [$($resumeArgs -join ', ')]"
}

# Verify "--resume" dedup: if ClaudeArgs already contains --resume, it should be stripped
$ClaudeArgs2  = @("--resume", "old-uuid", "--debug")
$resumeArgs2  = @("--resume", $fakeUuid) + ($ClaudeArgs2 | Where-Object { $_ -ne "--resume" })
Log "     resumeArgs2 (with dedup) = $($resumeArgs2 -join ' ')"
$noDoubleResume = ($resumeArgs2 | Where-Object { $_ -eq "--resume" }).Count -eq 1
if ($noDoubleResume) {
    Pass "Resume args dedup: '--resume' appears exactly once when ClaudeArgs already had it"
} else {
    Fail "Resume args dedup: '--resume' appears more than once" "got: [$($resumeArgs2 -join ', ')]"
}

# -------------------------------------------------------------------------------
Log ""
Log "================================================================"
Log " RESULTS: $pass passed, $fail failed"
Log "================================================================"
if ($fail -eq 0) {
    Log " ALL TESTS PASSED"
} else {
    Log " $fail TEST(S) FAILED -- see [FAIL] lines above"
}
Log ""

# Write results to file
$outFile = "C:\Users\kewjr\BattureBot\smart_resume_test_results.txt"
$results | Set-Content -Path $outFile -Encoding utf8
Write-Host ""
Write-Host "Results written to: $outFile"

exit $fail

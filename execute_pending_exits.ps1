# =============================================================================
# Autonomous Alpaca paper EXIT/HEDGE executor for BOTH equities AND OCC options.
#
# 2026-06-03 (coordinator-directed): OCC option symbols are no longer skipped.
# They flow through the SAME escalation state machine as equities (limit ->
# more-aggressive limit -> market), with two class-aware seams:
#   * Get-Quote dispatches OCC symbols to the options NBBO endpoint
#     (/v1beta1/options/quotes/latest); equities keep the stocks endpoint.
#     Both return .ap/.bp, so Limit-Reference / Cover-Notional-At-Worst work
#     unchanged.
#   * Submit-LimitDay / Submit-MarketDay omit the equities-only extended_hours
#     field for OCC symbols (options orders reject it).
# Long options close via sell-to-close (closingSide=sell, no BP needed); short
# options close via buy-to-close through the existing BP-aware path. The market
# fallback after retries guarantees the exit completes even on a wide spread.
#
# position_monitor.py still owns options *risk monitoring* and the $0.01 GTC
# worthless-option sweep; this executor owns turning a queued EXIT/HEDGE signal
# (equity or option) into a fill.
# =============================================================================

<#
.SYNOPSIS
    Autonomous Alpaca paper exit/hedge executor.

.DESCRIPTION
    Polls data/pending_exits.json (produced by position_monitor.py) and
    executes each queued EXIT or HEDGE signal against the Alpaca paper API.
    Designed to run every 5 minutes during market hours via Windows Task
    Scheduler (see execute_exits_schedule.xml). End-to-end autonomous --
    no human intervention required between signal and fill.

    Per-entry flow (EXIT):
      1. Cancel any open broker orders for the symbol (frees held qty).
      2. If broker reports no matching position, mark COMPLETED_NO_POSITION
         and remove from queue.
      3. Check BP. For short covers, if projected cover-cost > BP, close
         the largest OTHER short first using the same escalation path.
      4. Submit DAY LIMIT at ref * 1.003 (buy-to-cover) / ref * 0.997 (sell).
      5. On the next tick (~5 min), if the order has been open >= 3 min,
         cancel and re-submit at the more aggressive 1.006 / 0.994.
      6. On the next tick after the retry, if still open >= 3 min, cancel
         and submit a MARKET DAY order as last resort.
      7. On terminal outcome (filled, rejected, no-position), remove the
         entry from pending_exits.json.

    Per-entry flow (HEDGE):
      a. Currently the options broker integration is not wired into the PS
         executor; the autonomous fallback is to reduce the position by 50%
         using the same EXIT escalation path. This matches the schema doc
         contract for the "options unavailable" branch and is safe in paper.
         The 50% reduction is signaled with reason=HEDGE_REDUCED_50PCT.

    State persists across runs in data/pending_exits.state.json so attempt
    counts and submission timestamps survive between 5-minute ticks. The
    queue file (pending_exits.json) is updated in-place each run.

    Every action is appended as one JSON line to data/exit_log.jsonl.

.PARAMETER DryRun
    When present, the script logs the actions it WOULD take but does not
    cancel any orders, submit any new orders, or modify the queue file.

.EXAMPLE
    .\execute_pending_exits.ps1
    .\execute_pending_exits.ps1 -DryRun
#>

[CmdletBinding()]
param(
    [switch]$DryRun
)

# Strict-but-resilient mode: stop on hard errors, but catch per-entry
# failures so one bad symbol cannot crash the whole tick.
$ErrorActionPreference = "Stop"

$TradingBase  = "https://paper-api.alpaca.markets"
$DataBase     = "https://data.alpaca.markets"
$ScriptDir    = Split-Path -Parent $MyInvocation.MyCommand.Path
$ConfigPath   = Join-Path $ScriptDir "config.py"
$QueuePath    = Join-Path $ScriptDir "data\pending_exits.json"
$StatePath    = Join-Path $ScriptDir "data\pending_exits.state.json"
$ExitLogPath  = Join-Path $ScriptDir "data\exit_log.jsonl"
$TradeLogPath = Join-Path $ScriptDir "data\trade_log.jsonl"
$RunLogPath   = Join-Path $ScriptDir "logs\execute_pending_exits.log"

# Retry cadence / multipliers -- mirror schema doc section 4.
$LimitMultBuyFirst   = 1.003
$LimitMultBuySecond  = 1.006
$LimitMultSellFirst  = 0.997
$LimitMultSellSecond = 0.994
$RetryAfterMinutes   = 3
$StaleAfterMinutes   = 60

# ---------------------------------------------------------------- helpers
function Write-RunLog($message, $level = "INFO") {
    $ts = (Get-Date).ToString("yyyy-MM-dd HH:mm:ss")
    $line = "$ts [$level] $message"
    Write-Host $line
    try {
        $dir = Split-Path -Parent $RunLogPath
        if (-not (Test-Path $dir)) {
            New-Item -ItemType Directory -Path $dir -Force | Out-Null
        }
        Add-Content -Path $RunLogPath -Value $line -Encoding utf8
    } catch { }
}

function Read-AlpacaCreds {
    if (-not (Test-Path $ConfigPath)) {
        throw "config.py not found at $ConfigPath"
    }
    $cfg = Get-Content $ConfigPath -Raw
    $keyMatch    = [regex]::Match($cfg, 'ALPACA_API_KEY\s*=\s*["'']([^"'']+)["'']')
    $secretMatch = [regex]::Match($cfg, 'ALPACA_SECRET_KEY\s*=\s*["'']([^"'']+)["'']')
    if (-not $keyMatch.Success -or -not $secretMatch.Success) {
        throw "Could not extract ALPACA_API_KEY / ALPACA_SECRET_KEY from config.py"
    }
    return @{
        "APCA-API-KEY-ID"     = $keyMatch.Groups[1].Value
        "APCA-API-SECRET-KEY" = $secretMatch.Groups[1].Value
    }
}

function Get-ErrorBody($err) {
    try {
        $resp = $err.Exception.Response
        if ($null -ne $resp) {
            $stream = $resp.GetResponseStream()
            $reader = New-Object System.IO.StreamReader($stream)
            return $reader.ReadToEnd()
        }
    } catch { }
    return $err.Exception.Message
}

function Invoke-Alpaca {
    param(
        [string]$Method,
        [string]$Uri,
        [hashtable]$Headers,
        $Body = $null
    )
    $params = @{
        Method      = $Method
        Uri         = $Uri
        Headers     = $Headers
        ContentType = "application/json"
    }
    if ($null -ne $Body) {
        $params["Body"] = ($Body | ConvertTo-Json -Compress)
    }
    return Invoke-RestMethod @params
}

function Append-ExitLog($record) {
    $dir = Split-Path -Parent $ExitLogPath
    if (-not (Test-Path $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    $line = ($record | ConvertTo-Json -Compress -Depth 6)
    Add-Content -Path $ExitLogPath -Value $line -Encoding utf8
}

function Load-Queue {
    if (-not (Test-Path $QueuePath)) { return @() }
    try {
        $raw = Get-Content -Raw -Path $QueuePath -Encoding utf8
        if ([string]::IsNullOrWhiteSpace($raw)) { return @() }
        $parsed = $raw | ConvertFrom-Json
        if ($null -eq $parsed) { return @() }
        if ($parsed -isnot [array]) { $parsed = @($parsed) }
        return @($parsed)
    } catch {
        Write-RunLog ("Could not parse pending_exits.json: {0} -- treating as empty." -f $_.Exception.Message) "WARN"
        return @()
    }
}

function Save-Queue($queue) {
    if ($DryRun) {
        Write-RunLog "[dry-run] queue write skipped" "INFO"
        return
    }
    $dir = Split-Path -Parent $QueuePath
    if (-not (Test-Path $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    $json = ($queue | ConvertTo-Json -Depth 6)
    if ($null -eq $json) { $json = "[]" }
    if ($queue -is [array] -and $queue.Count -eq 1) {
        # ConvertTo-Json drops the array wrapper for a single element; force it.
        $json = "[" + $json + "]"
    } elseif ($queue.Count -eq 0) {
        $json = "[]"
    }
    Set-Content -Path $QueuePath -Value $json -Encoding utf8
}

function _PSObjectToHash($obj) {
    if ($null -eq $obj) { return @{} }
    $h = @{}
    foreach ($prop in $obj.PSObject.Properties) {
        $h[$prop.Name] = $prop.Value
    }
    return $h
}

function Load-State {
    if (-not (Test-Path $StatePath)) { return @{} }
    try {
        $raw = Get-Content -Raw -Path $StatePath -Encoding utf8
        if ([string]::IsNullOrWhiteSpace($raw)) { return @{} }
        $obj = $raw | ConvertFrom-Json
        $h = @{}
        # Top-level keys are entry-keys; values are per-entry state objects.
        # Convert each inner PSCustomObject to a Hashtable so the executor can
        # mutate properties with `$st.attempts = ...` syntax (PSCustomObject
        # properties are read-only in Windows PowerShell 5.1).
        foreach ($prop in $obj.PSObject.Properties) {
            $h[$prop.Name] = _PSObjectToHash $prop.Value
        }
        return $h
    } catch {
        Write-RunLog ("Could not parse pending_exits.state.json: {0}" -f $_.Exception.Message) "WARN"
        return @{}
    }
}

function Save-State($state) {
    if ($DryRun) {
        Write-RunLog "[dry-run] state write skipped" "INFO"
        return
    }
    $dir = Split-Path -Parent $StatePath
    if (-not (Test-Path $dir)) {
        New-Item -ItemType Directory -Path $dir -Force | Out-Null
    }
    Set-Content -Path $StatePath -Value ($state | ConvertTo-Json -Depth 4) -Encoding utf8
}

# ---------------------------------------------------------------- broker primitives
function Get-Account($headers) {
    return Invoke-Alpaca -Method GET -Uri "$TradingBase/v2/account" -Headers $headers
}

function Get-Clock($headers) {
    return Invoke-Alpaca -Method GET -Uri "$TradingBase/v2/clock" -Headers $headers
}

function Get-PositionFor($headers, $symbol) {
    try {
        return Invoke-Alpaca -Method GET -Uri "$TradingBase/v2/positions/$symbol" -Headers $headers
    } catch {
        $resp = $_.Exception.Response
        $status = $null
        if ($null -ne $resp) {
            try { $status = [int]$resp.StatusCode } catch { $status = $null }
        }
        $body = Get-ErrorBody $_
        # 404 from /positions/{symbol} is the documented "no position" path
        # for valid tickers AND the response for invalid tickers (e.g. ZZZZ
        # or a delisted name). Either way the right semantic is "nothing to
        # close" -- drop the entry on the caller side.
        if ($status -eq 404 -or $body -match "position does not exist") { return $null }
        throw
    }
}

function Get-AllPositions($headers) {
    try {
        $p = Invoke-Alpaca -Method GET -Uri "$TradingBase/v2/positions" -Headers $headers
        if ($null -eq $p) { return @() }
        if ($p -isnot [array]) { return @($p) }
        return $p
    } catch {
        Write-RunLog ("Get-AllPositions failed: {0}" -f (Get-ErrorBody $_)) "ERROR"
        return @()
    }
}

function Get-OpenOrdersFor($headers, $symbol) {
    try {
        $o = Invoke-Alpaca -Method GET -Uri "$TradingBase/v2/orders?status=open&symbols=$symbol&limit=500" -Headers $headers
        if ($null -eq $o) { return @() }
        if ($o -isnot [array]) { return @($o) }
        return $o
    } catch {
        Write-RunLog ("Get-OpenOrdersFor($symbol) failed: {0}" -f (Get-ErrorBody $_)) "ERROR"
        return @()
    }
}

function Cancel-OrdersFor($headers, $symbol) {
    $orders = Get-OpenOrdersFor $headers $symbol
    if ($orders.Count -eq 0) { return @() }
    $cancelled = @()
    foreach ($o in $orders) {
        if ($DryRun) {
            Write-RunLog ("[dry-run] would cancel order {0} ({1} {2} qty={3})" -f $o.id, $o.side, $o.type, $o.qty) "INFO"
            $cancelled += $o.id
            continue
        }
        try {
            Invoke-Alpaca -Method DELETE -Uri "$TradingBase/v2/orders/$($o.id)" -Headers $headers | Out-Null
            $cancelled += $o.id
            Write-RunLog ("  cancelled order {0} ({1} {2} qty={3})" -f $o.id, $o.side, $o.type, $o.qty) "INFO"
        } catch {
            Write-RunLog ("  cancel FAILED {0}: {1}" -f $o.id, (Get-ErrorBody $_)) "ERROR"
        }
    }
    return $cancelled
}

function Get-EquityQuote($headers, $symbol) {
    try {
        $resp = Invoke-Alpaca -Method GET -Uri "$DataBase/v2/stocks/$symbol/quotes/latest" -Headers $headers
        return $resp.quote
    } catch {
        Write-RunLog ("Get-EquityQuote($symbol) failed: {0}" -f (Get-ErrorBody $_)) "ERROR"
        return $null
    }
}

function Get-OptionQuote($headers, $symbol) {
    # OCC option latest NBBO quote. Returns an object exposing .ap (ask) and
    # .bp (bid) -- the same fields Limit-Reference / Cover-Notional-At-Worst
    # read for equities -- so the existing escalation logic is reused as-is.
    try {
        $resp = Invoke-Alpaca -Method GET -Uri "$DataBase/v1beta1/options/quotes/latest?symbols=$symbol" -Headers $headers
        $q = $null
        if ($null -ne $resp.quotes) {
            $prop = $resp.quotes.PSObject.Properties[$symbol]
            if ($null -ne $prop) { $q = $prop.Value }
        }
        if ($null -eq $q) {
            Write-RunLog ("Get-OptionQuote($symbol): no quote returned (illiquid or unknown contract)") "WARN"
        }
        return $q
    } catch {
        Write-RunLog ("Get-OptionQuote($symbol) failed: {0}" -f (Get-ErrorBody $_)) "ERROR"
        return $null
    }
}

function Get-Quote($headers, $symbol) {
    # Dispatch by symbol class: OCC options -> options NBBO endpoint,
    # equities -> stocks endpoint. Both return objects with .ap/.bp.
    if (Test-OccSymbol $symbol) { return Get-OptionQuote $headers $symbol }
    return Get-EquityQuote $headers $symbol
}

function Submit-LimitDay($headers, $symbol, $side, $qty, $limitPrice) {
    $payload = @{
        symbol         = $symbol
        qty            = [string]([int]$qty)
        side           = $side
        type           = "limit"
        time_in_force  = "day"
        limit_price    = [string][Math]::Round([double]$limitPrice, 2)
    }
    # extended_hours is an equities-only flag; Alpaca rejects it on option orders.
    if (-not (Test-OccSymbol $symbol)) { $payload["extended_hours"] = $false }
    if ($DryRun) {
        Write-RunLog ("[dry-run] would submit LIMIT DAY {0} {1} qty={2} @ {3}" -f $side, $symbol, $qty, $payload.limit_price) "INFO"
        return [pscustomobject]@{
            id            = "DRYRUN-" + ([guid]::NewGuid().ToString("N").Substring(0,8))
            status        = "dry_run"
            side          = $side
            qty           = $qty
            limit_price   = $payload.limit_price
            submitted_at  = (Get-Date).ToUniversalTime().ToString("o")
        }
    }
    return Invoke-Alpaca -Method POST -Uri "$TradingBase/v2/orders" -Headers $headers -Body $payload
}

function Submit-MarketDay($headers, $symbol, $side, $qty) {
    $payload = @{
        symbol         = $symbol
        qty            = [string]([int]$qty)
        side           = $side
        type           = "market"
        time_in_force  = "day"
    }
    # extended_hours is an equities-only flag; Alpaca rejects it on option orders.
    if (-not (Test-OccSymbol $symbol)) { $payload["extended_hours"] = $false }
    if ($DryRun) {
        Write-RunLog ("[dry-run] would submit MARKET DAY {0} {1} qty={2}" -f $side, $symbol, $qty) "INFO"
        return [pscustomobject]@{
            id           = "DRYRUN-" + ([guid]::NewGuid().ToString("N").Substring(0,8))
            status       = "dry_run"
            side         = $side
            qty          = $qty
            submitted_at = (Get-Date).ToUniversalTime().ToString("o")
        }
    }
    return Invoke-Alpaca -Method POST -Uri "$TradingBase/v2/orders" -Headers $headers -Body $payload
}

# ---------------------------------------------------------------- helpers
function Position-Side($pos) {
    if ($null -eq $pos) { return "" }
    $qty = [decimal]$pos.qty
    $sideAttr = "$($pos.side)".ToLower()
    if ($sideAttr -in @("long","short")) { return $sideAttr }
    if ($qty -lt 0) { return "short" }
    if ($qty -gt 0) { return "long" }
    return ""
}

function Closing-Side($posSide) {
    if ($posSide -eq "short") { return "buy" }
    return "sell"
}

function Limit-Reference($quote, $posSide, $multiplier) {
    if ($null -eq $quote) { return $null }
    if ($posSide -eq "short") {
        $ref = [decimal]$quote.ap
    } else {
        $ref = [decimal]$quote.bp
    }
    if ($ref -le 0) { return $null }
    return [Math]::Round([double]($ref * $multiplier), 2)
}

function Minutes-Since($iso) {
    if ([string]::IsNullOrEmpty($iso)) { return [double]::PositiveInfinity }
    try {
        $t = [datetimeoffset]::Parse($iso).UtcDateTime
        return ((Get-Date).ToUniversalTime() - $t).TotalMinutes
    } catch {
        return [double]::PositiveInfinity
    }
}

function Entry-Key($entry) {
    $a = "$($entry.action)"
    if ([string]::IsNullOrEmpty($a)) { $a = "EXIT" }
    return ("{0}|{1}" -f $entry.symbol.ToUpper(), $a.ToUpper())
}

function Test-OccSymbol($symbol) {
    # OCC option symbol: underlying root (1-6 letters) + 6-digit expiry (YYMMDD)
    # + P/C + 8-digit strike, e.g. DDOG260918P00070000. These are options and
    # must be handled by position_monitor.py, not this equity executor.
    if ([string]::IsNullOrEmpty($symbol)) { return $false }
    return ("$symbol".ToUpper() -match '^[A-Z]{1,6}\d{6}[PC]\d{8}$')
}

function Cover-Notional-At-Worst($qty, $quote, $symbol) {
    if ($null -eq $quote) { return 0.0 }
    $ask = [decimal]$quote.ap
    if ($ask -le 0) { return 0.0 }
    # Options are priced per share but trade in 100-share contracts -- a $4.00
    # option ask costs $400 to buy-to-close one contract. Apply the multiplier
    # so the BP check is not understated 100x for option buy-to-close.
    $contractMult = if (Test-OccSymbol $symbol) { 100 } else { 1 }
    return [double]($qty * $ask * $contractMult * $LimitMultBuySecond)
}

# ---------------------------------------------------------------- P&L helpers

function Lookup-EntryPrice {
    # Return the entry price for $Symbol by scanning logs.
    # Priority: exit_log.jsonl action=open -> trade_log.jsonl action=entry.
    # Returns $null if not found; never throws.
    param([string]$Symbol)

    # 1. exit_log.jsonl: most recent action=open record for this symbol.
    if (Test-Path $ExitLogPath) {
        try {
            $lastOpen = $null
            foreach ($line in (Get-Content $ExitLogPath -Encoding utf8 -ErrorAction SilentlyContinue)) {
                if ([string]::IsNullOrWhiteSpace($line)) { continue }
                try {
                    $r = $line | ConvertFrom-Json
                    if ("$($r.symbol)".ToUpper() -eq $Symbol -and "$($r.action)".ToLower() -eq "open") {
                        $lastOpen = $r
                    }
                } catch { }
            }
            if ($null -ne $lastOpen -and $null -ne $lastOpen.entry_price) {
                return [double]$lastOpen.entry_price
            }
        } catch { }
    }

    # 2. trade_log.jsonl: most recent action=entry record for this symbol.
    #    Field may be 'symbol' or 'ticker' depending on layer.
    if (Test-Path $TradeLogPath) {
        try {
            $lastEntry = $null
            foreach ($line in (Get-Content $TradeLogPath -Encoding utf8 -ErrorAction SilentlyContinue)) {
                if ([string]::IsNullOrWhiteSpace($line)) { continue }
                try {
                    $r = $line | ConvertFrom-Json
                    $props = $r.PSObject.Properties.Name
                    $recSym = if ("symbol" -in $props) { "$($r.symbol)".ToUpper() } `
                              elseif ("ticker" -in $props) { "$($r.ticker)".ToUpper() } `
                              else { "" }
                    if ($recSym -ne $Symbol) { continue }
                    if ("$($r.action)".ToLower() -eq "entry" -and "entry_price" -in $props) {
                        $lastEntry = $r
                    }
                } catch { }
            }
            if ($null -ne $lastEntry -and $null -ne $lastEntry.entry_price) {
                return [double]$lastEntry.entry_price
            }
        } catch { }
    }

    return $null
}

function Get-LastFilledOrder {
    # Fetch fill details for a completed position exit.
    # Tries $LastOrderId first; falls back to querying recent closed orders for $Symbol.
    # Returns @{ fill_price; shares; side } or $null if no fill data found. Never throws.
    param(
        [hashtable]$Headers,
        [string]$Symbol,
        [string]$LastOrderId
    )

    # Helper: extract fill info from an order object.
    function _ExtractFill($o) {
        if ($null -eq $o) { return $null }
        $fp = 0.0
        $fq = 0
        try { $fp = [double]$o.filled_avg_price } catch { }
        try { $fq = [int]$o.filled_qty } catch { }
        if ($fp -gt 0 -and $fq -gt 0) {
            return @{ fill_price = $fp; shares = $fq; side = "$($o.side)" }
        }
        return $null
    }

    # 1. Try the specific order ID from state (not a dry-run placeholder).
    if (-not [string]::IsNullOrEmpty($LastOrderId) -and -not $LastOrderId.StartsWith("DRYRUN-")) {
        try {
            $o = Invoke-Alpaca -Method GET -Uri "$TradingBase/v2/orders/$LastOrderId" -Headers $Headers
            $info = _ExtractFill $o
            if ($null -ne $info) { return $info }
        } catch {
            Write-RunLog ("  P&L: order fetch failed ($LastOrderId): {0}" -f $_.Exception.Message) "WARN"
        }
    }

    # 2. Fallback: query the most recent closed orders for this symbol.
    try {
        $orders = Invoke-Alpaca -Method GET `
            -Uri "$TradingBase/v2/orders?status=closed&symbols=$Symbol&limit=5&direction=desc" `
            -Headers $Headers
        if ($null -eq $orders) { return $null }
        if ($orders -isnot [array]) { $orders = @($orders) }
        foreach ($o in $orders) {
            $info = _ExtractFill $o
            if ($null -ne $info) { return $info }
        }
    } catch {
        Write-RunLog ("  P&L: closed-orders query failed for $Symbol: {0}" -f $_.Exception.Message) "WARN"
    }

    return $null
}

# ---------------------------------------------------------------- per-entry execution
function Execute-Entry {
    param(
        [hashtable]$Headers,
        [pscustomobject]$Entry,
        [hashtable]$State,
        [System.Collections.ArrayList]$AllPositionsRef,
        [ref]$BuyingPowerRef
    )
    $symbol  = "$($Entry.symbol)".ToUpper()
    $action  = "$($Entry.action)".ToUpper()
    if (-not $action) { $action = "EXIT" }
    $reason  = "$($Entry.reason)"
    $key     = Entry-Key $Entry
    $entryAt = "$($Entry.timestamp)"

    $logBase = [ordered]@{
        ts             = (Get-Date).ToUniversalTime().ToString("o")
        action         = $action
        symbol         = $symbol
        reason_queued  = $reason
        queued_at      = $entryAt
    }

    Write-RunLog ("=== {0} {1} (queued {2}) ===" -f $action, $symbol, $entryAt) "INFO"

    if ((Minutes-Since $entryAt) -gt $StaleAfterMinutes) {
        $rec = $logBase + @{ outcome = "STALE"; note = "entry older than $StaleAfterMinutes min" }
        Append-ExitLog ([pscustomobject]$rec)
        Write-RunLog ("  STALE -- dropping") "WARN"
        return @{ remove = $true; bp_delta = 0.0 }
    }

    # 1. Cancel any resting orders for this symbol.
    $cancelled = Cancel-OrdersFor $Headers $symbol
    if ($cancelled.Count -gt 0) {
        $logBase["cancelled_orders"] = $cancelled
    }

    # 2. Resolve the broker position. Drop on no-position.
    $position = Get-PositionFor $Headers $symbol
    if ($null -eq $position) {
        $rec = $logBase + @{ outcome = "COMPLETED_NO_POSITION" }
        Append-ExitLog ([pscustomobject]$rec)
        Write-RunLog ("  no broker position -- removing from queue") "INFO"

        # ── Realized P&L record ──────────────────────────────────────────────
        # Retrieve fill price from the last submitted order (or recent closed
        # orders for the symbol); look up entry price from the log files.
        # Cross-restart safe: never reads in-memory position state.
        $lastOrderId = $null
        if ($State.ContainsKey($key)) {
            $lastOrderId = "$($State[$key].last_order_id)"
        }
        $fillInfo   = Get-LastFilledOrder -Headers $Headers -Symbol $symbol -LastOrderId $lastOrderId
        $entryPrice = Lookup-EntryPrice -Symbol $symbol

        $fillPrice  = if ($null -ne $fillInfo) { $fillInfo.fill_price } else { $null }
        $fillShares = if ($null -ne $fillInfo) { $fillInfo.shares }     else { $null }
        $fillSide   = if ($null -ne $fillInfo) { $fillInfo.side }       else { $null }

        # side_multiplier: +1 for long close (sell-to-close),
        #                  -1 for short cover (buy-to-cover).
        # Source: filled order side; fallback to pending exit 'side' field.
        $sideMult = $null
        if (-not [string]::IsNullOrEmpty($fillSide)) {
            $sideMult = if ($fillSide -eq "sell") { 1 } else { -1 }
        } elseif (-not [string]::IsNullOrEmpty("$($Entry.side)")) {
            $sideMult = if ("$($Entry.side)".ToLower() -eq "long") { 1 } else { -1 }
        }

        $realizedPnl = $null
        if ($null -ne $fillPrice -and $null -ne $entryPrice -and
            $null -ne $sideMult  -and $null -ne $fillShares) {
            $realizedPnl = [Math]::Round($sideMult * ($fillPrice - $entryPrice) * $fillShares, 2)
        }

        if ($null -eq $entryPrice) {
            Write-RunLog ("  P&L WARNING: no entry price found for $symbol in exit_log or trade_log") "WARN"
        }

        $pnlRec = [ordered]@{
            timestamp    = (Get-Date).ToUniversalTime().ToString("o")
            symbol       = $symbol
            action       = "close"
            fill_price   = $fillPrice
            shares       = $fillShares
            entry_price  = $entryPrice
            realized_pnl = $realizedPnl
        }
        Append-ExitLog ([pscustomobject]$pnlRec)
        Write-RunLog ("  P&L close: fill=$fillPrice entry=$entryPrice shares=$fillShares pnl=$realizedPnl") "INFO"
        # ────────────────────────────────────────────────────────────────────

        # Free any per-entry retry state.
        if ($State.ContainsKey($key)) { $State.Remove($key) | Out-Null }
        return @{ remove = $true; bp_delta = 0.0 }
    }
    $posSide  = Position-Side $position
    $absQty   = [int][Math]::Abs([decimal]$position.qty)
    $closingSide = Closing-Side $posSide
    $logBase["broker_side"] = $posSide
    $logBase["broker_qty"]  = $absQty

    # If the queue entry specifies qty=0 or a qty larger than the position,
    # clamp to the broker position.
    $requestedQty = [int]([Math]::Max(0, [int]($Entry.qty)))
    if ($requestedQty -eq 0 -or $requestedQty -gt $absQty) {
        $requestedQty = $absQty
    }

    # 3. Latest quote.
    $quote = Get-Quote $Headers $symbol
    if ($null -eq $quote) {
        $rec = $logBase + @{ outcome = "QUOTE_FAILED" }
        Append-ExitLog ([pscustomobject]$rec)
        Write-RunLog ("  quote unavailable -- retry next tick") "ERROR"
        return @{ remove = $false; bp_delta = 0.0 }
    }
    $logBase["bid"] = [double]$quote.bp
    $logBase["ask"] = [double]$quote.ap

    # 4. Retry-state lookup.
    if (-not $State.ContainsKey($key)) {
        $State[$key] = @{
            attempts            = 0
            last_submitted_at   = $null
            last_order_id       = $null
            last_multiplier     = $null
            freed_short_first   = $null
        }
    }
    $st = $State[$key]
    $attemptsRaw = $st.attempts
    if ($null -eq $attemptsRaw) { $attemptsRaw = 0 }
    $attempts = [int]$attemptsRaw

    # 5. HEDGE branch -- reduce position by 50% via the EXIT escalation path.
    if ($action -eq "HEDGE") {
        $hedgeQty = [int][Math]::Floor([double]($absQty) / 2.0)
        if ($hedgeQty -lt 1) {
            $rec = $logBase + @{ outcome = "HEDGE_TOO_SMALL"; abs_qty = $absQty }
            Append-ExitLog ([pscustomobject]$rec)
            Write-RunLog ("  position too small to reduce by 50% (abs_qty=$absQty) -- removing") "WARN"
            if ($State.ContainsKey($key)) { $State.Remove($key) | Out-Null }
            return @{ remove = $true; bp_delta = 0.0 }
        }
        $requestedQty = $hedgeQty
        $logBase["hedge_strategy"] = "REDUCE_50PCT"
    }

    # 6. BP-aware ordering for short covers (EXIT or HEDGE-reduce of short).
    $bpFreedNote = $null
    if ($closingSide -eq "buy") {
        $worst = Cover-Notional-At-Worst $requestedQty $quote $symbol
        $bp = [double]$BuyingPowerRef.Value
        Write-RunLog ("  BP check: bp=${0:N2}  worst_cover=${1:N2}" -f $bp, $worst) "INFO"
        if ($worst -gt $bp) {
            $freedSymbol = $null
            $largestOther = $null
            $largestNotional = 0.0
            foreach ($p in $AllPositionsRef) {
                $sym = "$($p.symbol)".ToUpper()
                if ($sym -eq $symbol) { continue }
                $side = Position-Side $p
                if ($side -ne "short") { continue }
                $notional = [Math]::Abs([double]$p.market_value)
                if ($notional -gt $largestNotional) {
                    $largestNotional = $notional
                    $largestOther = $p
                }
            }
            if ($null -eq $largestOther) {
                $rec = $logBase + @{
                    outcome      = "BP_SHORTFALL_NO_OTHER_SHORT"
                    bp           = $bp
                    needed_worst = $worst
                }
                Append-ExitLog ([pscustomobject]$rec)
                Write-RunLog ("  BP shortfall and no other short to close -- partial-or-skip next tick") "WARN"
                # Try a partial: scale qty down to whatever BP supports.
                $askPx = [double]$quote.ap
                if ($askPx -gt 0) {
                    $maxQty = [int][Math]::Floor($bp / ($askPx * $LimitMultBuySecond))
                    if ($maxQty -ge 1) {
                        Write-RunLog ("  scaling qty {0} -> {1} to fit BP" -f $requestedQty, $maxQty) "WARN"
                        $requestedQty = $maxQty
                        $logBase["partial_qty_due_to_bp"] = $maxQty
                    } else {
                        return @{ remove = $false; bp_delta = 0.0 }
                    }
                } else {
                    return @{ remove = $false; bp_delta = 0.0 }
                }
            } else {
                # Close the largest other short via a market-following limit.
                $freedSymbol = "$($largestOther.symbol)".ToUpper()
                Write-RunLog ("  BP shortfall -- freeing margin by closing $freedSymbol first") "WARN"
                $st.freed_short_first = $freedSymbol
                $bpFreedNote = $freedSymbol
                $otherQuote = Get-Quote $Headers $freedSymbol
                if ($null -ne $otherQuote) {
                    Cancel-OrdersFor $Headers $freedSymbol | Out-Null
                    $otherLimit = Limit-Reference $otherQuote "short" $LimitMultBuyFirst
                    $otherQty = [int][Math]::Abs([decimal]$largestOther.qty)
                    try {
                        $freed = Submit-LimitDay $Headers $freedSymbol "buy" $otherQty $otherLimit
                        Append-ExitLog ([pscustomobject]([ordered]@{
                            ts             = (Get-Date).ToUniversalTime().ToString("o")
                            action         = "BP_FREE"
                            symbol         = $freedSymbol
                            outcome        = "submitted"
                            order_id       = $freed.id
                            qty            = $otherQty
                            limit_price    = $otherLimit
                            triggered_by   = $symbol
                        }))
                        Write-RunLog ("    BP_FREE submitted $freedSymbol qty=$otherQty @ $otherLimit (id $($freed.id))") "INFO"
                    } catch {
                        Write-RunLog ("    BP_FREE submit failed: " + (Get-ErrorBody $_)) "ERROR"
                    }
                }
                # Defer the original entry to the next tick so the freed BP
                # has a chance to settle.
                $rec = $logBase + @{ outcome = "DEFERRED_AFTER_BP_FREE"; freed_symbol = $freedSymbol }
                Append-ExitLog ([pscustomobject]$rec)
                return @{ remove = $false; bp_delta = 0.0 }
            }
        }
    }

    # 7. Submit the order at the right escalation tier.
    $multiplier = $null
    $orderType  = "limit"
    $limitPrice = $null

    if ($attempts -eq 0) {
        $multiplier = if ($closingSide -eq "buy") { $LimitMultBuyFirst } else { $LimitMultSellFirst }
        $limitPrice = Limit-Reference $quote $posSide $multiplier
    } elseif ($attempts -eq 1) {
        # Has the first attempt aged enough to retry?
        $age = Minutes-Since $st.last_submitted_at
        if ($age -lt $RetryAfterMinutes) {
            Write-RunLog ("  attempt 1 still aging ({0:N1} min < $RetryAfterMinutes) -- holding" -f $age) "INFO"
            $rec = $logBase + @{ outcome = "WAITING_AGE"; attempt = $attempts; age_min = $age }
            Append-ExitLog ([pscustomobject]$rec)
            return @{ remove = $false; bp_delta = 0.0 }
        }
        $multiplier = if ($closingSide -eq "buy") { $LimitMultBuySecond } else { $LimitMultSellSecond }
        $limitPrice = Limit-Reference $quote $posSide $multiplier
    } else {
        # attempts >= 2 -- escalate to market on next aging window
        $age = Minutes-Since $st.last_submitted_at
        if ($age -lt $RetryAfterMinutes) {
            Write-RunLog ("  attempt 2 still aging ({0:N1} min < $RetryAfterMinutes) -- holding" -f $age) "INFO"
            $rec = $logBase + @{ outcome = "WAITING_AGE"; attempt = $attempts; age_min = $age }
            Append-ExitLog ([pscustomobject]$rec)
            return @{ remove = $false; bp_delta = 0.0 }
        }
        $orderType  = "market"
        $multiplier = $null
        $limitPrice = $null
    }

    try {
        if ($orderType -eq "limit") {
            if ($null -eq $limitPrice) {
                $rec = $logBase + @{ outcome = "LIMIT_PRICE_UNAVAILABLE" }
                Append-ExitLog ([pscustomobject]$rec)
                Write-RunLog ("  limit price unavailable -- skip tick") "ERROR"
                return @{ remove = $false; bp_delta = 0.0 }
            }
            $order = Submit-LimitDay $Headers $symbol $closingSide $requestedQty $limitPrice
        } else {
            $order = Submit-MarketDay $Headers $symbol $closingSide $requestedQty
        }
    } catch {
        $errBody = Get-ErrorBody $_
        $rec = $logBase + @{
            outcome      = "SUBMIT_FAILED"
            attempt      = $attempts + 1
            order_type   = $orderType
            limit_price  = $limitPrice
            requested_qty= $requestedQty
            error        = $errBody
        }
        Append-ExitLog ([pscustomobject]$rec)
        Write-RunLog ("  SUBMIT FAILED: $errBody") "ERROR"
        # Do not increment attempts on a hard submit failure -- the tick has
        # no resting order to age. Try again next tick.
        return @{ remove = $false; bp_delta = 0.0 }
    }

    $newAttempts = $attempts + 1
    $st.attempts          = $newAttempts
    $st.last_submitted_at = (Get-Date).ToUniversalTime().ToString("o")
    $st.last_order_id     = $order.id
    $st.last_multiplier   = $multiplier

    $rec = $logBase + @{
        outcome       = "submitted"
        attempt       = $newAttempts
        order_type    = $orderType
        order_id      = $order.id
        order_status  = $order.status
        order_side    = $closingSide
        qty_requested = $requestedQty
        limit_price   = $limitPrice
        multiplier    = $multiplier
        freed_short_first = $bpFreedNote
    }
    Append-ExitLog ([pscustomobject]$rec)
    Write-RunLog ("  SUBMITTED attempt=$newAttempts type=$orderType qty=$requestedQty limit=$limitPrice id=$($order.id)") "INFO"

    # Remove from queue on terminal outcomes (market submitted is terminal --
    # the tick after it should observe COMPLETED_NO_POSITION). Limit orders
    # stay in the queue so the next tick can age/retry them.
    if ($orderType -eq "market") {
        if ($State.ContainsKey($key)) { $State.Remove($key) | Out-Null }
        return @{ remove = $true; bp_delta = 0.0 }
    }
    return @{ remove = $false; bp_delta = 0.0 }
}

# ---------------------------------------------------------------- main
$mode = if ($DryRun) { "DRY-RUN" } else { "LIVE" }
Write-RunLog ("execute_pending_exits start mode=$mode") "INFO"

try {
    $headers = Read-AlpacaCreds
} catch {
    Write-RunLog ("FATAL: " + $_.Exception.Message) "ERROR"
    exit 2
}

# Market-closed short-circuit. The schema doc requires the executor to be a
# no-op when the market is closed -- never touch the queue.
try {
    $clock = Get-Clock $headers
    if (-not $clock.is_open) {
        Write-RunLog ("market closed (next_open=$($clock.next_open)) -- exiting cleanly") "INFO"
        exit 0
    }
} catch {
    Write-RunLog ("clock check failed: " + (Get-ErrorBody $_)) "WARN"
    # Fall through -- erring on the side of running is fine; submit calls will
    # fail gracefully if the market is actually closed.
}

# Snapshot account + positions once per run; the executor consults these for
# the BP-aware decisions and the freeing-short logic.
try {
    $account = Get-Account $headers
    $bp      = [double]$account.buying_power
} catch {
    Write-RunLog ("FATAL: account fetch failed: " + (Get-ErrorBody $_)) "ERROR"
    exit 2
}
$allPositions = [System.Collections.ArrayList]@(Get-AllPositions $headers)
Write-RunLog ("snapshot: equity=$($account.equity) bp=$bp positions=$($allPositions.Count)") "INFO"

# Load queue + state.
$queue = Load-Queue
if ($queue.Count -eq 0) {
    Write-RunLog "queue empty -- nothing to do" "INFO"
    exit 0
}
$state = Load-State

# Group by (symbol, action), keeping most recent timestamp.
$bestByKey = @{}
foreach ($e in $queue) {
    $k = Entry-Key $e
    if (-not $bestByKey.ContainsKey($k)) {
        $bestByKey[$k] = $e
        continue
    }
    $existing = $bestByKey[$k]
    $eTime    = if ([string]::IsNullOrEmpty("$($e.timestamp)")) { [datetimeoffset]::MinValue } else { [datetimeoffset]::Parse("$($e.timestamp)") }
    $exTime   = if ([string]::IsNullOrEmpty("$($existing.timestamp)")) { [datetimeoffset]::MinValue } else { [datetimeoffset]::Parse("$($existing.timestamp)") }
    if ($eTime -gt $exTime) { $bestByKey[$k] = $e }
}

# Stable processing order: shorts first (cover-buys consume BP, so process
# them while the BP snapshot is freshest), then longs. Use the cached
# position snapshot rather than re-hitting the API for ordering.
$sideBySymbol = @{}
foreach ($p in $allPositions) {
    $sym = "$($p.symbol)".ToUpper()
    $sideBySymbol[$sym] = (Position-Side $p)
}
$shortsFirst = @()
$longsAfter  = @()
foreach ($e in $bestByKey.Values) {
    $sym = "$($e.symbol)".ToUpper()
    $sd  = $sideBySymbol[$sym]
    if ($sd -eq "short") { $shortsFirst += $e } else { $longsAfter += $e }
}
$ordered = @($shortsFirst + $longsAfter)

$bpRef = [ref]$bp
$keysToRemove = @()
foreach ($entry in $ordered) {
    # Both equities and OCC options are handled (the per-class seams live in
    # Get-Quote and Submit-Limit/MarketDay). No symbols are skipped here.
    try {
        $res = Execute-Entry -Headers $headers -Entry $entry -State $state -AllPositionsRef $allPositions -BuyingPowerRef $bpRef
        if ($res.remove) { $keysToRemove += (Entry-Key $entry) }
    } catch {
        Write-RunLog ("UNCAUGHT for " + (Entry-Key $entry) + ": " + $_.Exception.Message) "ERROR"
        # Leave the entry in the queue for retry; do not crash the loop.
    }
}

# Persist queue (drop terminal entries) + state.
$remainingQueue = @($queue | Where-Object { -not ($keysToRemove -contains (Entry-Key $_)) })
Save-Queue $remainingQueue
Save-State $state

Write-RunLog ("execute_pending_exits end -- processed=$($ordered.Count) removed=$($keysToRemove.Count) remaining=$($remainingQueue.Count)") "INFO"
exit 0

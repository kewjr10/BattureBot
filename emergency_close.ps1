<#
.SYNOPSIS
    Standalone emergency position-close for Alpaca paper account. No Python.

.DESCRIPTION
    Closes any open position by reading API credentials directly from config.py.
    Detects long vs. short and submits the appropriate marketable limit order:
      - Short position (qty < 0): BUY to cover at ask * 1.003
      - Long position (qty > 0):  SELL to close at bid * 0.997

    By default runs as a DRY RUN: hits read-only endpoints (/v2/account,
    /v2/positions/{symbol}, /v2/stocks/{symbol}/quotes/latest) and prints the
    order it WOULD submit. Pass -Execute to actually cancel open orders and
    place the closing limit. Falls back to qty/2 on insufficient buying power.

.PARAMETER Symbol
    Ticker to close (e.g. JPM).

.PARAMETER Execute
    When present, actually cancels resting orders and submits the closing order.
    Without this flag the script is read-only.

.EXAMPLE
    .\emergency_close.ps1 -Symbol JPM
    .\emergency_close.ps1 -Symbol JPM -Execute
#>

[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Symbol,

    [switch]$Execute
)

$ErrorActionPreference = "Stop"

$TradingBase = "https://paper-api.alpaca.markets"
$DataBase    = "https://data.alpaca.markets"
$ScriptDir   = Split-Path -Parent $MyInvocation.MyCommand.Path
$ConfigPath  = Join-Path $ScriptDir "config.py"
$ExitLogPath = Join-Path $ScriptDir "data\exit_log.jsonl"

$Symbol = $Symbol.ToUpper()

function Write-Section($title) {
    Write-Host ""
    Write-Host ("=" * 64) -ForegroundColor DarkGray
    Write-Host $title -ForegroundColor Cyan
    Write-Host ("=" * 64) -ForegroundColor DarkGray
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

# ---------------------------------------------------------------- setup
$headers = Read-AlpacaCreds
$modeLabel = "DRY-RUN"
if ($Execute) { $modeLabel = "EXECUTE" }
Write-Section ("emergency_close  |  symbol={0}  |  mode={1}" -f $Symbol, $modeLabel)
Write-Host ("Mode: {0}" -f $modeLabel) -ForegroundColor Yellow

# ---------------------------------------------------------------- account
Write-Section "Account snapshot"
try {
    $account = Invoke-Alpaca -Method GET -Uri "$TradingBase/v2/account" -Headers $headers
    Write-Host ("  status         : {0}" -f $account.status)
    Write-Host ("  equity         : {0}" -f $account.equity)
    Write-Host ("  cash           : {0}" -f $account.cash)
    Write-Host ("  buying_power   : {0}" -f $account.buying_power)
    Write-Host ("  daytrade_count : {0}" -f $account.daytrade_count)
} catch {
    Write-Host ("ACCOUNT FETCH FAILED: {0}" -f (Get-ErrorBody $_)) -ForegroundColor Red
    throw
}

# ---------------------------------------------------------------- position
Write-Section ("Position for {0}" -f $Symbol)
$position = $null
try {
    $position = Invoke-Alpaca -Method GET -Uri "$TradingBase/v2/positions/$Symbol" -Headers $headers
} catch {
    $body = Get-ErrorBody $_
    if ($body -match "position does not exist") {
        Write-Host ("  No open position in {0}. Nothing to close." -f $Symbol) -ForegroundColor Green
        exit 0
    }
    Write-Host ("POSITION FETCH FAILED: {0}" -f $body) -ForegroundColor Red
    throw
}

$qty       = [decimal]$position.qty            # signed: negative = short
$absQty    = [Math]::Abs($qty)
$side      = "buy"
$priceMult = 1.003
if ($qty -gt 0) {
    $side      = "sell"
    $priceMult = 0.997
}

Write-Host ("  qty            : {0}    (side-of-position: {1})" -f $qty, $position.side)
Write-Host ("  avg_entry      : {0}" -f $position.avg_entry_price)
Write-Host ("  market_value   : {0}" -f $position.market_value)
Write-Host ("  unrealized_pl  : {0}" -f $position.unrealized_pl)
Write-Host ("  closing side   : {0}    (limit mult: {1})" -f $side, $priceMult)

# ---------------------------------------------------------------- open orders
Write-Section ("Open orders for {0}" -f $Symbol)
$openOrders = @()
try {
    $openOrders = Invoke-Alpaca -Method GET -Uri "$TradingBase/v2/orders?status=open&symbols=$Symbol&limit=500" -Headers $headers
} catch {
    Write-Host ("ORDER LIST FAILED: {0}" -f (Get-ErrorBody $_)) -ForegroundColor Red
    throw
}
if ($null -eq $openOrders) { $openOrders = @() }
if ($openOrders -isnot [array]) { $openOrders = @($openOrders) }

if ($openOrders.Count -eq 0) {
    Write-Host "  (none)"
} else {
    foreach ($o in $openOrders) {
        Write-Host ("  - {0}  {1} {2} {3}  qty={4}  status={5}  limit={6}  stop={7}" -f `
            $o.id, $o.side, $o.type, $o.time_in_force, $o.qty, $o.status, $o.limit_price, $o.stop_price)
    }
    if ($Execute) {
        Write-Host "  cancelling..." -ForegroundColor Yellow
        foreach ($o in $openOrders) {
            try {
                Invoke-Alpaca -Method DELETE -Uri "$TradingBase/v2/orders/$($o.id)" -Headers $headers | Out-Null
                Write-Host ("    cancelled {0}" -f $o.id) -ForegroundColor DarkGreen
            } catch {
                Write-Host ("    cancel FAILED {0}: {1}" -f $o.id, (Get-ErrorBody $_)) -ForegroundColor Red
            }
        }
    } else {
        Write-Host "  [dry-run] would cancel the above orders" -ForegroundColor DarkGray
    }
}

# ---------------------------------------------------------------- quote
Write-Section ("Latest quote for {0}" -f $Symbol)
try {
    $quoteResp = Invoke-Alpaca -Method GET -Uri "$DataBase/v2/stocks/$Symbol/quotes/latest" -Headers $headers
} catch {
    Write-Host ("QUOTE FETCH FAILED: {0}" -f (Get-ErrorBody $_)) -ForegroundColor Red
    throw
}

$quote = $quoteResp.quote
if ($null -eq $quote) {
    throw "No quote returned for $Symbol"
}
$ask = [decimal]$quote.ap
$bid = [decimal]$quote.bp
Write-Host ("  bid={0}  ask={1}  ts={2}" -f $bid, $ask, $quote.t)

$refPrice = $ask
if ($side -eq "sell") { $refPrice = $bid }
if ($refPrice -le 0) {
    throw ("Reference price is non-positive (bid={0} ask={1}). Refusing to compute limit." -f $bid, $ask)
}
$limitPrice = [Math]::Round([double]($refPrice * $priceMult), 2)

# ---------------------------------------------------------------- plan
Write-Section "Planned order"
$referenceLabel = "ask"
if ($side -eq "sell") { $referenceLabel = "bid" }
$plan = [ordered]@{
    symbol        = $Symbol
    side          = $side
    type          = "limit"
    time_in_force = "day"
    qty           = [int]$absQty
    limit_price   = $limitPrice
    reference     = $referenceLabel
    reference_px  = $refPrice
    multiplier    = $priceMult
}
$plan.GetEnumerator() | ForEach-Object {
    Write-Host ("  {0,-14}: {1}" -f $_.Key, $_.Value)
}

if (-not $Execute) {
    Write-Section "DRY-RUN complete"
    Write-Host "No orders were cancelled or placed. Re-run with -Execute to submit." -ForegroundColor Yellow
    exit 0
}

# ---------------------------------------------------------------- execute
Write-Section "Submitting order"

function Submit-Close($qtyToSend) {
    $payload = @{
        symbol         = $Symbol
        qty            = [string]$qtyToSend
        side           = $side
        type           = "limit"
        time_in_force  = "day"
        limit_price    = [string]$limitPrice
        extended_hours = $false
    }
    return Invoke-Alpaca -Method POST -Uri "$TradingBase/v2/orders" -Headers $headers -Body $payload
}

$attemptQty   = [int]$absQty
$order        = $null
$lastError    = $null
$attemptsTried = @()

while ($attemptQty -ge 1) {
    try {
        Write-Host ("  trying qty={0} ..." -f $attemptQty)
        $order = Submit-Close $attemptQty
        $attemptsTried += $attemptQty
        break
    } catch {
        $errBody = Get-ErrorBody $_
        $lastError = $errBody
        $attemptsTried += $attemptQty
        Write-Host ("    REJECTED at qty={0}: {1}" -f $attemptQty, $errBody) -ForegroundColor Red
        if ($errBody -match "(?i)insufficient|buying[_ ]power|wash[_ ]trade") {
            $next = [int][Math]::Floor($attemptQty / 2)
            if ($next -lt 1 -or $next -eq $attemptQty) { break }
            $attemptQty = $next
            continue
        }
        break
    }
}

$remaining = [int]$absQty
if ($null -ne $order) { $remaining = [int]$absQty - [int]$order.qty }

$orderId     = $null
$orderStatus = $null
$orderQty    = 0
if ($null -ne $order) {
    $orderId     = $order.id
    $orderStatus = $order.status
    $orderQty    = [int]$order.qty
}
$record = [ordered]@{
    ts             = (Get-Date).ToUniversalTime().ToString("o")
    symbol         = $Symbol
    requested_qty  = [int]$absQty
    side           = $side
    limit_price    = $limitPrice
    ref_price      = $refPrice
    attempts       = $attemptsTried
    success        = ($null -ne $order)
    order_id       = $orderId
    order_status   = $orderStatus
    order_qty      = $orderQty
    remaining      = $remaining
    last_error     = $lastError
}
Append-ExitLog $record

if ($null -eq $order) {
    Write-Host ""
    Write-Host "ORDER NOT PLACED" -ForegroundColor Red
    Write-Host ("Last error: {0}" -f $lastError) -ForegroundColor Red
    Write-Host ("Remaining to close manually: {0}" -f $absQty) -ForegroundColor Red
    exit 2
}

Write-Host ""
Write-Host "ORDER SUBMITTED" -ForegroundColor Green
Write-Host ("  id          : {0}" -f $order.id)
Write-Host ("  status      : {0}" -f $order.status)
Write-Host ("  side        : {0}" -f $order.side)
Write-Host ("  qty         : {0}" -f $order.qty)
Write-Host ("  limit_price : {0}" -f $order.limit_price)
Write-Host ("  submitted_at: {0}" -f $order.submitted_at)
if ($remaining -gt 0) {
    Write-Host ("  REMAINING (close manually): {0}" -f $remaining) -ForegroundColor Yellow
}

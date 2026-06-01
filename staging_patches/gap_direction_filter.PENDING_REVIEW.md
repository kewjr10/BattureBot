# Gap direction filter — STAGING PATCH (PENDING_REVIEW)

**Status:** PENDING_REVIEW — staging only, **NOT production.**
**Validate against 3 months of live data before promoting to production.**
**Threshold 0.3% is an initial estimate — needs calibration.**

---

## Why this is a patch and not a live edit

The `C:\Users\kewjr\BattureBot-Staging` worktree did not exist when this was
generated, and the gap filter lives in the **live swing order path** of
`swing_trading_bot_v2.py`. Project hard rules forbid editing live order paths
without coordinator sign-off, and the task itself is marked "staging only, not
production." So the change is captured here for the coordinator to apply to the
staging copy once the `develop` worktree exists — it has **not** been written
into the production `swing_trading_bot_v2.py`.

## Where it goes

In `swing_trading_bot_v2.py`, inside `_scan_market_body`, in the
`for signal in signals[:available_slots]:` entry loop. Insert the block
**immediately after the 10% confidence-threshold check** (the block ending with
the `continue` that enforces `signal.confluence_score <= _best_score * 1.10`,
around line 2177) and **before the `# FIX 4: apply structural_filter` block**
(around line 2179). At that point the signal score gate has already passed,
which is what the spec asks for ("after the signal score check passes").

## The code (adapted to this codebase's real names)

The spec's placeholder names (`planned_side`, `bars`, `today_open`, `symbol`,
`log()`) are mapped to the bot's actual symbols: `signal.action`, the daily
frame from `self.api.get_market_data` + `TechnicalAnalysis.fetch_data`,
`signal.symbol`, the module `logger`, and the existing
`_log_night_queue_pending_review` PENDING_REVIEW sink.

```python
                # ── Gap direction filter (PENDING_REVIEW — staging only) ──────
                # Skip bullish swing entries on down-gap days. A down-gap against
                # a bullish signal means the market is rejecting the setup at the
                # open. Validate against 3 months of live data before promoting
                # to production. Threshold 0.3% is an initial estimate — needs
                # calibration.
                _GAP_FILTER_THRESHOLD = 0.003  # 0.3% — configurable
                if (signal.action or "").upper() == "BUY":
                    _gap_df = None
                    try:
                        _gap_df = TechnicalAnalysis.fetch_data(
                            signal.symbol, df=self.api.get_market_data(signal.symbol)
                        )
                    except Exception as _gap_exc:
                        logger.debug(
                            f"[GAP_FILTER] {signal.symbol}: bar fetch failed "
                            f"({_gap_exc}) — gap filter skipped for this name."
                        )
                    if _gap_df is not None and len(_gap_df) >= 2:
                        _prev_close = float(_gap_df["close"].iloc[-2])
                        _today_open = float(_gap_df["open"].iloc[-1])
                        if _prev_close > 0:
                            _gap_pct = (_today_open - _prev_close) / _prev_close
                            if _gap_pct < -_GAP_FILTER_THRESHOLD:
                                _msg = (
                                    f"[GAP_FILTER] {signal.symbol} skipped — "
                                    f"down-gap {_gap_pct:.2%} against bullish "
                                    f"signal (prev_close={_prev_close:.2f}, "
                                    f"today_open={_today_open:.2f})"
                                )
                                logger.info(_msg)
                                _log_night_queue_pending_review("GAP_FILTER", _msg)
                                continue
```

## Notes on deviations from the literal spec

- **`bars.iloc[-1]["open"]` vs current price:** the daily frame's last-row
  `open` is today's session open, which is the correct gap reference. If a
  finer intraday open is wanted at scan time, swap in the intraday frame.
- **Logging sink:** uses the existing `_log_night_queue_pending_review(...)`
  helper so the skip lands in the off-peak PENDING_REVIEW queue, consistent
  with the other staged gates in this loop.
- **Failure is non-fatal:** if the bar fetch fails the entry proceeds
  unfiltered rather than crashing the scan (matches the loop's other gates).

## Calibration TODO before production promotion

- [ ] Replay ≥ 3 months of live swing entries; measure win-rate / expectancy
      delta with the filter on vs. off.
- [ ] Sweep `_GAP_FILTER_THRESHOLD` (0.1%–0.5%) for the best edge separation.
- [ ] Decide whether a symmetric up-gap-against-SELL filter is warranted.

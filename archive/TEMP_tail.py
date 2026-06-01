                            f"COMPLIANCE: Placed OCO for {symbol} "
                            f"stop={stop_price} tp={tp_price} "
                            f"parent={result.get('limit_id','')[:8]} "
                            f"stop_leg={result.get('stop_leg_id','')[:8]} "
                            f"(replaced {len(cancel_ids)} order(s))"
                        )
                        remediated += 1
                        if tracked:
                            tracked.stop_order_id    = result.get("stop_leg_id", "") or tracked.stop_order_id
                            tracked.tp_order_id      = result.get("limit_id", "")    or tracked.tp_order_id
                            tracked.stop_loss        = stop_price
                            tracked.take_profit_full = tp_price
                        # Mark both legs as present so downstream logic skips.
                        orders_by_key.setdefault(stop_key, []).append({
                            "id":         result.get("stop_leg_id", ""),
                            "symbol":     symbol,
                            "side":       close_side,
                            "type":       "stop",
                            "stop_price": str(stop_price),
                        })
                        orders_by_key.setdefault(limit_key, []).append({
                            "id":          result.get("limit_id", ""),
                            "symbol":      symbol,
                            "side":        close_side,
                            "type":        "limit",
                            "limit_price": str(tp_price),
                        })
                    except Exception as e:
                        logger.error(f"COMPLIANCE: OCO placement failed for {symbol}: {e}")
            else:
                # Both a stop and a limit are already open for this position.
                # Verify they actually cover the full qty — JPM-style state can
                # have a 102-share stop on a 476-share short with three orphan
                # limit legs, leaving 374 shares unprotected and 272+ in stale
                # bracket children. Don't auto-clean (destructive when both
                # legs exist), but loudly flag so the user can intervene.
                stop_qty_total  = sum(
                    int(float(o.get("qty") or 0)) for o in existing_stops
                )
                limit_qty_total = sum(
                    int(float(o.get("qty") or 0)) for o in existing_limits
                )
                if stop_qty_total != qty or limit_qty_total != qty:
                    ids_stops  = [
                        (o.get("id", "")[:8], int(float(o.get("qty") or 0)),
                         o.get("stop_price"))
                        for o in existing_stops
                    ]
                    ids_limits = [
                        (o.get("id", "")[:8], int(float(o.get("qty") or 0)),
                         o.get("limit_price"))
                        for o in existing_limits
                    ]
                    logger.warning(
                        f"COMPLIANCE: {symbol} partial/uneven exit coverage — "
                        f"position={qty}, stops={stop_qty_total} {ids_stops}, "
                        f"limits={limit_qty_total} {ids_limits}. "
                        f"Auto-remediation skipped (both leg types present). "
                        f"Manual cleanup recommended: cancel stale legs then "
                        f"let the scanner place a fresh full-qty OCO."
                    )

            # ── (c) Hedge check (where applicable: notional > 15% equity) ─
            notional = qty * entry_price
            if equity > 0 and notional > equity * 0.15:
                # OCC symbols embed the underlying ticker followed by 6-digit YYMMDD.
                # Detect any live option order whose symbol begins with this ticker + digit.
                has_hedge = False
                for o in live_orders:
                    osym = o.get("symbol", "") or ""
                    if (
                        osym.startswith(symbol)
                        and len(osym) > len(symbol)
                        and osym[len(symbol)].isdigit()
                    ):
                        has_hedge = True
                        break
                if not has_hedge:
                    try:
                        hedge_action = "BUY" if side == "long" else "SELL"
                        self._place_hedge(symbol, hedge_action, qty, entry_price)
                        logger.info(
                            f"COMPLIANCE: Placed missing hedge for {symbol} "
                            f"(notional ${notional:.0f} > 15% equity)"
                        )
                        remediated += 1
                    except Exception as e:
                        logger.error(f"COMPLIANCE: hedge placement failed for {symbol}: {e}")

        logger.info(
            f"COMPLIANCE SCAN: {checked} positions checked, {remediated} remediated."
        )

        # ── Stop-trail performance monitor (per-cycle hook) ──────────────
        try:
            self._update_trailing_stops(positions, orders_by_key)
        except Exception as _te:
            logger.error(f"TRAIL: _update_trailing_stops crashed (continuing): {_te}")

    # ── Stop Trail Performance Monitor ────────────────────────
    def _update_trailing_stops(self, positions: list, orders_by_key: dict) -> None:
        """
        Per-cycle trailing-stop monitor.
        For every open broker position:
          - Compute entry/current/ATR/unrealized_pct/distance-to-stop metrics
          - Track per-symbol high-water mark of unrealized P&L
          - Append a row to logs/stop_trail_log.csv
        Also detects positions that disappeared since the last cycle and
        writes a stop-out autopsy row. Never raises - failures must not
        block the compliance scan loop. ASCII-only log strings.

        Trail update frequency guard: the actual stop-tightening branch
        (placeholder here) is gated by self._last_trail_update so it
        only fires once per 30 minutes per symbol.
        """
        now_ts = time.time()
        ts_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        current_open: set = set()

        for bp in positions:
            try:
                symbol = bp.get("symbol") or (bp.get("instrument") or {}).get("symbol", "")
                if not symbol:
                    continue

                # Determine qty + side (cross-broker normalization)
                if "qty" in bp:
                    qty_signed = int(float(bp.get("qty", 0) or 0))
                    side_raw = (bp.get("side") or "").lower()
                    if side_raw in ("long", "short"):
                        side = side_raw
                    else:
                        side = "short" if qty_signed < 0 else "long"
                else:
                    long_q = int(float(bp.get("longQuantity", 0) or 0))
                    short_q = int(float(bp.get("shortQuantity", 0) or 0))
                    if short_q > 0:
                        qty_signed, side = -short_q, "short"
                    elif long_q > 0:
                        qty_signed, side = long_q, "long"
                    else:
                        continue
                if abs(qty_signed) <= 0:
                    continue

                # Entry price
                try:
                    entry_price = float(
                        bp.get("avg_entry_price")
                        or bp.get("averagePrice")
                        or 0.0
                    )
                except Exception:
                    entry_price = 0.0
                tracked = self.open_positions.get(symbol)
                if entry_price <= 0 and tracked and tracked.entry_price > 0:
                    entry_price = tracked.entry_price
                if entry_price <= 0:
                    continue

                current_open.add(symbol)

                # Current stop / TP from live broker orders, then tracked pos
                close_side = "sell" if side == "long" else "buy"
                stops = orders_by_key.get((symbol, close_side, "stop"), [])
                limits = orders_by_key.get((symbol, close_side, "limit"), [])
                current_stop = 0.0
                if stops:
                    try:
                        current_stop = float(stops[0].get("stop_price") or 0)
                    except Exception:
                        current_stop = 0.0
                if current_stop <= 0 and tracked and tracked.stop_loss > 0:
                    current_stop = tracked.stop_loss
                current_tp = 0.0
                if limits:
                    try:
                        current_tp = float(limits[0].get("limit_price") or 0)
                    except Exception:
                        current_tp = 0.0
                if current_tp <= 0 and tracked and tracked.take_profit_full > 0:
                    current_tp = tracked.take_profit_full

                # Fetch market data (close + ATR14)
                try:
                    raw_df = self.api.get_market_data(symbol)
                    df = TechnicalAnalysis.fetch_data(symbol, df=raw_df)
                except Exception as e:
                    logger.warning(f"TRAIL: {symbol} market data fetch failed: {e}")
                    df = None
                if df is None or len(df) < 14:
                    continue
                try:
                    current_price = float(df["close"].iloc[-1])
                    atr_val = float(TechnicalAnalysis.atr(df).iloc[-1])
                except Exception as e:
                    logger.warning(f"TRAIL: {symbol} price/ATR compute failed: {e}")
                    continue
                if not (current_price > 0):
                    continue
                if not (atr_val > 0):
                    atr_val = 0.0

                # Unrealized % (needed by the 2D conviction state)
                if side == "long":
                    unrealized_pct = (current_price - entry_price) / entry_price
                else:
                    unrealized_pct = (entry_price - current_price) / entry_price

                # -- Live conviction re-score (drives ATR multiplier) --
                # Re-run the same scorer used at entry on the latest bars,
                # then apply the same +0.5 macro confirmation bonus if the
                # cached macro bias agrees with this position's direction.
                # If the scorer's direction has flipped against our side, the
                # live score for this position direction is zero by definition.
                pos_dir = "BUY" if side == "long" else "SELL"
                live_score = 0.0
                live_direction = "NONE"
                score_valid = False
                try:
                    live_raw, live_direction, _live_sigs = (
                        SignalScorer.score_trending(df)
                    )
                    score_valid = True
                    if live_direction == pos_dir:
                        live_score = float(live_raw)
                        macro_bias = (
                            getattr(self, "_cycle_macro_biases", {}) or {}
                        ).get(symbol)
                        if (
                            (macro_bias == "bearish" and pos_dir == "SELL")
                            or (macro_bias == "bullish" and pos_dir == "BUY")
                        ):
                            live_score += 0.5
                except Exception as e:
                    logger.warning(f"TRAIL: {symbol} live re-score failed: {e}")
                    live_score = 0.0
                    score_valid = False

                # -- Live-score exit rule --
                # Single source of truth: the scorer drives both entry and
                # exit. Two exit conditions, both flatten via market order:
                #   (a) live_score < entry_threshold           -> SIGNAL BELOW THRESHOLD
                #   (b) live_score within +0.25 of threshold   -> THRESHOLD TIE
                # Rule 2 (tie = close): when in doubt, preserve capital and
                # take profit. Skip on score-fetch failure to avoid spurious
                # exits from transient data errors.
                if score_valid:
                    _c_bump = contrarian_monitor.contrarian_threshold_bump(symbol, 0)
                    _e_bump = execution_score.execution_threshold_bump(symbol)
                    entry_threshold = MIN_SCORE_TREND + _c_bump + _e_bump

                    _exit_reason = ""
                    if live_score < entry_threshold:
                        _exit_reason = "signal_below_threshold"
                        logger.warning(
                            f"SIGNAL BELOW THRESHOLD - exiting {symbol} "
                            f"live_score={live_score:.1f}"
                        )
                    elif (live_score - entry_threshold) <= 0.25:
                        _exit_reason = "threshold_tie"
                        logger.warning(f"THRESHOLD TIE - exiting {symbol}")

                    if _exit_reason:
                        # Cancel any resting bracket stop/TP legs so they
                        # cannot fire after the position is already flat.
                        if hasattr(self.broker, "cancel_order_by_id"):
                            for _leg in (stops + limits):
                                _oid = _leg.get("id") if isinstance(_leg, dict) else None
                                if _oid:
                                    try:
                                        self.broker.cancel_order_by_id(_oid)
                                    except Exception as _ce:
                                        logger.warning(
                                            f"TRAIL: {symbol} cancel stop/TP "
                                            f"{_oid} failed: {_ce}"
                                        )
                        # Market exit: opposite side of the open position.
                        _exit_side = "sell" if side == "long" else "buy"
                        _exit_qty = abs(qty_signed)
                        try:
                            self.broker.place_order(symbol, _exit_qty, _exit_side)
                        except Exception as _oe:
                            logger.error(
                                f"TRAIL: {symbol} market exit order failed: {_oe}"
                            )
                            continue
                        _tracked = self.open_positions.get(symbol)
                        if _tracked is not None:
                            try:
                                self._close_position(
                                    symbol, _tracked, current_price, _exit_reason,
                                )
                            except Exception as _xe:
                                logger.error(
                                    f"TRAIL: {symbol} _close_position bookkeeping "
                                    f"failed: {_xe}"
                                )
                        # Skip remaining trail bookkeeping for this position.
                        continue

                # -- Conviction state -> ATR multiplier + state label --
                conviction_state, multiplier_used, exit_reason = (
                    _live_conviction_state(
                        live_score, unrealized_pct, MIN_SCORE_TREND
                    )
                )

                # -- Sub-threshold or ambiguous (tie) conviction => exit --
                if conviction_state == "EXITING":
                    if exit_reason == "threshold_tie":
                        logger.warning(
                            f"THRESHOLD TIE - closing {symbol} "
                            f"score={live_score:.2f} "
                            f"threshold={MIN_SCORE_TREND:.2f} band=+/-0.25"
                        )
                    else:
                        logger.warning(
                            f"SIGNAL BELOW THRESHOLD - exiting {symbol} "
                            f"live_score={live_score:.1f} "
                            f"threshold={MIN_SCORE_TREND:.1f}"
                        )
                    self._market_close_for_signal_exit(
                        symbol=symbol,
                        side=side,
                        qty=abs(qty_signed),
                        current_price=current_price,
                        orders_by_key=orders_by_key,
                    )

                # High-water mark: best unrealized_pct seen for this position
                hwm = self._high_water_marks.get(symbol)
                if hwm is None or unrealized_pct > hwm.get("pct", float("-inf")):
                    hwm = {"price": current_price, "pct": unrealized_pct}
                    self._high_water_marks[symbol] = hwm

                # Pullback from HWM in % of entry (always >= 0)
                if side == "long":
                    pullback_dollars = max(0.0, hwm["price"] - current_price)
                else:
                    pullback_dollars = max(0.0, current_price - hwm["price"])
                pullback_from_hwm_pct = (
                    pullback_dollars / entry_price if entry_price > 0 else 0.0
                )

                # Distance to stop
                if current_stop > 0:
                    dist_dollars = abs(current_price - current_stop)
                    distance_to_stop_pct = dist_dollars / current_price
                    distance_to_stop_atr = (
                        dist_dollars / atr_val if atr_val > 0 else 0.0
                    )
                else:
                    distance_to_stop_pct = 0.0
                    distance_to_stop_atr = 0.0

                # Desired stop from live multiplier (HWM-anchored trail).
                # Stored on the snapshot for the stop-tightening branch
                # (gated by the 30-min guard) to consume. Zeroed out when
                # EXITING since the position is being market-closed.
                if conviction_state == "EXITING" or atr_val <= 0:
                    desired_stop = 0.0
                elif side == "long":
                    desired_stop = hwm["price"] - multiplier_used * atr_val
                else:
                    desired_stop = hwm["price"] + multiplier_used * atr_val

                # -- Break-even hard floor (Rule 1) --
                # A previously-profitable trade (HWM moved past entry) must
                # never have a stop worse than break-even (entry +/- exit
                # fees). Applied every cycle regardless of conviction_state;
                # only kicks in when a stop is queued (desired_stop > 0).
                was_profitable = (
                    (side == "long" and hwm["price"] > entry_price)
                    or (side == "short" and hwm["price"] < entry_price)
                )
                if was_profitable and desired_stop > 0:
                    break_even, fee_per_share = _break_even_price(
                        entry_price, abs(qty_signed), side
                    )
                    pre_clamp = desired_stop
                    if side == "long":
                        desired_stop = max(desired_stop, break_even)
                    else:
                        desired_stop = min(desired_stop, break_even)
                    if desired_stop != pre_clamp:
                        logger.info(
                            f"TRAIL: {symbol} Break-even floor: "
                            f"entry={entry_price:.2f} "
                            f"fees={fee_per_share:.4f}/sh "
                            f"break_even={break_even:.2f} "
                            f"(stop clamped from {pre_clamp:.2f} to "
                            f"{desired_stop:.2f})"
                        )

                # Rule 1: break-even floor on the broker-side trail.
                # If the position has been profitable (hwm["pct"] > 0),
                # the proposed stop is clamped at the round-trip-fee-adjusted
                # break-even price so a winning trade can never trail back
                # into a loss after fees.
                if desired_stop > 0 and hwm.get("pct", 0.0) > 0 and entry_price > 0:
                    _action = "BUY" if side == "long" else "SELL"
                    desired_stop = self._floor_at_break_even(
                        entry_price, abs(qty_signed), True, _action, desired_stop,
                    )

                # Append trail log row (ASCII-only)
                _append_stop_log_row(
                    _STOP_TRAIL_LOG_PATH,
                    _STOP_TRAIL_HEADER,
                    [
                        ts_str, symbol, side,
                        f"{entry_price:.4f}", f"{current_price:.4f}",
                        f"{unrealized_pct:.6f}", f"{current_stop:.4f}",
                        f"{distance_to_stop_pct:.6f}",
                        f"{distance_to_stop_atr:.4f}",
                        f"{hwm['price']:.4f}",
                        f"{pullback_from_hwm_pct:.6f}",
                        f"{live_score:.4f}",
                        f"{multiplier_used:.4f}",
                        conviction_state,
                    ],
                )

                # Refresh snapshot for next-cycle autopsy detection
                self._position_snapshot[symbol] = {
                    "entry_price": entry_price,
                    "side": side,
                    "current_price": current_price,
                    "current_stop": current_stop,
                    "current_tp": current_tp,
                    "atr": atr_val,
                    "hwm_price": hwm["price"],
                    "hwm_pct": hwm["pct"],
                    "unrealized_pct": unrealized_pct,
                    "live_score": live_score,
                    "multiplier_used": multiplier_used,
                    "conviction_state": conviction_state,
                    "desired_stop": desired_stop,
                }

                # -- 30-min per-symbol guard for trailing-stop adjustments --
                # The actual cancel/replace stop-tightening lives in a
                # separate task; this gate is the shared throttle.
                last_upd = self._last_trail_update.get(symbol, 0.0)
                if now_ts - last_upd >= 1800.0:
                    # Stop-tightening hook (placeholder). When implemented,
                    # tightening logic goes inside this guarded block.
                    self._last_trail_update[symbol] = now_ts

            except Exception as e:
                logger.warning(f"TRAIL: per-position update failed: {e}")

        # -- Stop-out autopsy: symbols that vanished since last cycle --
        vanished = set(self._position_snapshot.keys()) - current_open
        for symbol in list(vanished):
            try:
                snap = self._position_snapshot.pop(symbol, None)
                hwm_meta = self._high_water_marks.pop(symbol, None)
                self._last_trail_update.pop(symbol, None)
                if snap:
                    self._autopsy_stop_out(symbol, snap, hwm_meta, ts_str)
            except Exception as e:
                logger.warning(f"AUTOPSY: {symbol} autopsy failed: {e}")

    def _autopsy_stop_out(
        self,
        symbol: str,
        snap: dict,
        hwm_meta: Optional[dict],
        ts_str: str,
    ) -> None:
        """
        Write a stop-out autopsy row for a position that closed since the
        last cycle. Uses last-known snapshot as a best-effort exit proxy.
        ASCII-only output. Never raises.
        """
        try:
            entry_price = float(snap.get("entry_price", 0.0))
            side = snap.get("side", "long")
            exit_price = float(snap.get("current_price", 0.0))
            current_stop = float(snap.get("current_stop", 0.0))
            current_tp = float(snap.get("current_tp", 0.0))
            atr_val = float(snap.get("atr", 0.0))
            hwm_price = float(
                snap.get("hwm_price", entry_price)
                if (hwm_meta is None) else hwm_meta.get("price", entry_price)
            )
            hwm_pct = float(
                snap.get("hwm_pct", 0.0)
                if (hwm_meta is None) else hwm_meta.get("pct", 0.0)
            )

            if entry_price <= 0 or exit_price <= 0:
                logger.info(
                    f"AUTOPSY: {symbol} skipped - missing entry/exit price."
                )
                return

            # Exit type classification (0.5% slack for slippage)
            if side == "long":
                entry_to_exit_pct = (exit_price - entry_price) / entry_price
                gave_back_dollars = max(0.0, hwm_price - exit_price)
                if current_stop > 0 and exit_price <= current_stop * 1.005:
                    exit_type = "stop"
                elif current_tp > 0 and exit_price >= current_tp * 0.995:
                    exit_type = "tp"
                else:
                    exit_type = "manual"
            else:
                entry_to_exit_pct = (entry_price - exit_price) / entry_price
                gave_back_dollars = max(0.0, exit_price - hwm_price)
                if current_stop > 0 and exit_price >= current_stop * 0.995:
                    exit_type = "stop"
                elif current_tp > 0 and exit_price <= current_tp * 1.005:
                    exit_type = "tp"
                else:
                    exit_type = "manual"

            # Verdict: gave_back (dollars) compared to ATR multiples
            if atr_val > 0:
                ratio = gave_back_dollars / atr_val
                if ratio < 0.5:
                    verdict = "TOO_TIGHT"
                elif ratio <= 2.0:
                    verdict = "GOOD"
                else:
                    verdict = "TOO_LOOSE"
            else:
                verdict = "UNKNOWN"

            # gave_back_pct field stores dollars (per task formula "hwm - exit")
            _append_stop_log_row(
                _STOP_AUTOPSY_LOG_PATH,
                _STOP_AUTOPSY_HEADER,
                [
                    ts_str, symbol,
                    f"{entry_price:.4f}", f"{exit_price:.4f}", exit_type,
                    f"{entry_to_exit_pct:.6f}", f"{hwm_pct:.6f}",
                    f"{gave_back_dollars:.4f}", verdict,
                ],
            )

            logger.info(
                f"STOP AUTOPSY {symbol}: entry={entry_price:.2f} "
                f"exit={exit_price:.2f} HWM={hwm_price:.2f} "
                f"gave_back={gave_back_dollars:.2f} verdict={verdict}"
            )
        except Exception as e:
            logger.error(f"AUTOPSY: {symbol} write failed: {e}")

    # -- Signal-driven market exit (sub-threshold conviction) --
    def _market_close_for_signal_exit(
        self,
        symbol: str,
        side: str,
        qty: int,
        current_price: float,
        orders_by_key: dict,
    ) -> None:
        """
        Place a market close when live conviction has dropped below the
        entry threshold. Cancels any live OCO exit-side legs first to
        release qty reservation, then submits a market close. For tracked
        positions, calls _close_position for trade-log + daily P&L
        bookkeeping. Best-effort; never raises. ASCII-only log strings.
        """
        if qty <= 0:
            return
        close_side = "sell" if side == "long" else "buy"
        try:
            # Cancel live exit-side legs (stop + limit) to free qty
            existing_stops = orders_by_key.get((symbol, close_side, "stop"), [])
            existing_limits = orders_by_key.get((symbol, close_side, "limit"), [])
            to_cancel = [
                o for o in (existing_stops + existing_limits) if o.get("id")
            ]
            if to_cancel and hasattr(self.broker, "cancel_order_by_id"):
                for o in to_cancel:
                    oid = o.get("id", "")
                    try:
                        self.broker.cancel_order_by_id(oid)
                    except Exception as _ce:
                        logger.warning(
                            f"SIGNAL EXIT: {symbol} cancel {oid[:8]} "
                            f"failed (continuing): {_ce}"
                        )
                if hasattr(self.broker, "wait_for_qty_available"):
                    try:
                        self.broker.wait_for_qty_available(symbol, max_wait=5.0)
                    except Exception:
                        pass

            # Submit market close
            result = self.broker.place_order(symbol, qty, close_side, "market")
            status = (result.get("status") or "").lower()
            fill_price = 0.0
            try:
                fill_price = float(result.get("filled_avg_price") or 0.0)
            except Exception:
                fill_price = 0.0
            ok_statuses = (
                "filled", "accepted", "new", "pending_new", "simulated",
            )
            if status not in ok_statuses:
                logger.error(
                    f"SIGNAL EXIT: {symbol} market close returned "
                    f"status={status!r} - manual intervention recommended."
                )
                return
            logger.info(
                f"SIGNAL EXIT: {symbol} market {close_side} x{qty} submitted "
                f"(status={status}, fill={fill_price:.2f}, "
                f"cancelled_legs={len(to_cancel)})"
            )

            # Trade-log + daily P&L bookkeeping for tracked positions
            tracked = self.open_positions.get(symbol)
            if tracked:
                exit_price = fill_price if fill_price > 0 else current_price
                try:
                    self._close_position(
                        symbol, tracked, exit_price, "signal_below_threshold"
                    )
                except Exception as _le:
                    logger.warning(
                        f"SIGNAL EXIT: {symbol} _close_position bookkeeping "
                        f"failed (broker exit still placed): {_le}"
                    )
        except Exception as e:
            logger.error(f"SIGNAL EXIT: {symbol} fatal: {e}")

    # -- Stop calibration report (on-demand) --
    def _stop_calibration_report(self) -> Optional[str]:
        """
        Read stop_autopsy_log.csv and write a calibration summary to
        logs/stop_calibration_report.txt (overwriting each call).
        Returns the report path on success, None otherwise. ASCII-only.
        """
        try:
            if not os.path.exists(_STOP_AUTOPSY_LOG_PATH):
                logger.info("CALIBRATION: no autopsy log yet - report skipped.")
                return None

            rows: list = []
            with open(
                _STOP_AUTOPSY_LOG_PATH, "r", encoding="utf-8", newline=""
            ) as fh:
                reader = csv.DictReader(fh)
                for r in reader:
                    rows.append(r)
            if not rows:
                logger.info("CALIBRATION: autopsy log empty - report skipped.")
                return None

            total = len(rows)
            buckets: dict = {
                "TOO_TIGHT": [], "GOOD": [], "TOO_LOOSE": [], "UNKNOWN": [],
            }
            for r in rows:
                v = (r.get("stop_tightness_verdict") or "UNKNOWN").strip()
                if v not in buckets:
                    buckets[v] = []
                try:
                    gbp = float(r.get("gave_back_pct", 0.0) or 0.0)
                except Exception:
                    gbp = 0.0
                buckets[v].append(gbp)

            pct = {k: (100.0 * len(v) / total) for k, v in buckets.items()}
            avg = {k: (sum(v) / len(v)) if v else 0.0 for k, v in buckets.items()}

            too_tight_pct = pct.get("TOO_TIGHT", 0.0)
            too_loose_pct = pct.get("TOO_LOOSE", 0.0)
            if too_tight_pct > 40.0:
                recommendation = (
                    f"Loosen stops: ATR multiplier +0.25x "
                    f"({too_tight_pct:.0f}% of stops were TOO_TIGHT)."
                )
            elif too_loose_pct > 40.0:
                recommendation = (
                    f"Tighten stops: ATR multiplier -0.25x "
                    f"({too_loose_pct:.0f}% of stops were TOO_LOOSE)."
                )
            else:
                recommendation = (
                    "Stops appear well-calibrated. No change recommended."
                )

            lines = [
                "Stop Calibration Report",
                "=======================",
                f"Generated:    {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                f"Sample size:  {total} stop-out events",
                f"Source file:  {_STOP_AUTOPSY_LOG_PATH}",
                "",
                "Verdict distribution:",
                f"  TOO_TIGHT:  {len(buckets['TOO_TIGHT']):>4d}  ({pct['TOO_TIGHT']:5.1f}%)",
                f"  GOOD:       {len(buckets['GOOD']):>4d}  ({pct['GOOD']:5.1f}%)",
                f"  TOO_LOOSE:  {len(buckets['TOO_LOOSE']):>4d}  ({pct['TOO_LOOSE']:5.1f}%)",
                f"  UNKNOWN:    {len(buckets['UNKNOWN']):>4d}  ({pct['UNKNOWN']:5.1f}%)",
                "",
                "Average gave_back (dollars) by verdict:",
                f"  TOO_TIGHT:  {avg['TOO_TIGHT']:.2f}",
                f"  GOOD:       {avg['GOOD']:.2f}",
                f"  TOO_LOOSE:  {avg['TOO_LOOSE']:.2f}",
                "",
                f"Current ATR_MULT_STOP:  {ATR_MULT_STOP}",
                f"Recommendation:         {recommendation}",
                "",
            ]

            os.makedirs(os.path.dirname(_STOP_CALIBRATION_REPORT_PATH), exist_ok=True)
            with open(_STOP_CALIBRATION_REPORT_PATH, "w", encoding="utf-8") as fh:
                fh.write("\n".join(lines))
            logger.info(
                f"CALIBRATION: report written to {_STOP_CALIBRATION_REPORT_PATH} "
                f"(n={total}, too_tight={too_tight_pct:.1f}%, "
                f"too_loose={too_loose_pct:.1f}%)"
            )
            return _STOP_CALIBRATION_REPORT_PATH
        except Exception as e:
            logger.error(f"CALIBRATION: report failed: {e}")
            return None

    # ── Break-even price (Alpaca equity round-trip fees) ──────
    @staticmethod
    def _break_even_price(entry_price: float, qty: int, side: str) -> float:
        """Round-trip-fee-adjusted break-even price for an Alpaca equity trade.

        Alpaca equities have no commission. Regulatory fees fire on the
        SELL leg of the round trip:
          - FINRA TAF: $0.000119 / share, capped at $5.95 per order.
          - SEC fee:   $0.0000278 x notional (approximated with entry_price).

        For a long, the sell leg is the exit -> stop must be HIGHER than
        entry by fees-per-share to break even after exit fees.
        For a short, the sell leg is the entry -> stop (buy-back) must be
        LOWER than entry by fees-per-share to recover entry-leg fees.

        `side` accepts "BUY"/"long" for long and "SELL"/"short" for short.
        Returns entry_price unchanged for invalid inputs.
        """
        if entry_price <= 0 or qty <= 0:
            return entry_price
        taf = min(0.000119 * qty, 5.95)
        sec_fee = 0.0000278 * entry_price * qty
        fees_per_share = (taf + sec_fee) / qty
        if side in ("BUY", "long"):
            return round(entry_price + fees_per_share, 4)
        if side in ("SELL", "short"):
            return round(entry_price - fees_per_share, 4)
        return entry_price

    # ── Stop floor: profitable trades never become losses ─────
    @staticmethod
    def _floor_at_break_even(
        entry_price: float,
        qty: int,
        was_profitable: bool,
        action: str,
        proposed_stop: float,
    ) -> float:
        """Clamp a proposed stop to the break-even floor once a position
        has been profitable. The floor is `_break_even_price` (entry plus
        round-trip fees per share for longs, entry minus for shorts), not
        raw entry, so a touch-the-stop exit nets at least breakeven after
        regulatory fees. Returns proposed_stop unchanged for never-
        profitable trades or invalid inputs.
        """
        if proposed_stop <= 0 or entry_price <= 0 or qty <= 0 or not was_profitable:
            return proposed_stop
        be = SwingTradingBot._break_even_price(entry_price, qty, action)
        if action == "BUY":
            return max(proposed_stop, be)
        return min(proposed_stop, be)

    # ── Position close helper ─────────────────────────────────
    def _close_position(self, symbol: str, pos: "Position", exit_price: float, exit_reason: str) -> None:
        """Log trade, update daily P&L, delete from open_positions, check circuit breaker."""
        if pos.action == "BUY":
            pnl = (exit_price - pos.entry_price) * pos.position_size
            pnl_pct = (exit_price - pos.entry_price) / pos.entry_price if pos.entry_price else 0.0
        else:
            pnl = (pos.entry_price - exit_price) * pos.position_size
            pnl_pct = (pos.entry_price - exit_price) / pos.entry_price if pos.entry_price else 0.0

        today = date.today()
        hold_days = (today - pos.entry_time.date()).days

        log_trade({
            "date":                  today.isoformat(),
            "symbol":                symbol,
            "layer":                 "SWING",
            "entry_date":            pos.entry_time.date().isoformat(),
            "exit_date":             today.isoformat(),
            "entry_price":           pos.entry_price,
            "exit_price":            exit_price,
            "pnl":                   round(pnl, 2),
            "pnl_pct":               round(pnl_pct, 4),
            "exit_reason":           exit_reason,
            "signals_at_entry":      pos.signals_at_entry,
            "macro_state_at_entry":  pos.macro_state_at_entry,
            "score":                 pos.score,
            "hold_days":             hold_days,
        })

        notifier.send_alert(
            f"TRADE EXIT: {symbol} {pos.action} x{pos.position_size} | "
            f"Reason: {exit_reason} | Exit: ${exit_price:.2f} | "
            f"Entry: ${pos.entry_price:.2f} | P&L: ${pnl:+.2f} ({pnl_pct*100:+.1f}%)",
            "CRITICAL",
        )

        self.daily_realized_pnl += pnl
        del self.open_positions[symbol]

        # Portfolio daily loss circuit breaker (-5% of starting equity)
        if (
            self.daily_start_equity > 0
            and self.daily_realized_pnl < -0.05 * self.daily_start_equity
            and not self.daily_halt
        ):
            self.daily_halt = True
            msg = (
                f"Daily loss limit hit: realized P&L {self.daily_realized_pnl:+.2f} "
                f"({self.daily_realized_pnl / self.daily_start_equity * 100:.1f}% of "
                f"starting equity {self.daily_start_equity:.2f}). "
                "Halting new entries for remainder of day."
            )
            logger.warning(msg)
            notifier.send_alert(msg, "CRITICAL")

    # ── Stop Order Cancel+Replace Helper (Fix 1) ─────────────
    def _update_stop_order(self, pos: "Position", symbol: str) -> None:
        """Cancel the active GTC stop order and resubmit at the updated pos.stop_loss price.
        Wraps everything in try/except; logs WARNING on failure but never aborts monitoring."""
        if not pos.stop_order_id:
            return
        # Broker may not expose these methods (e.g. SchwabBroker in LIVE mode).
        # Skip silently rather than AttributeError-crash monitor_positions.
        if not (hasattr(self.broker, "cancel_order_by_id")
                and hasattr(self.broker, "submit_stop_order")):
            logger.debug(
                f"{symbol}: broker lacks cancel_order_by_id/submit_stop_order — "
                f"stop order update skipped (in-memory pos.stop_loss still tracked)."
            )
            return
        try:
            self.broker.cancel_order_by_id(pos.stop_order_id)
            side = "sell" if pos.action == "BUY" else "buy"
            new_order = self.broker.submit_stop_order(
                symbol=symbol,
                qty=pos.position_size,
                side=side,
                stop_price=round(pos.stop_loss, 2),
                time_in_force="gtc",
            )
            pos.stop_order_id = new_order.get("id", "") or ""
            logger.info(
                f"{symbol}: Broker stop order updated → {pos.stop_loss:.2f} "
                f"(new order id={pos.stop_order_id})"
            )
        except Exception as _e:
            logger.warning(
                f"{symbol}: cancel+replace stop order failed — broker stop unchanged: {_e}"
            )

    # ── Options Hedge Helper ──────────────────────────────────
    def _place_hedge(self, symbol: str, action: str, shares: int, entry_price: float):
        """
        Buy a protective option when a position is large.
        action = "BUY"  → buy OTM put  (protects long)
        action = "SELL" → buy OTM call (protects short)
        """
        contracts = shares // 100
        if contracts < 1:
            return  # Too small to hedge

        option_type = "put" if action == "BUY" else "call"

        # Strike: 5% OTM
        if option_type == "call":
            strike = round(entry_price * 1.05, 2)
        else:
            strike = round(entry_price * 0.95, 2)

        # Nearest monthly expiry >= 30 DTE
        from datetime import date, timedelta
        today = date.today()
        target = today + timedelta(days=30)
        # Find the third Friday of target month (standard monthly expiry)
        y, m = target.year, target.month
        first_day = date(y, m, 1)
        # third Friday: find first Friday, add 14 days
        days_to_friday = (4 - first_day.weekday()) % 7  # Friday = weekday 4
        third_friday = first_day + timedelta(days=days_to_friday + 14)
        if third_friday < target:  # too close, use next month
            m2 = m % 12 + 1
            y2 = y + (1 if m == 12 else 0)
            first_day2 = date(y2, m2, 1)
            days_to_friday2 = (4 - first_day2.weekday()) % 7
            third_friday = first_day2 + timedelta(days=days_to_friday2 + 14)

        expiry_str = third_friday.strftime("%Y-%m-%d")

        # SchwabBroker (LIVE mode) does not implement submit_options_order.
        # Skip the hedge rather than crash _scan_market_body / compliance scan.
        if not hasattr(self.broker, "submit_options_order"):
            logger.warning(
                f"HEDGE skipped for {symbol}: broker lacks submit_options_order. "
                f"({shares} sh {action}, notional ${shares * entry_price:.0f} — "
                f"position is unhedged.)"
            )
            return

        try:
            # Constructed OCC symbols (SYMBOL+YYMMDD+C/P+strike*1000) fail with
            # 422 "asset not found" when the strike isn't a real contract
            # (most equity options trade at $1/$2.50/$5 increments, so 5%-OTM
            # values like 48.46 don't exist). Look up real contracts instead.
            if not hasattr(self.broker, "get_option_contracts"):
                logger.warning(
                    f"HEDGE skipped for {symbol}: broker lacks get_option_contracts. "
                    f"({shares} sh {action}, notional ${shares * entry_price:.0f} — unhedged.)"
                )
                return

            # Search ~3 weeks of expiries around the target third Friday and
            # ~15% strike range around the 5%-OTM target.
            from datetime import timedelta as _td
            min_expiry = (third_friday - _td(days=14)).strftime("%Y-%m-%d")
            max_expiry = (third_friday + _td(days=21)).strftime("%Y-%m-%d")
            min_strike = round(strike * 0.85, 2)
            max_strike = round(strike * 1.15, 2)

            contracts_list = self.broker.get_option_contracts(
                underlying=symbol,
                option_type=option_type,
                min_strike=min_strike,
                max_strike=max_strike,
                min_expiry=min_expiry,
                max_expiry=max_expiry,
            )
            # Keep only tradable, then pick closest strike, then nearest expiry.
            target_expiry_str = third_friday.strftime("%Y-%m-%d")
            tradable = [
                c for c in contracts_list
                if c.get("tradable", True) and c.get("status") == "active"
            ]
            if not tradable:
                logger.warning(
                    f"HEDGE skipped for {symbol}: no tradable {option_type} contracts "
                    f"in strike [{min_strike}, {max_strike}] expiry [{min_expiry}, {max_expiry}]"
                )
                return

            def _rank(c):
                strike_dist = abs(float(c.get("strike_price", 0)) - strike)
                expiry_dist = abs(
                    (date.fromisoformat(c["expiration_date"]) -
                     date.fromisoformat(target_expiry_str)).days
                )
                return (strike_dist, expiry_dist)

            tradable.sort(key=_rank)
            chosen = tradable[0]
            occ = chosen["symbol"]

            self.broker.submit_options_order(
                occ_symbol=occ,
                qty=contracts,
                side="buy",
                order_type="market",
                time_in_force="day",
            )
            logger.info(
                f"HEDGE placed: {contracts}x {occ} "
                f"(strike {chosen.get('strike_price')} expiry {chosen.get('expiration_date')}) "
                f"{option_type.upper()} hedge for {shares} {symbol} {action} @ {entry_price:.2f}"
            )
        except Exception as e:
            logger.warning(f"HEDGE failed for {symbol}: {e}")

    # ── Position Monitor ──────────────────────────────────────
    def monitor_positions(self):
        """
        Daily-bar monitor: close-based stops, scale-in (days 1-3),
        time stop (day 30), partial/full targets on daily high/low.
        """
        if not self.open_positions:
            return

        logger.info(f"Monitoring {len(self.open_positions)} position(s)...")
        today = date.today()

        for symbol, pos in list(self.open_positions.items()):
            try:
                raw_df = self.api.get_market_data(symbol)
                df = TechnicalAnalysis.fetch_data(symbol, df=raw_df)
                if df is None:
                    continue

                # Most recent completed daily bar
                close   = float(df["close"].iloc[-1])
                high    = float(df["high"].iloc[-1])
                low     = float(df["low"].iloc[-1])
                atr_val = float(TechnicalAnalysis.atr(df).iloc[-1])
                hold_days = (today - pos.entry_time.date()).days

                # ── Scale-in: add second half within 3 trading days ──────────
                if not pos.scale_in_done:
                    confirmed = (
                        (pos.action == "BUY"  and close > pos.entry_price) or
                        (pos.action == "SELL" and close < pos.entry_price)
                    )
                    if hold_days <= 3 and confirmed:
                        logger.info(
                            f"{symbol}: Scale-in confirmed day {hold_days} — "
                            f"adding {pos.half_shares} shares @ {close:.2f}"
                        )
                        pos.position_size += pos.half_shares
                        # FIX 3: submit scale-in market order to broker; revert on failure
                        _scale_side = "buy" if pos.action == "BUY" else "sell"
                        try:
                            _scale_result = self.broker.place_order(
                                symbol, pos.half_shares, _scale_side
                            )
                            if _scale_result.get("status") not in (
                                "filled", "accepted", "new", "pending_new", "simulated"
                            ):
                                raise ValueError(
                                    f"Unexpected status: {_scale_result.get('status')}"
                                )
                            logger.info(
                                f"{symbol}: Scale-in order placed — "
                                f"{pos.half_shares} shares {_scale_side}"
                            )
                        except Exception as _scale_err:
                            pos.position_size -= pos.half_shares
                            logger.warning(
                                f"{symbol}: Scale-in broker order failed — "
                                f"position_size reverted to {pos.position_size}: {_scale_err}"
                            )
                        pos.scale_in_done = True
                    elif hold_days > 3:
                        pos.scale_in_done = True  # window closed; stay at half size

                # ── Change 3: track highest close for graduated trailing stop ──
                if pos.highest_close == 0.0:
                    pos.highest_close = pos.entry_price
                if pos.action == "BUY" and close > pos.highest_close:
                    pos.highest_close = close
                elif pos.action == "SELL" and close < pos.highest_close:
                    pos.highest_close = close

                # Entry-floor flag: once the position has been profitable at
                # any point, every stop update is clamped to entry_price.
                # Profitable trades never become losses (Rule 1).
                _was_profitable = (
                    (pos.action == "BUY"  and pos.highest_close > pos.entry_price) or
                    (pos.action == "SELL" and pos.highest_close < pos.entry_price)
                )

                # Pre-iteration clamp: in case anything else mutated stop_loss
                # before this cycle (e.g., compliance scan, trailing branch),
                # re-assert the floor so downstream effective_stop math is safe.
                pos.stop_loss = self._floor_at_break_even(
                    pos.entry_price, pos.position_size,
                    _was_profitable, pos.action, pos.stop_loss,
                )

                # ── Time stop ────────────────────────────────────────────────
                if hold_days >= TIME_STOP_DAYS:
                    logger.info(
                        f"{symbol}: Time stop hit on day {hold_days} @ {close:.2f} — closing flat."
                    )
                    self._close_position(symbol, pos, close, "time_stop")
                    continue

                # ── Change 2: 3-bar dead-money exit ──────────────────────────
                if hold_days == 3 and not pos.partial_exited:
                    no_move = (
                        (pos.action == "BUY"  and close <= pos.entry_price) or
                        (pos.action == "SELL" and close >= pos.entry_price)
                    )
                    if no_move:
                        logger.info(f"{symbol}: 3-bar dead-money exit @ {close:.2f}")
                        self._close_position(symbol, pos, close, "dead_money")
                        continue

                if pos.action == "BUY":
                    # Breakeven trail after +3%
                    pct_gain = (close - pos.entry_price) / pos.entry_price
                    if pct_gain >= 0.03 and pos.stop_loss < pos.entry_price:
                        pos.stop_loss = self._floor_at_break_even(
                            pos.entry_price, pos.position_size,
                            _was_profitable, pos.action, pos.entry_price,
                        )
                        logger.info(f"{symbol}: Stop trailed to breakeven @ {pos.stop_loss:.2f}")
                        self._update_stop_order(pos, symbol)  # Fix 1

                    # Change 1: partial TP → stop at BE+0.5% (guaranteed winner)
                    if not pos.partial_exited and high >= pos.take_profit_partial:
                        logger.info(f"{symbol}: Partial target hit @ {pos.take_profit_partial:.2f}")
                        pos.partial_exited = True
                        pos.stop_loss = self._floor_at_break_even(
                            pos.entry_price, pos.position_size,
                            _was_profitable, pos.action,
                            round(pos.entry_price * 1.005, 2),
                        )
                        logger.info(f"{symbol}: Stop moved to BE+0.5% @ {pos.stop_loss:.2f}")
                        self._update_stop_order(pos, symbol)  # Fix 1

                    # Change 3: graduated trailing stop from highest close
                    grad_gain = (pos.highest_close - pos.entry_price) / pos.entry_price
                    if grad_gain >= 1.0:
                        _trail_pct = 0.10
                    elif grad_gain >= 0.5:
                        _trail_pct = 0.15
                    else:
                        _trail_pct = 0.20
                    grad_trail_stop = pos.highest_close * (1.0 - _trail_pct)

                    # Close-based stop: higher of hard stop_loss and graduated trail
                    effective_stop = max(pos.stop_loss, grad_trail_stop)
                    if close <= effective_stop:
                        reason = "grad_trail_stop" if grad_trail_stop > pos.stop_loss else "stop_loss"
                        logger.info(
                            f"{symbol}: {reason} hit @ close={close:.2f} "
                            f"(stop={pos.stop_loss:.2f}, grad={grad_trail_stop:.2f})"
                        )
                        self._close_position(symbol, pos, close, reason)
                        continue

                    # Full target on daily high (12%)
                    if high >= pos.take_profit_full:
                        logger.info(f"{symbol}: Full target hit @ {pos.take_profit_full:.2f} — closing.")
                        self._close_position(symbol, pos, pos.take_profit_full, "full_tp")
                        continue

                else:  # SELL / short
                    pct_gain = (pos.entry_price - close) / pos.entry_price
                    if pct_gain >= 0.03 and pos.stop_loss > pos.entry_price:
                        pos.stop_loss = self._floor_at_break_even(
                            pos.entry_price, pos.position_size,
                            _was_profitable, pos.action, pos.entry_price,
                        )
                        logger.info(f"{symbol}: Short stop trailed to breakeven @ {pos.stop_loss:.2f}")
                        self._update_stop_order(pos, symbol)  # Fix 1

                    # Change 1: short partial TP → stop at BE-0.5%
                    if not pos.partial_exited and low <= pos.take_profit_partial:
                        logger.info(f"{symbol}: Short partial target hit @ {pos.take_profit_partial:.2f}")
                        pos.partial_exited = True
                        pos.stop_loss = self._floor_at_break_even(
                            pos.entry_price, pos.position_size,
                            _was_profitable, pos.action,
                            round(pos.entry_price * 0.995, 2),
                        )
                        logger.info(f"{symbol}: Short stop moved to BE-0.5% @ {pos.stop_loss:.2f}")
                        self._update_stop_order(pos, symbol)  # Fix 1

                    # Change 3: graduated trailing stop for shorts (from lowest close)
                    short_gain = (pos.entry_price - pos.highest_close) / pos.entry_price
                    if short_gain >= 1.0:
                        _trail_pct = 0.10
                    elif short_gain >= 0.5:
                        _trail_pct = 0.15
                    else:
                        _trail_pct = 0.20
                    grad_trail_stop_s = pos.highest_close * (1.0 + _trail_pct)

                    effective_stop_s = min(pos.stop_loss, grad_trail_stop_s)
                    if close >= effective_stop_s:
                        reason = "grad_trail_stop" if grad_trail_stop_s < pos.stop_loss else "stop_loss"
                        logger.info(f"{symbol}: Short {reason} hit @ close={close:.2f} — closing.")
                        self._close_position(symbol, pos, close, reason)
                        continue

                    if low <= pos.take_profit_full:
                        logger.info(f"{symbol}: Short full target hit @ {pos.take_profit_full:.2f} — closing.")
                        self._close_position(symbol, pos, pos.take_profit_full, "full_tp")
                        continue

            except Exception as e:
                logger.error(f"Monitor error for {symbol}: {e}")

        # ── HOLD exit monitoring ─────────────────────────────────────────────
        try:
            self._monitor_hold_exits()
        except Exception as e:
            logger.error(f"HOLD monitor wrapper error: {e}")

    # ── HOLD exit monitoring ─────────────────────────────────
    def _monitor_hold_exits(self) -> None:
        """
        Check HOLD positions for graduated trailing stop and SPY bear-streak exit.
        Called from monitor_positions() each cycle.
        """
        if not self.hold_positions:
            return

        # Update SPY bear streak
        try:
            spy_df = yf.download("SPY", period="2mo", interval="1d",
                                 progress=False, auto_adjust=True)
            if not spy_df.empty:
                if isinstance(spy_df.columns, pd.MultiIndex):
                    spy_df.columns = [c[0].lower() for c in spy_df.columns]
                else:
                    spy_df.columns = [c.lower() for c in spy_df.columns]
                spy_close = spy_df["close"].dropna()
                if len(spy_close) >= 2:
                    spy_bull = spy_close.iloc[-1] > spy_close.ewm(span=20).mean().iloc[-1]
                    if not spy_bull:
                        self._hold_spy_bear_streak += 1
                    else:
                        self._hold_spy_bear_streak = 0
        except Exception as e:
            logger.warning(f"HOLD SPY bear streak update failed: {e}")

        to_close = []
        for symbol, pos in list(self.hold_positions.items()):
            try:
                current_df = yf.download(symbol, period="5d", interval="1d",
                                         progress=False, auto_adjust=True)
                if current_df.empty:
                    continue
                if isinstance(current_df.columns, pd.MultiIndex):
                    current_df.columns = [c[0].lower() for c in current_df.columns]
                else:
                    current_df.columns = [c.lower() for c in current_df.columns]
                current = float(current_df["close"].iloc[-1])
                entry   = float(pos.get("entry_price", current))
                qty     = int(pos.get("qty", 1))
                highest = float(pos.get("highest_close", entry))

                # Update highest close
                if current > highest:
                    pos["highest_close"] = current
                    highest = current
                    _save_hold_positions(self.hold_positions)

                # Graduated trailing stop: 20% → 15% → 10% based on gain tier
                gain = (highest - entry) / entry if entry else 0.0
                if gain >= 1.0:
                    trail_pct = 0.10
                elif gain >= 0.5:
                    trail_pct = 0.15
                else:
                    trail_pct = HOLD_TRAIL_PCT
                trail_stop = highest * (1.0 - trail_pct)

                exit_reason = None
                if current <= trail_stop:
                    exit_reason = f"hold_trail_{trail_pct*100:.0f}pct"
                elif self._hold_spy_bear_streak >= HOLD_SPY_BEAR:
                    exit_reason = "hold_spy_bear"

                if exit_reason:
                    to_close.append((symbol, pos, current, exit_reason))
            except Exception as e:
                logger.error(f"HOLD monitor error ({symbol}): {e}")

        for symbol, pos, exit_price, exit_reason in to_close:
            try:
                qty       = int(pos.get("qty", 1))
                entry     = float(pos.get("entry_price", exit_price))
                pnl       = (exit_price - entry) * qty
                pnl_pct   = (exit_price - entry) / entry if entry else 0.0
                entry_dt  = pos.get("entry_date", "")
                hold_days = (date.today() - date.fromisoformat(entry_dt[:10])).days if entry_dt else 0
                self.broker.place_order(symbol, qty, "sell")
                del self.hold_positions[symbol]
                _save_hold_positions(self.hold_positions)
                log_trade({
                    "date":        date.today().isoformat(),
                    "symbol":      symbol,
                    "layer":       "HOLD",
                    "action":      "exit",
                    "pattern":     pos.get("pattern", ""),
                    "entry_date":  entry_dt,
                    "exit_date":   date.today().isoformat(),
                    "entry_price": entry,
                    "exit_price":  exit_price,
                    "qty":         qty,
                    "pnl":         round(pnl, 2),
                    "pnl_pct":     round(pnl_pct, 4),
                    "exit_reason": exit_reason,
                    "hold_days":   hold_days,
                    "score":       pos.get("score", 0.0),
                })
                notifier.send_alert(
                    f"HOLD EXIT: {symbol} | {exit_reason} | "
                    f"Entry: ${entry:.2f} Exit: ${exit_price:.2f} | "
                    f"P&L: ${pnl:+.2f} ({pnl_pct*100:+.1f}%) | {hold_days}d held",
                    "CRITICAL",
                )
                logger.info(
                    f"HOLD EXIT: {symbol} | {exit_reason} | pnl=${pnl:+.2f} | days={hold_days}"
                )
            except Exception as e:
                logger.error(f"HOLD close error ({symbol}): {e}")

    # ── Pre-market morning scan ───────────────────────────────
    @staticmethod
    def _run_morning_scan_job() -> None:
        """9:15 ET pre-market scan — weekdays only."""
        if datetime.now().weekday() >= 5:   # 5=Saturday, 6=Sunday
            return
        logger.info("-- Pre-Market Morning Scan Starting (9:15 ET) --")
        try:
            morning_scan.run_morning_scan()
        except Exception as e:
            logger.error(f"Morning scan failed: {e}")

    @staticmethod
    def _run_daily_status() -> None:
        """4:15 PM ET — generate HTML daily status report via daily_status.py."""
        if datetime.now().weekday() >= 5:        return
        try:
            import daily_status
            daily_status.main()
        except Exception as e:
            logger.error(f"Daily status report failed: {e}")


# ── HOLD layer constants ─────────────────────────────────────────────────────
HOLD_MAX       = 3
HOLD_ALLOC     = 0.30
HOLD_TRAIL_PCT = 0.20
HOLD_SPY_BEAR  = 20
_HOLD_POS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "hold_positions.json")
_MACRO_LOG_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "agents", "agent_macro_log.md")

# ── Macro agent bias loader ──────────────────────────────────────────────────
_BEARISH_KEYWORDS = ("bearish", "short", "downgrade", "negative", "headwind", "sell", "weakness")
_BULLISH_KEYWORDS = ("bullish", "long", "upgrade", "positive", "tailwind", "buy", "strength")
_DATE_HEADER_RE = re.compile(r"^##\s+(\d{4})-(\d{2})-(\d{2})")


def _load_macro_biases(watchlist: Optional[List[str]] = None) -> Dict[str, str]:
    """Scan agents/agent_macro_log.md for directional bias on watchlist symbols.

    Returns dict like {"JPM": "bearish", "SNOW": "bullish"}. Only entries from
    the last 48 hours are considered (based on `## YYYY-MM-DD` section headers
    in the log). If a symbol appears with both directions, the most recent
    direction wins. Returns {} on any error so callers proceed without bias.
    """
    biases: Dict[str, str] = {}
    try:
        if not os.path.exists(_MACRO_LOG_FILE):
            return biases
        with open(_MACRO_LOG_FILE, encoding="utf-8") as fh:
            lines = fh.readlines()
    except Exception as e:
        logger.warning(f"macro biases load error: {e}")
        return biases

    cutoff = datetime.now() - timedelta(hours=48)
    in_window = False
    saw_any_header = False
    symbols = [s.upper() for s in (watchlist or [])]

    for raw_line in lines:
        header_match = _DATE_HEADER_RE.match(raw_line.strip())
        if header_match:
            saw_any_header = True
            try:
                section_date = datetime(
                    int(header_match.group(1)),
                    int(header_match.group(2)),
                    int(header_match.group(3)),
                )
                in_window = section_date >= cutoff
            except ValueError:
                in_window = False
            continue

        # If no dated headers exist in the file, parse the whole file.
        if saw_any_header and not in_window:
            continue

        line = raw_line.strip()
        if not line:
            continue
        low = line.lower()
        for sym in symbols:
            if sym not in line:
                continue
            bearish_hit = any(kw in low for kw in _BEARISH_KEYWORDS)
            bullish_hit = any(kw in low for kw in _BULLISH_KEYWORDS)
            if bearish_hit and not bullish_hit:
                biases[sym] = "bearish"
            elif bullish_hit and not bearish_hit:
                biases[sym] = "bullish"
            # Mixed/neither: leave any prior bias in place.

    return biases


# ── HOLD position persistence ────────────────────────────────────────────────
def _load_hold_positions() -> dict:
    try:
        os.makedirs(os.path.dirname(_HOLD_POS_FILE), exist_ok=True)
        if os.path.exists(_HOLD_POS_FILE):
            with open(_HOLD_POS_FILE) as fh:
                return json.load(fh)
    except Exception as e:
        logger.warning(f"hold_positions load error: {e}")
    return {}

def _save_hold_positions(positions: dict) -> None:
    try:
        os.makedirs(os.path.dirname(_HOLD_POS_FILE), exist_ok=True)
        with open(_HOLD_POS_FILE, "w") as fh:
            json.dump(positions, fh, indent=2, default=str)
    except Exception as e:
        logger.error(f"hold_positions save error: {e}")


# ── Daily Review Job ─────────────────────────────────────────────────────────
def _run_daily_review_job() -> None:
    """5:00 PM ET — run daily_review analysis and feed kaizen pipeline."""
    if datetime.now().weekday() >= 5:
        return
    logger.info("-- Daily Trade Review Starting (5:00 PM ET) --")
    try:
        import daily_review
        daily_review.run_daily_review()
    except Exception as e:
        logger.error(f"Daily review failed: {e}")


# ── Entry Point ───────────────────────────────────────────────────────────────
def main():  # Fix 2: single def wraps all startup logic; eliminates duplicate __main__ + NameError
    import config as _cfg

    # FIX 5: warn loudly if EXPECTED_ACCOUNT_SUFFIX is empty in LIVE mode
    _trading_mode = getattr(_cfg, "TRADING_MODE", "PAPER")
    _expected_suffix = getattr(_cfg, "EXPECTED_ACCOUNT_SUFFIX", "")
    if _trading_mode == "LIVE" and _expected_suffix == "":
        logger.warning(
            "SAFETY: EXPECTED_ACCOUNT_SUFFIX is empty — account identity check is disabled "
            "in LIVE mode. Set this in config.py before going live."
        )

    # Load watchlist — priority: watchlist.json > config.WATCHLIST > DEFAULT_WATCHLIST
    _watchlist = None
    _wl_path = os.path.join(os.path.dirname(__file__), "watchlist.json")
    if os.path.exists(_wl_path):
        try:
            import json as _json
            with open(_wl_path) as _wf:
                _wl_data = _json.load(_wf)
            _watchlist = _wl_data.get("symbols") or None
            if _watchlist:
                logger.info(f"Watchlist loaded from watchlist.json: {len(_watchlist)} symbols")
        except Exception as _e:
            logger.warning(f"Failed to load watchlist.json: {_e} — using default")
    if not _watchlist:
        _watchlist = getattr(_cfg, "WATCHLIST", None) or None

    bot = SwingTradingBot(
        client_id=_cfg.SCHWAB_CLIENT_ID,
        client_secret=_cfg.SCHWAB_CLIENT_SECRET,
        account_id=_cfg.SCHWAB_ACCOUNT_ID,
        watchlist=_watchlist,
    )

    logger.info("=" * 60)
    logger.info("BattureBot v2 starting — PAPER MODE")
    logger.info(f"Broker: {type(bot.broker).__name__}")
    logger.info(f"Watchlist: {len(bot.watchlist)} symbols")
    logger.info("=" * 60)

    # ── Scheduled jobs ────────────────────────────────────────
    # Pre-market morning scan at 9:15 ET
    schedule.every().day.at("09:15").do(SwingTradingBot._run_morning_scan_job)
    # Market scan every 5 minutes
    schedule.every(5).minutes.do(bot.scan_market)
    # Position monitoring every 5 minutes
    schedule.every(5).minutes.do(bot.monitor_positions)
    # Daily status report at 4:15 PM ET
    schedule.every().day.at("16:15").do(SwingTradingBot._run_daily_status)
    # Daily trade review at 5:00 PM ET (after all positions closed/logged)
    schedule.every().day.at("17:00").do(_run_daily_review_job)

    logger.info("Scheduler running. Press Ctrl+C to stop.")
    logger.info("First scan will run within 5 minutes (or immediately if during market hours).")

    # Run scan immediately on start if in valid trading window
    bot.scan_market()
    bot.monitor_positions()

    while True:
        schedule.run_pending()
        time.sleep(30)

        # Auto-exit after 4:30 PM ET (no open positions) or 5:00 PM ET (hard stop)
        try:
            from zoneinfo import ZoneInfo
            _et = datetime.now(ZoneInfo("America/New_York"))
        except Exception:
            _et = datetime.now()
        _total = _et.hour * 60 + _et.minute
        _hard_stop = 17 * 60          # 5:00 PM ET — always exit
        _soft_stop = 16 * 60 + 30     # 4:30 PM ET — exit if no open positions
        if _total >= _hard_stop or (_total >= _soft_stop and not bot.open_positions):
            logger.info(
                f"Market closed — auto-exit at {_et.strftime('%H:%M')} ET "
                f"({'hard stop' if _total >= _hard_stop else 'soft stop, no open positions'})"
            )
            break

    sys.exit(0)


if __name__ == "__main__":  # Fix 2: single entry point — main() is defined above
    try:
        main()
    except KeyboardInterrupt:
        sys.exit(0)

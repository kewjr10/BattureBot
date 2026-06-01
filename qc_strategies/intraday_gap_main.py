# Intraday gap-continuation — LEAN backtest wrapper (PENDING_REVIEW research).
#
# This is the QC algorithm uploaded as main.py. It does NOT re-implement the
# entry logic: the gap gate, stop, target and sizing all come from the shipped
# `intraday_gap.IntradayGapScanner` (uploaded alongside as a helper file), so
# the QC backtest and the live scanner can never drift. This file only supplies
# QC data, the 09:35 schedule, and order placement.
#
# CAVEAT carried over from the local backtest: the live module also gates on a
# swing signal score >= 7.0. That per-(symbol, day) score is not reconstructed
# here, so this measures the PURE gap-continuation mechanics. Live frequency is
# lower. QC adds realistic IB commissions + slippage, which an intraday strategy
# is sensitive to.
from AlgorithmImports import *
from datetime import timedelta
from intraday_gap import IntradayGapScanner

# --- swept constants: the runner rewrites these three lines per combo --------
GAP_THRESHOLD = 0.005
EXIT_HH, EXIT_MM = 10, 30
MIN_RR = 1.5
# -----------------------------------------------------------------------------

UNIVERSE = ["AAPL", "MSFT", "NVDA", "AMZN", "META", "GOOGL",
            "TSLA", "JPM", "AMD", "SPY", "QQQ", "IWM"]
MAX_CONCURRENT = 10        # cap simultaneous new entries (gross-exposure guard)
MAX_NOTIONAL_PCT = 0.20    # per-position notional cap, mirrors the swing bot


class IntradayGap(QCAlgorithm):

    def initialize(self):
        self.set_start_date(2022, 1, 1)
        self.set_end_date(2024, 12, 31)
        self.set_cash(100_000)
        self.set_brokerage_model(
            BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN
        )

        # parameter overrides (IDE / optimization API); else module constants.
        self.gap_threshold = float(self.get_parameter("gap_threshold") or GAP_THRESHOLD)
        self.min_rr = float(self.get_parameter("min_rr") or MIN_RR)
        self.exit_hh = int(self.get_parameter("exit_hh") or EXIT_HH)
        self.exit_mm = int(self.get_parameter("exit_mm") or EXIT_MM)

        self.sym = {}
        self.prev_daily_close = {}   # symbol -> last completed daily close
        self.first_bar = {}          # symbol -> (open, close) of the 09:30-09:35 bar
        self.first_bar_day = {}      # symbol -> date the first_bar belongs to

        for t in UNIVERSE:
            eq = self.add_equity(t, Resolution.MINUTE)
            eq.set_data_normalization_mode(DataNormalizationMode.ADJUSTED)
            s = eq.symbol
            self.sym[t] = s
            # daily consolidator -> previous-day close (completes at session close)
            self.consolidate(s, Resolution.DAILY, self._on_daily)
            # 5-minute consolidator -> capture the 09:30-09:35 opening bar
            self.consolidate(s, timedelta(minutes=5), self._on_5min)

        # Scanner instance reused only for its pure math (gate/stop/target/size).
        self.scanner = IntradayGapScanner(
            watchlist=[],
            data_provider=lambda s: None,
            score_provider=lambda s: 9.0,   # score gate NOT modelled (see header)
            equity_provider=lambda: float(self.portfolio.total_portfolio_value),
        )
        self.scanner.GAP_THRESHOLD = self.gap_threshold

        self.positions = {}   # symbol -> {"side", "stop", "target"}

        anchor = UNIVERSE[0]
        # Enter at 09:36 — one minute after the first 5-min bar closes at 09:35,
        # guaranteeing the consolidated opening bar is available. "No artificial
        # delay" relative to the swing bot's 09:45; we act as soon as the bar is in.
        self.schedule.on(self.date_rules.every_day(anchor),
                         self.time_rules.after_market_open(anchor, 6), self._enter)
        self.schedule.on(self.date_rules.every_day(anchor),
                         self.time_rules.at(self.exit_hh, self.exit_mm), self._exit_all)

    # ---- consolidator handlers ---------------------------------------------
    def _on_daily(self, bar):
        self.prev_daily_close[bar.symbol] = float(bar.close)

    def _on_5min(self, bar):
        # The opening bar covers [09:30, 09:35): consolidated .time == 09:30.
        if bar.time.hour == 9 and bar.time.minute == 30:
            self.first_bar[bar.symbol] = (float(bar.open), float(bar.close))
            self.first_bar_day[bar.symbol] = self.time.date()

    # ---- entry -------------------------------------------------------------
    def _enter(self):
        if len(self.positions) >= MAX_CONCURRENT:
            return
        equity = float(self.portfolio.total_portfolio_value)
        today = self.time.date()

        for t, s in self.sym.items():
            if s in self.positions:
                continue
            prev_close = self.prev_daily_close.get(s)
            fb = self.first_bar.get(s)
            if prev_close is None or prev_close <= 0 or fb is None:
                continue
            if self.first_bar_day.get(s) != today:   # stale opening bar — skip
                continue

            fb_open, fb_close = fb
            today_open = fb_open
            gap_pct = (today_open - prev_close) / prev_close

            if gap_pct <= -self.gap_threshold:
                direction, side, sign = "down", "SELL", -1
                confirms = fb_close < fb_open
            elif gap_pct >= self.gap_threshold:
                direction, side, sign = "up", "BUY", 1
                confirms = fb_close > fb_open
            else:
                continue
            if not self.scanner.should_enter(t, gap_pct, confirms):
                continue

            price = float(self.securities[s].price)
            entry = price if price > 0 else fb_close
            stop = self.scanner.calculate_stop(entry, direction, prev_close)
            target = self.scanner.calculate_target(entry, stop, self.min_rr)
            qty = self.scanner.calculate_position_size(entry, stop, equity)
            if entry > 0:
                qty = min(qty, int(equity * MAX_NOTIONAL_PCT / entry))
            if qty < 1:
                continue

            self.market_order(s, sign * qty)
            self.positions[s] = {"side": side, "stop": stop, "target": target}
            if len(self.positions) >= MAX_CONCURRENT:
                break

    # ---- intrabar stop / target --------------------------------------------
    def on_data(self, data):
        for t, s in list(self.sym.items()):
            m = self.positions.get(s)
            if m is None or not data.bars.contains_key(s):
                continue
            bar = data.bars[s]
            hi, lo = float(bar.high), float(bar.low)
            if m["side"] == "SELL":          # short: stop above, target below
                if hi >= m["stop"] or lo <= m["target"]:
                    self.liquidate(s)
                    self.positions.pop(s, None)
            else:                             # long: stop below, target above
                if lo <= m["stop"] or hi >= m["target"]:
                    self.liquidate(s)
                    self.positions.pop(s, None)

    # ---- hard time exit ----------------------------------------------------
    def _exit_all(self):
        for s in list(self.positions.keys()):
            self.liquidate(s)
        self.positions.clear()

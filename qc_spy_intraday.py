# BattureBot SPY INTRADAY — QuantConnect LEAN 5
# Opening Range Breakout + VWAP + momentum signals on SPY.
# No overnight holds — forced flat by 15:45 ET daily.
#
# Signal conditions (long):
#   Price breaks above 30-min opening range high
#   Price above VWAP
#   EMA9 > EMA21 (1-min bars)
#   RSI 45–70
#   Volume >= 1.5x 20-bar average
#
# Signal conditions (short):
#   Price breaks below 30-min opening range low
#   Price below VWAP
#   EMA9 < EMA21
#   RSI 30–55
#   Volume >= 1.5x 20-bar average
#
# Stop:   2x ATR  |  Target: 3x ATR or EOD exit at 15:45
# Risk:   1% per trade  |  Max 1 position

from AlgorithmImports import *

class BattureSPYIntraday(QCAlgorithm):

    ORB_MINUTES   = 15      # opening range window
    ATR_STOP_MULT = 2.0     # stop distance in ATR units
    ATR_TP_MULT   = 4.0     # profit target in ATR units
    RISK_PCT      = 0.01    # 1% account risk per trade
    VOL_MULT      = 2.0     # volume surge threshold
    RSI_LO_LONG   = 45
    RSI_HI_LONG   = 65
    RSI_LO_SHORT  = 30
    RSI_HI_SHORT  = 55
    EOD_EXIT_HOUR = 15
    EOD_EXIT_MIN  = 45

    def initialize(self):
        self.set_start_date(2015, 1, 1)
        self.set_end_date(2024, 12, 31)
        self.set_cash(100_000)
        self.set_brokerage_model(
            BrokerageName.INTERACTIVE_BROKERS_BROKERAGE,
            AccountType.MARGIN,
        )

        equity = self.add_equity("SPY", Resolution.MINUTE)
        equity.set_data_normalization_mode(DataNormalizationMode.ADJUSTED)
        self._spy = equity.symbol

        # Indicators on 1-min bars
        self._ema9  = self.ema(self._spy,  9, Resolution.MINUTE)
        self._ema21 = self.ema(self._spy, 21, Resolution.MINUTE)
        self._rsi   = self.rsi(self._spy, 14, MovingAverageType.WILDERS, Resolution.MINUTE)
        self._atr   = self.atr(self._spy, 14, MovingAverageType.WILDERS, Resolution.MINUTE)

        # Rolling volume window (20 bars)
        self._vol20 = RollingWindow[float](20)

        # VWAP — reset daily
        self._vwap_num = 0.0   # sum(price * volume)
        self._vwap_den = 0.0   # sum(volume)
        self._vwap     = 0.0

        # Opening range state — reset daily
        self._orb_high   = None
        self._orb_low    = None
        self._orb_done   = False
        self._orb_bars   = 0

        # Position state
        self._in_trade   = False
        self._direction  = None   # "LONG" or "SHORT"
        self._entry      = 0.0
        self._stop       = 0.0
        self._target     = 0.0
        self._shares     = 0

        # EOD exit scheduler
        self.schedule.on(
            self.date_rules.every_day("SPY"),
            self.time_rules.before_market_close("SPY", 15),
            self._eod_exit,
        )

        # Reset opening range each morning
        self.schedule.on(
            self.date_rules.every_day("SPY"),
            self.time_rules.after_market_open("SPY", 0),
            self._reset_day,
        )

    # ── Daily reset ────────────────────────────────────────────────────────────

    def _reset_day(self):
        self._orb_high  = None
        self._orb_low   = None
        self._orb_done  = False
        self._orb_bars  = 0
        self._vwap_num  = 0.0
        self._vwap_den  = 0.0
        self._vwap      = 0.0

    # ── EOD flat ───────────────────────────────────────────────────────────────

    def _eod_exit(self):
        if self._in_trade and self._shares > 0:
            if self._direction == "LONG":
                self.market_order(self._spy, -self._shares)
            else:
                self.market_order(self._spy, self._shares)
            self._in_trade = False
            self._shares   = 0
            self.log(f"EOD EXIT @ {self.securities[self._spy].price:.2f}")

    # ── Minute bar handler ─────────────────────────────────────────────────────

    def on_data(self, data):
        if not data.bars.contains_key(self._spy):
            return

        bar   = data.bars[self._spy]
        price = float(bar.close)
        vol   = float(bar.volume)
        typ   = (float(bar.high) + float(bar.low) + price) / 3.0

        # Update VWAP
        self._vwap_num += typ * vol
        self._vwap_den += vol
        self._vwap = self._vwap_num / self._vwap_den if self._vwap_den > 0 else price

        # Update volume window
        self._vol20.add(vol)

        # Build opening range
        if not self._orb_done:
            self._orb_bars += 1
            if self._orb_high is None or float(bar.high) > self._orb_high:
                self._orb_high = float(bar.high)
            if self._orb_low is None or float(bar.low) < self._orb_low:
                self._orb_low = float(bar.low)
            if self._orb_bars >= self.ORB_MINUTES:
                self._orb_done = True
            return   # don't trade during ORB window

        if not self._orb_done:
            return
        if not (self._ema9.is_ready and self._ema21.is_ready and
                self._rsi.is_ready and self._atr.is_ready and
                self._vol20.is_ready):
            return

        # Monitor open position
        if self._in_trade:
            self._monitor(price)
            return

        # Look for new entry
        self._scan(price, vol)

    # ── Position monitor ───────────────────────────────────────────────────────

    def _monitor(self, price):
        if self._direction == "LONG":
            if price <= self._stop or price >= self._target:
                reason = "TP" if price >= self._target else "STOP"
                self.market_order(self._spy, -self._shares)
                self._in_trade = False
                self._shares   = 0
                self.log(f"CLOSE LONG @ {price:.2f} ({reason})")
        else:
            if price >= self._stop or price <= self._target:
                reason = "TP" if price <= self._target else "STOP"
                self.market_order(self._spy, self._shares)
                self._in_trade = False
                self._shares   = 0
                self.log(f"CLOSE SHORT @ {price:.2f} ({reason})")

    # ── Entry scan ─────────────────────────────────────────────────────────────

    def _scan(self, price, vol):
        e9   = self._ema9.current.value
        e21  = self._ema21.current.value
        rsi  = self._rsi.current.value
        atr  = self._atr.current.value
        vols = [self._vol20[i] for i in range(self._vol20.count)]
        vol_avg = sum(vols) / len(vols) if vols else 0

        if atr <= 0 or vol_avg <= 0:
            return

        vol_surge = vol >= vol_avg * self.VOL_MULT

        # Long setup
        if (price > self._orb_high and
                price > self._vwap and
                e9 > e21 and
                self.RSI_LO_LONG <= rsi <= self.RSI_HI_LONG and
                vol_surge):
            self._enter("LONG", price, atr)

        # Short setup
        elif (price < self._orb_low and
                price < self._vwap and
                e9 < e21 and
                self.RSI_LO_SHORT <= rsi <= self.RSI_HI_SHORT and
                vol_surge):
            self._enter("SHORT", price, atr)

    # ── Entry execution ────────────────────────────────────────────────────────

    def _enter(self, direction, price, atr):
        equity  = float(self.portfolio.total_portfolio_value)
        risk_amt = equity * self.RISK_PCT
        stop_dist = self.ATR_STOP_MULT * atr
        if stop_dist <= 0:
            return
        shares = int(risk_amt / stop_dist)
        shares = min(shares, int(equity * 0.50 / price))  # max 50% notional
        if shares < 1:
            return

        if direction == "LONG":
            self.market_order(self._spy, shares)
            self._stop   = price - stop_dist
            self._target = price + self.ATR_TP_MULT * atr
        else:
            self.market_order(self._spy, -shares)
            self._stop   = price + stop_dist
            self._target = price - self.ATR_TP_MULT * atr

        self._in_trade  = True
        self._direction = direction
        self._entry     = price
        self._shares    = shares
        self.log(f"ENTER {direction} {shares}sh @ {price:.2f} "
                 f"stop={self._stop:.2f} target={self._target:.2f} atr={atr:.3f}")

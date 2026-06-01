# BattureBot SWING strategy - QuantConnect LEAN 5 (REGIME FILTERED variant)
# Same as best_SWING_20260528_100432.py except for an added hard regime gate:
#   No new entries when SPY's close is below its 50-day SMA.
#   Exits and trailing-stop updates always proceed regardless of the gate.
#
# Existing parameters preserved: MIN_SCORE=8.5, ATR=3.0, TP=0.15, STOP=35, ADX=30, VOL=1.5, MAX=3
# Existing SPY 200-EMA bull/bear flag still feeds the score function.

from AlgorithmImports import *

class BattureSwing(QCAlgorithm):

    WATCHLIST = [
        # Mega-cap tech
        "AAPL", "MSFT", "NVDA", "GOOGL", "AMZN", "META", "TSLA", "ORCL", "CRM",
        # Semiconductors
        "AMD", "AVGO", "QCOM", "MU", "AMAT", "LRCX", "TXN", "KLAC",
        # Financials
        "JPM", "BAC", "WFC", "GS", "MS", "BLK", "C", "AXP", "SPGI",
        # Healthcare
        "UNH", "LLY", "JNJ", "ABBV", "MRK", "PFE", "TMO", "ABT", "ISRG",
        # Energy
        "XOM", "CVX", "COP", "EOG", "SLB", "PSX",
        # Consumer discretionary
        "HD", "LOW", "NKE", "SBUX", "MCD", "TJX", "BKNG",
        # Consumer staples
        "PG", "KO", "PEP", "COST", "WMT",
        # Industrials
        "CAT", "DE", "HON", "UPS", "RTX", "GE",
        # Communication / media
        "NFLX", "DIS", "CMCSA",
        # Sector ETFs
        "XLF", "XLE", "XLV", "XLI", "XLK", "XLY", "XLP",
        # Broad market ETFs
        "QQQ", "IWM", "SMH",
        # SPY - regime gate only, not traded
        "SPY",
    ]

    MIN_SCORE      = 8.5
    RISK_PCT       = 0.02
    ATR_MULT_STOP  = 3.0
    PARTIAL_TP     = 0.06
    FULL_TP        = 0.15
    TIME_STOP_DAYS = 35
    MAX_POSITIONS  = 3
    VOL_MULT       = 1.5
    ADX_TREND      = 25
    ADX_STRONG     = 30
    SPY_SMA_PERIOD = 50   # regime filter period

    def initialize(self):
        self.set_start_date(2000, 1, 1)
        self.set_end_date(2024, 12, 31)
        self.set_cash(100_000)
        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)

        self._ind     = {}   # ticker -> indicator dict
        self._vol20   = {}   # ticker -> RollingWindow[float](20)
        self._close64 = {}   # ticker -> RollingWindow[float](64)
        self._pos     = {}   # ticker -> position metadata
        self._sym     = {}   # ticker -> Symbol object

        # counters for regime gate diagnostics
        self._scan_calls         = 0
        self._scan_skipped_regime = 0

        for ticker in self.WATCHLIST:
            equity = self.add_equity(ticker, Resolution.DAILY)
            equity.set_data_normalization_mode(DataNormalizationMode.ADJUSTED)
            sym = equity.symbol
            self._sym[ticker] = sym

            if ticker == "SPY":
                self._spy_ema200 = self.ema(sym, 200, Resolution.DAILY)
                self._spy_sma50  = self.sma(sym, self.SPY_SMA_PERIOD, Resolution.DAILY)
                continue

            self._ind[ticker] = {
                "ema20":  self.ema(sym, 20,  Resolution.DAILY),
                "ema50":  self.ema(sym, 50,  Resolution.DAILY),
                "ema200": self.ema(sym, 200, Resolution.DAILY),
                "macd":   self.macd(sym, 12, 26, 9, MovingAverageType.EXPONENTIAL, Resolution.DAILY),
                "adx":    self.adx(sym, 14,  Resolution.DAILY),
                "rsi":    self.rsi(sym, 14,  MovingAverageType.WILDERS, Resolution.DAILY),
                "atr":    self.atr(sym, 14,  MovingAverageType.WILDERS, Resolution.DAILY),
            }
            self._vol20[ticker]   = RollingWindow[float](20)
            self._close64[ticker] = RollingWindow[float](64)

        self.schedule.on(
            self.date_rules.every_day("SPY"),
            self.time_rules.after_market_open("SPY", 5),
            self._scan,
        )

    # -- Data handler ----------------------------------------------------------

    def on_data(self, data):
        for ticker, sym in self._sym.items():
            if ticker == "SPY":
                continue
            if data.bars.contains_key(sym):
                bar = data.bars[sym]
                self._vol20[ticker].add(float(bar.volume))
                self._close64[ticker].add(float(bar.close))

    # -- Daily scan ------------------------------------------------------------

    def _scan(self):
        if not self._spy_ema200.is_ready:
            return
        self._scan_calls += 1
        spy_price = self.securities[self._sym["SPY"]].price
        spy_bull  = spy_price > self._spy_ema200.current.value

        # Regime gate: SPY close above 50-day SMA permits new entries.
        regime_ok = (self._spy_sma50.is_ready
                     and spy_price > self._spy_sma50.current.value)

        open_count = sum(1 for t in self._pos if self._pos[t]["active"])

        # -- Monitor open positions (always runs, regardless of regime) -------
        for ticker in list(self._pos.keys()):
            meta = self._pos[ticker]
            if not meta["active"]:
                continue
            price     = self.securities[self._sym[ticker]].price
            days_held = (self.time - meta["entry_time"]).days

            if not meta["partial_done"] and price >= meta["tp_partial"]:
                half = meta["shares"] // 2
                if half > 0:
                    self.market_order(self._sym[ticker], -half)
                    meta["shares"]      -= half
                    meta["partial_done"] = True
                    self.log(f"PARTIAL EXIT {ticker} @ {price:.2f} (+6%)")

            full_exit = (
                price >= meta["tp_full"]
                or price <= meta["stop"]
                or days_held >= self.TIME_STOP_DAYS
            )
            if full_exit and meta["shares"] > 0:
                reason = ("TP" if price >= meta["tp_full"] else
                          "STOP" if price <= meta["stop"] else "TIME")
                self.market_order(self._sym[ticker], -meta["shares"])
                meta["active"] = False
                open_count -= 1
                self.log(f"CLOSE {ticker} @ {price:.2f} reason={reason}")

        # -- Trailing stop tightening (always runs) ---------------------------
        for ticker, meta in self._pos.items():
            if not meta["active"]:
                continue
            price = self.securities[self._sym[ticker]].price
            gain  = (price - meta["entry"]) / meta["entry"]
            if gain >= 0.15:
                new_stop = price * 0.90
            elif gain >= 0.08:
                new_stop = price * 0.92
            elif gain >= 0.04:
                new_stop = meta["entry"]
            else:
                continue
            if new_stop > meta["stop"]:
                meta["stop"] = new_stop

        # -- Regime gate on new entries ---------------------------------------
        if not regime_ok:
            self._scan_skipped_regime += 1
            return

        # -- New entry scan ---------------------------------------------------
        if open_count >= self.MAX_POSITIONS:
            return

        candidates = []
        for ticker, ind in self._ind.items():
            if ticker in self._pos and self._pos[ticker]["active"]:
                continue
            if not all(i.is_ready for i in ind.values()):
                continue
            if not self._vol20[ticker].is_ready:
                continue

            score, direction = self._score(ticker, spy_bull)
            if score < self.MIN_SCORE or direction != "BUY":
                continue

            closes = self._close64[ticker]
            n = min(22, closes.count)
            if n >= 2:
                cl = [closes[i] for i in range(n)]
                rets = [(cl[i] - cl[i+1]) / cl[i+1] for i in range(len(cl)-1)]
                ann_vol = (sum(r*r for r in rets) / len(rets)) ** 0.5 * (252 ** 0.5)
                risk_adj = score / ann_vol if ann_vol > 0.01 else score / 0.20
            else:
                risk_adj = score / 0.20

            candidates.append((risk_adj, score, ticker))

        candidates.sort(reverse=True)

        for risk_adj, score, ticker in candidates:
            if open_count >= self.MAX_POSITIONS:
                break
            sym   = self._sym[ticker]
            price = self.securities[sym].price
            atr   = self._ind[ticker]["atr"].current.value
            if atr <= 0:
                continue
            stop  = price - self.ATR_MULT_STOP * atr
            risk  = price - stop
            if risk <= 0:
                continue
            equity = float(self.portfolio.total_portfolio_value)
            shares = int(equity * self.RISK_PCT / risk)
            shares = min(shares, int(equity * 0.20 / price))
            if shares < 1:
                continue
            self.market_order(sym, shares)
            self._pos[ticker] = {
                "active":       True,
                "shares":       shares,
                "entry":        price,
                "stop":         stop,
                "tp_partial":   price * (1 + self.PARTIAL_TP),
                "tp_full":      price * (1 + self.FULL_TP),
                "partial_done": False,
                "entry_time":   self.time,
                "score":        score,
            }
            open_count += 1
            self.log(f"ENTER {ticker} {shares}sh @ {price:.2f} stop={stop:.2f} score={score:.1f} ra={risk_adj:.1f}")

    # -- Signal scorer ---------------------------------------------------------

    def _score(self, ticker: str, spy_bull: bool) -> tuple:
        ind   = self._ind[ticker]
        sym   = self._sym[ticker]
        price = self.securities[sym].price

        e20  = ind["ema20"].current.value
        e50  = ind["ema50"].current.value
        e200 = ind["ema200"].current.value
        adx  = ind["adx"].current.value
        rsi  = ind["rsi"].current.value

        macd  = ind["macd"]
        m_val = macd.current.value
        m_sig = macd.signal.current.value
        m_his = macd.histogram.current.value

        vols    = [self._vol20[ticker][i] for i in range(self._vol20[ticker].count)]
        vol_avg = sum(vols) / len(vols) if vols else 0
        vol_cur = vols[0] if vols else 0

        if adx < self.ADX_TREND:
            return 0.0, "NONE"

        score     = 0.0
        direction = None

        if e20 > e50 > e200 and spy_bull:
            score += 2.0; direction = "BUY"
        elif e20 < e50 < e200 and not spy_bull:
            score += 2.0; direction = "SELL"

        if direction is None:
            return 0.0, "NONE"

        prev_key = f"_ph_{ticker}"
        prev_his = getattr(self, prev_key, m_his)
        setattr(self, prev_key, m_his)
        if direction == "BUY"  and m_val > m_sig and m_his > prev_his: score += 2.0
        elif direction == "SELL" and m_val < m_sig and m_his < prev_his: score += 2.0

        if direction == "BUY"  and price > e50:  score += 1.5
        elif direction == "SELL" and price < e50: score += 1.5

        if adx > self.ADX_STRONG: score += 1.0

        if vol_avg > 0 and vol_cur >= vol_avg * self.VOL_MULT: score += 2.0

        if direction == "BUY"  and 45 <= rsi <= 70:  score += 1.5
        elif direction == "SELL" and 30 <= rsi <= 55: score += 1.5

        closes = self._close64[ticker]
        if closes.count >= 64:
            p63 = closes[63]
            if p63 > 0:
                roc = (price - p63) / p63
                if direction == "BUY"  and roc > 0: score += 1.0
                elif direction == "SELL" and roc < 0: score += 1.0

        return score, direction

    def on_end_of_algorithm(self):
        if self._scan_calls > 0:
            pct = 100.0 * self._scan_skipped_regime / self._scan_calls
            self.log(f"REGIME GATE: scan_calls={self._scan_calls} "
                     f"skipped_regime={self._scan_skipped_regime} ({pct:.1f}%)")

# Strategy 7 — 20-day high breakout
# Enter long on new 20-day high with volume>=2x 20d avg. 2x ATR trailing stop.
from AlgorithmImports import *

UNIVERSE = ["AAPL","MSFT","NVDA","GOOGL","AMZN","META","JPM","BAC","UNH","JNJ",
            "XOM","CVX","HD","PG","KO","CAT","DIS","NFLX","WMT","COST"]

class S07Breakout(QCAlgorithm):
    MAX_POS = 6
    RISK_PCT = 0.02
    ATR_MULT = 2.0

    def initialize(self):
        self.set_start_date(2015, 1, 1)
        self.set_end_date(2024, 12, 31)
        self.set_cash(100_000)
        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)
        self.high20, self.vol, self.sym, self.pos, self._atr = {}, {}, {}, {}, {}
        for t in UNIVERSE:
            eq = self.add_equity(t, Resolution.DAILY)
            eq.set_data_normalization_mode(DataNormalizationMode.ADJUSTED)
            self.sym[t] = eq.symbol
            self._atr[t] = self.atr(eq.symbol, 14, MovingAverageType.WILDERS, Resolution.DAILY)
            self.high20[t] = RollingWindow[float](20)
            self.vol[t] = RollingWindow[float](20)
        self.schedule.on(self.date_rules.every_day(), self.time_rules.after_market_open(UNIVERSE[0], 5), self._scan)

    def on_data(self, data):
        for t, s in self.sym.items():
            if data.bars.contains_key(s):
                bar = data.bars[s]
                self.high20[t].add(float(bar.high))
                self.vol[t].add(float(bar.volume))

    def _scan(self):
        for t in list(self.pos.keys()):
            m = self.pos[t]
            if not m["active"]:
                continue
            price = self.securities[self.sym[t]].price
            a = self._atr[t].current.value
            ns = price - self.ATR_MULT*a
            if ns > m["stop"]:
                m["stop"] = ns
            if price <= m["stop"]:
                self.liquidate(self.sym[t]); m["active"] = False

        open_count = sum(1 for t in self.pos if self.pos[t]["active"])
        if open_count >= self.MAX_POS:
            return
        cands = []
        for t in UNIVERSE:
            if (t in self.pos and self.pos[t]["active"]):
                continue
            if not self._atr[t].is_ready or not self.high20[t].is_ready or not self.vol[t].is_ready:
                continue
            price = self.securities[self.sym[t]].price
            highs = [self.high20[t][i] for i in range(self.high20[t].count)]
            prior_high = max(highs[1:])  # exclude today
            vols = [self.vol[t][i] for i in range(self.vol[t].count)]
            vavg = sum(vols)/len(vols)
            if price >= prior_high and vols[0] >= 2.0*vavg:
                cands.append((vols[0]/vavg, t))
        cands.sort(reverse=True)
        for _, t in cands:
            if open_count >= self.MAX_POS:
                break
            price = self.securities[self.sym[t]].price
            a = self._atr[t].current.value
            if a <= 0:
                continue
            stop = price - self.ATR_MULT*a
            risk = price - stop
            if risk <= 0:
                continue
            eqv = float(self.portfolio.total_portfolio_value)
            shares = min(int(eqv*self.RISK_PCT/risk), int(eqv*0.20/price))
            if shares < 1:
                continue
            self.market_order(self.sym[t], shares)
            self.pos[t] = {"active": True, "stop": stop}
            open_count += 1

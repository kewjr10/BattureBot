# Strategy 1 — Momentum long
# ADX>25, RSI>50, price>EMA200, volume>1.5x 20d avg. Long entry, 2x ATR trailing stop.
from AlgorithmImports import *

UNIVERSE = ["AAPL","MSFT","NVDA","GOOGL","AMZN","META","JPM","BAC","UNH","JNJ",
            "XOM","CVX","HD","PG","KO","CAT","DIS","NFLX","WMT","COST"]

class S01Momentum(QCAlgorithm):
    MAX_POS = 6
    RISK_PCT = 0.02
    ATR_MULT = 2.0

    def initialize(self):
        self.set_start_date(2015, 1, 1)
        self.set_end_date(2024, 12, 31)
        self.set_cash(100_000)
        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)
        self.ind, self.vol, self.sym, self.pos = {}, {}, {}, {}
        for t in UNIVERSE:
            eq = self.add_equity(t, Resolution.DAILY)
            eq.set_data_normalization_mode(DataNormalizationMode.ADJUSTED)
            self.sym[t] = eq.symbol
            self.ind[t] = {
                "ema200": self.ema(eq.symbol, 200, Resolution.DAILY),
                "adx": self.adx(eq.symbol, 14, Resolution.DAILY),
                "rsi": self.rsi(eq.symbol, 14, MovingAverageType.WILDERS, Resolution.DAILY),
                "atr": self.atr(eq.symbol, 14, MovingAverageType.WILDERS, Resolution.DAILY),
            }
            self.vol[t] = RollingWindow[float](20)
        self.schedule.on(self.date_rules.every_day(), self.time_rules.after_market_open(UNIVERSE[0], 5), self._scan)

    def on_data(self, data):
        for t, s in self.sym.items():
            if data.bars.contains_key(s):
                self.vol[t].add(float(data.bars[s].volume))

    def _scan(self):
        # manage open positions: trailing 2x ATR stop
        for t in list(self.pos.keys()):
            m = self.pos[t]
            if not m["active"]:
                continue
            price = self.securities[self.sym[t]].price
            atr = self.ind[t]["atr"].current.value
            new_stop = price - self.ATR_MULT * atr
            if new_stop > m["stop"]:
                m["stop"] = new_stop
            ema200 = self.ind[t]["ema200"].current.value
            if price <= m["stop"] or price < ema200:
                self.liquidate(self.sym[t])
                m["active"] = False

        open_count = sum(1 for t in self.pos if self.pos[t]["active"])
        if open_count >= self.MAX_POS:
            return
        cands = []
        for t, ind in self.ind.items():
            if t in self.pos and self.pos[t]["active"]:
                continue
            if not all(i.is_ready for i in ind.values()) or not self.vol[t].is_ready:
                continue
            price = self.securities[self.sym[t]].price
            vols = [self.vol[t][i] for i in range(self.vol[t].count)]
            vavg = sum(vols)/len(vols)
            adx, rsi, e200 = ind["adx"].current.value, ind["rsi"].current.value, ind["ema200"].current.value
            if adx > 25 and rsi > 50 and price > e200 and vols[0] >= 1.5*vavg:
                cands.append((adx, t))
        cands.sort(reverse=True)
        for _, t in cands:
            if open_count >= self.MAX_POS:
                break
            price = self.securities[self.sym[t]].price
            atr = self.ind[t]["atr"].current.value
            if atr <= 0:
                continue
            stop = price - self.ATR_MULT*atr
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

# Strategy 8 — RSI pullback in uptrend
# RSI<35 AND price>EMA200 -> long. Exit when RSI>50.
from AlgorithmImports import *

UNIVERSE = ["AAPL","MSFT","NVDA","GOOGL","AMZN","META","JPM","BAC","UNH","JNJ",
            "XOM","CVX","HD","PG","KO","CAT","DIS","NFLX","WMT","COST"]

class S08RsiPullback(QCAlgorithm):
    MAX_POS = 6

    def initialize(self):
        self.set_start_date(2015, 1, 1)
        self.set_end_date(2024, 12, 31)
        self.set_cash(100_000)
        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)
        self.ind, self.sym, self.pos = {}, {}, {}
        for t in UNIVERSE:
            eq = self.add_equity(t, Resolution.DAILY)
            eq.set_data_normalization_mode(DataNormalizationMode.ADJUSTED)
            self.sym[t] = eq.symbol
            self.ind[t] = {
                "rsi": self.rsi(eq.symbol, 14, MovingAverageType.WILDERS, Resolution.DAILY),
                "ema200": self.ema(eq.symbol, 200, Resolution.DAILY),
            }
        self.schedule.on(self.date_rules.every_day(), self.time_rules.after_market_open(UNIVERSE[0], 5), self._scan)

    def _scan(self):
        for t in list(self.pos.keys()):
            m = self.pos[t]
            if not m["active"]:
                continue
            if self.ind[t]["rsi"].current.value > 50:
                self.liquidate(self.sym[t]); m["active"] = False

        open_count = sum(1 for t in self.pos if self.pos[t]["active"])
        if open_count >= self.MAX_POS:
            return
        cands = []
        for t, ind in self.ind.items():
            if t in self.pos and self.pos[t]["active"]:
                continue
            if not all(i.is_ready for i in ind.values()):
                continue
            price = self.securities[self.sym[t]].price
            if ind["rsi"].current.value < 35 and price > ind["ema200"].current.value:
                cands.append((ind["rsi"].current.value, t))
        cands.sort()
        for _, t in cands:
            if open_count >= self.MAX_POS:
                break
            price = self.securities[self.sym[t]].price
            eqv = float(self.portfolio.total_portfolio_value)
            shares = int(eqv*(1.0/self.MAX_POS)/price)
            if shares < 1:
                continue
            self.market_order(self.sym[t], shares)
            self.pos[t] = {"active": True}
            open_count += 1

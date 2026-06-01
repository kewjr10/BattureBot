# Strategy 9 — Short-term z-score reversion
# Price <= mean(10d) - 2*std(10d) -> long. Exit at the 10d mean. Max hold 5 days.
from AlgorithmImports import *

UNIVERSE = ["AAPL","MSFT","NVDA","GOOGL","AMZN","META","JPM","BAC","UNH","JNJ",
            "XOM","CVX","HD","PG","KO","CAT","DIS","NFLX","WMT","COST"]

class S09ZScore(QCAlgorithm):
    MAX_POS = 6
    MAX_HOLD = 5

    def initialize(self):
        self.set_start_date(2015, 1, 1)
        self.set_end_date(2024, 12, 31)
        self.set_cash(100_000)
        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)
        self.sym, self.pos, self._sma, self._std = {}, {}, {}, {}
        for t in UNIVERSE:
            eq = self.add_equity(t, Resolution.DAILY)
            eq.set_data_normalization_mode(DataNormalizationMode.ADJUSTED)
            self.sym[t] = eq.symbol
            self._sma[t] = self.sma(eq.symbol, 10, Resolution.DAILY)
            self._std[t] = self.std(eq.symbol, 10, Resolution.DAILY)
        self.schedule.on(self.date_rules.every_day(), self.time_rules.after_market_open(UNIVERSE[0], 5), self._scan)

    def _scan(self):
        for t in list(self.pos.keys()):
            m = self.pos[t]
            if not m["active"]:
                continue
            price = self.securities[self.sym[t]].price
            mean = self._sma[t].current.value
            held = (self.time - m["entry_time"]).days
            if price >= mean or held >= self.MAX_HOLD:
                self.liquidate(self.sym[t]); m["active"] = False

        open_count = sum(1 for t in self.pos if self.pos[t]["active"])
        if open_count >= self.MAX_POS:
            return
        cands = []
        for t in UNIVERSE:
            if t in self.pos and self.pos[t]["active"]:
                continue
            if not self._sma[t].is_ready or not self._std[t].is_ready:
                continue
            price = self.securities[self.sym[t]].price
            mean, sd = self._sma[t].current.value, self._std[t].current.value
            if sd <= 0:
                continue
            z = (price - mean) / sd
            if z <= -2.0:
                cands.append((z, t))
        cands.sort()  # most negative z first
        for _, t in cands:
            if open_count >= self.MAX_POS:
                break
            price = self.securities[self.sym[t]].price
            eqv = float(self.portfolio.total_portfolio_value)
            shares = int(eqv*(1.0/self.MAX_POS)/price)
            if shares < 1:
                continue
            self.market_order(self.sym[t], shares)
            self.pos[t] = {"active": True, "entry_time": self.time}
            open_count += 1

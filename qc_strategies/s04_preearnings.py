# Strategy 4 — Pre-earnings momentum  [CALENDAR PROXY]
# Spec: enter 5 days before earnings if ADX>25 & RSI>55, exit day after earnings.
# QC's default subscription has no forward earnings-date feed, so this uses an
# EARNINGS-SEASON CALENDAR PROXY: enter qualified momentum names during the
# standard reporting window (months 1/4/7/10, day-of-month 12-18 ~= "pre-earnings"),
# hold ~7 calendar days (~spanning the report), then exit. Metrics are a proxy.
from AlgorithmImports import *

UNIVERSE = ["AAPL","MSFT","NVDA","GOOGL","AMZN","META","JPM","BAC","UNH","JNJ",
            "XOM","CVX","HD","PG","KO","CAT","DIS","NFLX","WMT","COST"]

class S04PreEarnings(QCAlgorithm):
    MAX_POS = 8
    HOLD_DAYS = 7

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
                "adx": self.adx(eq.symbol, 14, Resolution.DAILY),
                "rsi": self.rsi(eq.symbol, 14, MovingAverageType.WILDERS, Resolution.DAILY),
            }
        self.schedule.on(self.date_rules.every_day(), self.time_rules.after_market_open(UNIVERSE[0], 5), self._scan)

    def _scan(self):
        for t in list(self.pos.keys()):
            m = self.pos[t]
            if not m["active"]:
                continue
            if (self.time - m["entry_time"]).days >= self.HOLD_DAYS:
                self.liquidate(self.sym[t]); m["active"] = False

        in_window = self.time.month in (1, 4, 7, 10) and 12 <= self.time.day <= 18
        if not in_window:
            return
        open_count = sum(1 for t in self.pos if self.pos[t]["active"])
        if open_count >= self.MAX_POS:
            return
        cands = []
        for t, ind in self.ind.items():
            if t in self.pos and self.pos[t]["active"]:
                continue
            if not all(i.is_ready for i in ind.values()):
                continue
            if ind["adx"].current.value > 25 and ind["rsi"].current.value > 55:
                cands.append((ind["adx"].current.value, t))
        cands.sort(reverse=True)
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

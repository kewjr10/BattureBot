# Strategy 5 — Sector rotation
# Top 2 sector ETFs by 20-day momentum (ROC), weekly rebalance, 50/50 equal weight.
from AlgorithmImports import *

SECTORS = ["XLK","XLF","XLE","XLV","XLI","XLY","XLP","XLU","XLB","XLRE","XLC"]

class S05SectorRotation(QCAlgorithm):
    TOP_N = 2

    def initialize(self):
        self.set_start_date(2016, 1, 1)   # XLRE/XLC inception ~2015/2018; start a touch later
        self.set_end_date(2024, 12, 31)
        self.set_cash(100_000)
        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)
        self.mom, self.sym = {}, {}
        for t in SECTORS:
            eq = self.add_equity(t, Resolution.DAILY)
            eq.set_data_normalization_mode(DataNormalizationMode.ADJUSTED)
            self.sym[t] = eq.symbol
            self.mom[t] = self.rocp(eq.symbol, 20, Resolution.DAILY)
        self.schedule.on(self.date_rules.week_start(SECTORS[0]), self.time_rules.after_market_open(SECTORS[0], 10), self._rebalance)

    def _rebalance(self):
        ready = [(self.mom[t].current.value, t) for t in SECTORS
                 if self.mom[t].is_ready and self.securities[self.sym[t]].price > 0]
        if len(ready) < self.TOP_N:
            return
        ready.sort(reverse=True)
        winners = [t for _, t in ready[:self.TOP_N]]
        for t in SECTORS:
            if t not in winners and self.portfolio[self.sym[t]].invested:
                self.liquidate(self.sym[t])
        w = 1.0 / self.TOP_N
        for t in winners:
            self.set_holdings(self.sym[t], w)

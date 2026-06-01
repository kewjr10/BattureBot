# Strategy 6 — VIX-gated momentum
# VIX<20 -> long SPY (momentum proxy); VIX>25 -> cash; 20-25 -> hold current.
from AlgorithmImports import *

class S06VixGate(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2015, 1, 1)
        self.set_end_date(2024, 12, 31)
        self.set_cash(100_000)
        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)
        spy = self.add_equity("SPY", Resolution.DAILY)
        spy.set_data_normalization_mode(DataNormalizationMode.ADJUSTED)
        self.spy = spy.symbol
        self.vix = self.add_index("VIX", Resolution.DAILY).symbol
        self.schedule.on(self.date_rules.every_day("SPY"), self.time_rules.after_market_open("SPY", 10), self._scan)

    def _scan(self):
        if not self.securities.contains_key(self.vix):
            return
        v = self.securities[self.vix].price
        if v <= 0:
            return
        if v < 20:
            if not self.portfolio[self.spy].invested:
                self.set_holdings(self.spy, 1.0)
        elif v > 25:
            if self.portfolio[self.spy].invested:
                self.liquidate(self.spy)
        # 20-25: hold current state

# Strategy 10 — Tactical asset allocation
# SPY > 12-month (252d) SMA -> 100% SPY (US stocks); else -> 100% TLT (bonds). Monthly check.
from AlgorithmImports import *

class S10TAA(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2015, 1, 1)
        self.set_end_date(2024, 12, 31)
        self.set_cash(100_000)
        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)
        spy = self.add_equity("SPY", Resolution.DAILY)
        spy.set_data_normalization_mode(DataNormalizationMode.ADJUSTED)
        tlt = self.add_equity("TLT", Resolution.DAILY)
        tlt.set_data_normalization_mode(DataNormalizationMode.ADJUSTED)
        self.spy, self.tlt = spy.symbol, tlt.symbol
        self.sma200 = self.sma(self.spy, 252, Resolution.DAILY)
        self.schedule.on(self.date_rules.month_start("SPY"), self.time_rules.after_market_open("SPY", 30), self._rebalance)

    def _rebalance(self):
        if not self.sma200.is_ready:
            return
        price = self.securities[self.spy].price
        if price > self.sma200.current.value:
            if not self.portfolio[self.spy].invested:
                self.liquidate(self.tlt)
                self.set_holdings(self.spy, 1.0)
        else:
            if not self.portfolio[self.tlt].invested:
                self.liquidate(self.spy)
                self.set_holdings(self.tlt, 1.0)

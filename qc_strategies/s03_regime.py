# Strategy 3 — Regime switch
# Per symbol: ADX>25 -> momentum (S1 logic), ADX<20 -> mean reversion (S2 logic), else cash.
from AlgorithmImports import *

UNIVERSE = ["AAPL","MSFT","NVDA","GOOGL","AMZN","META","JPM","BAC","UNH","JNJ",
            "XOM","CVX","HD","PG","KO","CAT","DIS","NFLX","WMT","COST"]

class S03Regime(QCAlgorithm):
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
                "bb": self.bb(eq.symbol, 20, 2, MovingAverageType.SIMPLE, Resolution.DAILY),
            }
            self.vol[t] = RollingWindow[float](20)
        self.schedule.on(self.date_rules.every_day(), self.time_rules.after_market_open(UNIVERSE[0], 5), self._scan)

    def on_data(self, data):
        for t, s in self.sym.items():
            if data.bars.contains_key(s):
                self.vol[t].add(float(data.bars[s].volume))

    def _scan(self):
        for t in list(self.pos.keys()):
            m = self.pos[t]
            if not m["active"]:
                continue
            price = self.securities[self.sym[t]].price
            if m["mode"] == "MOM":
                atr = self.ind[t]["atr"].current.value
                ns = price - self.ATR_MULT*atr
                if ns > m["stop"]:
                    m["stop"] = ns
                if price <= m["stop"] or price < self.ind[t]["ema200"].current.value:
                    self.liquidate(self.sym[t]); m["active"] = False
            else:  # MR
                if price >= self.ind[t]["bb"].middle_band.current.value:
                    self.liquidate(self.sym[t]); m["active"] = False

        open_count = sum(1 for t in self.pos if self.pos[t]["active"])
        if open_count >= self.MAX_POS:
            return
        mom_cands, mr_cands = [], []
        for t, ind in self.ind.items():
            if t in self.pos and self.pos[t]["active"]:
                continue
            if not all(i.is_ready for i in ind.values()) or not self.vol[t].is_ready:
                continue
            price = self.securities[self.sym[t]].price
            adx, rsi, e200 = ind["adx"].current.value, ind["rsi"].current.value, ind["ema200"].current.value
            vols = [self.vol[t][i] for i in range(self.vol[t].count)]
            vavg = sum(vols)/len(vols)
            if adx > 25 and rsi > 50 and price > e200 and vols[0] >= 1.5*vavg:
                mom_cands.append((adx, t))
            elif adx < 20 and price <= ind["bb"].lower_band.current.value and rsi < 35:
                mr_cands.append((rsi, t))
        mom_cands.sort(reverse=True)
        mr_cands.sort()
        ordered = [("MOM", t) for _, t in mom_cands] + [("MR", t) for _, t in mr_cands]
        for mode, t in ordered:
            if open_count >= self.MAX_POS:
                break
            price = self.securities[self.sym[t]].price
            eqv = float(self.portfolio.total_portfolio_value)
            if mode == "MOM":
                atr = self.ind[t]["atr"].current.value
                if atr <= 0:
                    continue
                stop = price - self.ATR_MULT*atr
                risk = price - stop
                if risk <= 0:
                    continue
                shares = min(int(eqv*self.RISK_PCT/risk), int(eqv*0.20/price))
            else:
                stop = 0.0
                shares = int(eqv*(1.0/self.MAX_POS)/price)
            if shares < 1:
                continue
            self.market_order(self.sym[t], shares)
            self.pos[t] = {"active": True, "mode": mode, "stop": stop}
            open_count += 1

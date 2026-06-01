"""
config_10k.py  --  PROPOSED $10K LIVE ACCOUNT CONFIG (PENDING_REVIEW)
Companion to agents/scratch/sizing_10k_model.py. NOT wired into the live bot.
Mirrors config.py percentage rules and adds small-account floors + caps.
Swap for config.py on Schwab migration ONLY after coordinator sign-off.

Why a separate config: the $100K paper account validates signals; a $10K live
Schwab account is constrained by (1) whole-share granularity, (2) a 12% notional
cap that binds before the risk budget on every watchlist name -> structural
under-risking, (3) an unaffordable hedge/options budget. The % rules are kept;
the additions are floors/caps that keep the % rules tradeable.

Key differences vs config.py:
  - position_size_pct 0.12 -> 0.15   (let names approach the risk target)
  - risk_per_trade_pct 0.02 -> 0.015 (highest target reachable within a 15% cap)
  - max_positions 8 -> 6             (cannot hedge a fully-deployed small book)
  - 100-share round-lot rule DROPPED -> whole-share (odd-lot) sizing
  - allow_fractional = False         (Schwab Slices cannot hold a resting stop)
  - options/wheel DISABLED until equity > $30K
  - hard 15% concentration cap, hedging OFF (insurance unaffordable)
"""
from dataclasses import dataclass


@dataclass
class TradingConfig10K:
    # ===== ACCOUNT =====
    account_equity: float = 10_000.0

    # ===== STRATEGY PARAMETERS =====
    max_positions: int = 6                # was 8
    position_size_pct: float = 0.15       # was 0.12 -> $1,500 notional cap
    max_portfolio_risk: float = 0.06      # unchanged

    # ===== SWING-SPECIFIC =====
    stop_loss_atr_mult: float = 2.0
    take_profit_atr_mult: float = 3.5
    rsi_oversold: float = 30.0
    rsi_overbought: float = 70.0

    # ===== POSITION SIZING (small-account floors) =====
    risk_per_trade_pct: float = 0.015          # 1.5% = $150 base target
    risk_per_trade_pct_high_conv: float = 0.02 # 2.0% = $200, score>=9.0 only
    atr_period: int = 14
    use_atr_sizing: bool = True
    min_position_notional: float = 500.0       # 5% floor; skip if below
    max_position_notional: float = 1_500.0     # 15% cap
    round_lot_shares: int = 1                  # 100-share rule DROPPED
    allow_fractional: bool = False             # Slices have no resting stop

    # ===== HOLD LAYER =====
    hold_position_size_pct: float = 0.15
    hold_max_positions: int = 2          # was 5

    # ===== MOONSHOT LAYER =====
    moonshot_size_pct: float = 0.05
    moonshot_max_positions: int = 1      # was 3
    moonshot_score_threshold: float = 8.0

    # ===== OPTIONS (disabled at this account size) =====
    options_enabled: bool = False               # premium eats whole risk budget
    options_min_equity_to_enable: float = 30_000.0

    # ===== RISK MANAGEMENT =====
    max_correlation: float = 0.7
    sector_max_pct: float = 0.35
    concentration_cap_pct: float = 0.15  # hard cap; NO hedging (unaffordable)
    hedge_enabled: bool = False
    daily_loss_limit_pct: float = 0.03
    var_confidence: float = 0.95
    max_drawdown_limit_pct: float = 0.20
    circuit_breaker_enabled: bool = True

    # ===== DATA / EXECUTION =====
    data_source: str = "schwab"
    lookback_days: int = 100
    paper_trading: bool = False          # live Schwab on migration
    commission: float = 0.0
    slippage_pct: float = 0.001
    min_dollar_volume: float = 5_000_000

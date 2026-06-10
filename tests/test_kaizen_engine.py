"""
tests/test_kaizen_engine.py — unit tests for the autonomous Kaizen engine.

Covers: PerformanceDigest computation on mock trade/equity data, each
HypothesisGenerator rule trigger, KaizenState round-trips + staleness,
QueueWriter numbering + tag dedup, and AutoImplementer patch writing.
"""

import json
from datetime import date, datetime
from pathlib import Path

import pytest

import kaizen_engine as ke
from kaizen_engine import (
    PerformanceDigest,
    HypothesisGenerator,
    KaizenState,
    QueueWriter,
    AutoImplementer,
    KaizenDigest,
    LayerStat,
    ScoreBucketStat,
)


# ---------------------------------------------------------------------------
# Helpers / fixtures
# ---------------------------------------------------------------------------
def _write_jsonl(path: Path, records):
    path.write_text("\n".join(json.dumps(r) for r in records) + "\n", encoding="utf-8")


def _closed(symbol, layer, pnl, score, entry_date, exit_date, exit_reason="full_tp",
            days_held=None):
    rec = {
        "symbol": symbol, "layer": layer, "entry_date": entry_date,
        "exit_date": exit_date, "entry_price": 100.0,
        "exit_price": 100.0 + pnl / 10.0, "pnl": pnl,
        "pnl_pct": pnl / 1000.0, "exit_reason": exit_reason, "score": score,
    }
    if days_held is not None:
        rec["days_held"] = days_held
    return rec


@pytest.fixture
def as_of():
    return datetime(2026, 6, 10, 23, 0, 0)


# ---------------------------------------------------------------------------
# PerformanceDigest
# ---------------------------------------------------------------------------
def test_digest_basic_metrics(tmp_path, as_of):
    trade_log = tmp_path / "trade_log.jsonl"
    records = [
        # genuine multi-day winner
        _closed("AAA", "SWING", 200.0, 8.5, "2026-06-01", "2026-06-05", days_held=4),
        # genuine multi-day loser
        _closed("BBB", "SWING", -100.0, 9.0, "2026-06-02", "2026-06-06", days_held=4),
        # churn (same-day) — should be excluded from expectancy/PF/hold
        _closed("CCC", "SWING", 5.0, 8.0, "2026-06-03", "2026-06-03"),
        _closed("DDD", "SWING", -5.0, 8.0, "2026-06-03", "2026-06-03"),
        # an open/rejected order record (no exit_price) — ignored entirely
        {"symbol": "EEE", "layer": "SWING", "action": "entry", "entry_price": 50.0},
    ]
    _write_jsonl(trade_log, records)

    pd = PerformanceDigest(trade_log_path=trade_log,
                           equity_log_path=tmp_path / "equity.csv",
                           as_of=as_of)
    d = pd.build()

    assert d.n_closed_trades == 4
    # win rate over all 4 closed: AAA win, CCC win = 2/4
    assert d.rolling_win_rate == pytest.approx(0.5)
    # expectancy over genuine only (AAA, BBB): (200 - 100)/2 = 50
    assert d.expectancy == pytest.approx(50.0)
    # profit factor over genuine: 200 / 100 = 2.0
    assert d.profit_factor == pytest.approx(2.0)
    # avg hold over genuine: (4 + 4)/2 = 4
    assert d.avg_hold_days == pytest.approx(4.0)
    # churn rate: 2 of 4 closed are same-day
    assert d.churn_rate == pytest.approx(0.5)
    # no equity log -> sharpe 0
    assert d.rolling_sharpe == 0.0


def test_digest_score_buckets_and_layers(tmp_path, as_of):
    trade_log = tmp_path / "trade_log.jsonl"
    records = [
        _closed("A", "SWING", 10.0, 8.0, "2026-06-01", "2026-06-02"),   # 7.8-8.2 win
        _closed("B", "SWING", -10.0, 8.1, "2026-06-01", "2026-06-02"),  # 7.8-8.2 loss
        _closed("C", "SWING", 10.0, 8.5, "2026-06-01", "2026-06-02"),   # 8.2-8.6 win
        _closed("D", "FUTURES", -10.0, 9.5, "2026-06-01", "2026-06-02"),  # 9.0+ loss, FUTURES
        _closed("E", "FUTURES", -10.0, 9.0, "2026-06-01", "2026-06-02"),  # 9.0+ loss, FUTURES
    ]
    _write_jsonl(trade_log, records)
    pd = PerformanceDigest(trade_log_path=trade_log,
                           equity_log_path=tmp_path / "e.csv", as_of=as_of)
    d = pd.build()

    assert d.score_bucket_stats["7.8-8.2"].n_trades == 2
    assert d.score_bucket_stats["7.8-8.2"].win_rate == pytest.approx(0.5)
    assert d.score_bucket_stats["8.2-8.6"].n_trades == 1
    assert d.score_bucket_stats["9.0+"].n_trades == 2
    assert "FUTURES" in d.layer_stats
    assert d.layer_stats["FUTURES"].n_trades == 2
    assert d.layer_stats["FUTURES"].win_rate == 0.0


def test_digest_macro_veto_rate(tmp_path, as_of):
    trade_log = tmp_path / "trade_log.jsonl"
    records = [
        _closed("A", "SWING", -10.0, 8.0, "2026-06-01", "2026-06-02",
                exit_reason="macro_veto_close"),
        _closed("B", "SWING", 10.0, 8.0, "2026-06-01", "2026-06-02",
                exit_reason="full_tp"),
    ]
    _write_jsonl(trade_log, records)
    pd = PerformanceDigest(trade_log_path=trade_log,
                           equity_log_path=tmp_path / "e.csv", as_of=as_of)
    assert pd.build().macro_veto_rate == pytest.approx(0.5)


def test_digest_rolling_sharpe_from_equity(tmp_path, as_of):
    trade_log = tmp_path / "trade_log.jsonl"
    _write_jsonl(trade_log, [_closed("A", "SWING", 10.0, 8.0, "2026-06-01", "2026-06-02")])
    equity = tmp_path / "equity.csv"
    equity.write_text(
        "date,equity\n"
        "2026-06-01,100000\n"
        "2026-06-02,100500\n"
        "2026-06-03,101000\n"
        "2026-06-04,101200\n",
        encoding="utf-8",
    )
    pd = PerformanceDigest(trade_log_path=trade_log, equity_log_path=equity, as_of=as_of)
    sharpe = pd.build().rolling_sharpe
    assert sharpe > 0  # steadily rising equity -> positive Sharpe


def test_digest_empty_log(tmp_path, as_of):
    pd = PerformanceDigest(trade_log_path=tmp_path / "missing.jsonl",
                           equity_log_path=tmp_path / "missing.csv", as_of=as_of)
    d = pd.build()
    assert d.n_closed_trades == 0
    assert d.rolling_win_rate == 0.0
    assert d.profit_factor == 0.0


# ---------------------------------------------------------------------------
# HypothesisGenerator rules
# ---------------------------------------------------------------------------
def _digest(**overrides) -> KaizenDigest:
    base = dict(
        as_of="2026-06-10T23:00:00",
        n_closed_trades=50,
        rolling_win_rate=0.6,
        expectancy=20.0,
        profit_factor=1.5,
        avg_hold_days=4.0,
        layer_stats={},
        score_bucket_stats={},
        churn_rate=0.0,
        macro_veto_rate=0.0,
        rolling_sharpe=1.0,
    )
    base.update(overrides)
    return KaizenDigest(**base)


def _ids(hyps):
    return {h.id for h in hyps}


def test_rule_churn_guard_triggers():
    hyps = HypothesisGenerator().generate(_digest(churn_rate=0.5))
    h = next(h for h in hyps if h.id == "K_CHURN_GUARD")
    assert h.priority == 1 and h.auto_implement is False


def test_rule_futures_pause_triggers():
    layer = {"FUTURES": LayerStat("FUTURES", 4, 0.0, -50.0)}
    hyps = HypothesisGenerator().generate(_digest(layer_stats=layer))
    h = next(h for h in hyps if h.id == "K_FUTURES_PAUSE")
    assert h.priority == 1 and h.auto_implement is True


def test_rule_futures_pause_skips_below_min_trades():
    layer = {"FUTURES": LayerStat("FUTURES", 2, 0.0, -50.0)}
    hyps = HypothesisGenerator().generate(_digest(layer_stats=layer))
    assert "K_FUTURES_PAUSE" not in _ids(hyps)


def test_rule_macro_entry_gate_triggers():
    hyps = HypothesisGenerator().generate(_digest(macro_veto_rate=0.20))
    assert "K_MACRO_ENTRY_GATE" in _ids(hyps)


def test_rule_entry_threshold_up_two_hypotheses():
    hyps = HypothesisGenerator().generate(
        _digest(rolling_win_rate=0.30, expectancy=-100.0))
    ids = _ids(hyps)
    assert "K_ENTRY_THRESHOLD_UP_8.05" in ids
    assert "K_ENTRY_THRESHOLD_UP_8.30" in ids
    # distinct tags so QueueWriter does not dedup one away
    tags = {h.tag for h in hyps if h.id.startswith("K_ENTRY_THRESHOLD_UP")}
    assert len(tags) == 2


def test_rule_score_bucket_filter_triggers():
    buckets = {"7.8-8.2": ScoreBucketStat("7.8-8.2", 8, 0.20)}
    hyps = HypothesisGenerator().generate(_digest(score_bucket_stats=buckets))
    assert "K_SCORE_BUCKET_FILTER" in _ids(hyps)


def test_rule_hold_period_triggers():
    hyps = HypothesisGenerator().generate(_digest(avg_hold_days=0.5))
    h = next(h for h in hyps if h.id == "K_HOLD_PERIOD")
    assert h.auto_implement is False


def test_rule_sizing_reduction_triggers():
    hyps = HypothesisGenerator().generate(_digest(profit_factor=0.5))
    h = next(h for h in hyps if h.id == "K_SIZING_REDUCTION")
    assert h.auto_implement is False


def test_new_signal_always_generated_even_with_few_trades():
    hyps = HypothesisGenerator().generate(_digest(n_closed_trades=2))
    ids = _ids(hyps)
    assert "K_NEW_SIGNAL_RESEARCH" in ids
    # win-rate-dependent rules suppressed under the min-trade floor
    assert "K_CHURN_GUARD" not in ids


def test_healthy_digest_only_new_signal():
    hyps = HypothesisGenerator().generate(_digest())
    assert _ids(hyps) == {"K_NEW_SIGNAL_RESEARCH"}


# ---------------------------------------------------------------------------
# KaizenState
# ---------------------------------------------------------------------------
def test_state_round_trip(tmp_path):
    p = tmp_path / "state.json"
    st = KaizenState(path=p, today=date(2026, 6, 10))
    assert not st.is_tested("K_X")
    st.mark_queued("K_X")
    assert st.is_tested("K_X")
    assert not st.is_implemented("K_X")
    st.mark_implemented("K_X", result="OOS_SHARPE_DELTA=+0.2")
    st.save()

    st2 = KaizenState(path=p, today=date(2026, 6, 10))
    assert st2.is_tested("K_X")
    assert st2.is_implemented("K_X")
    assert st2.get_days_since_queued("K_X") == 0


def test_state_days_since_queued_staleness(tmp_path):
    p = tmp_path / "state.json"
    st = KaizenState(path=p, today=date(2026, 6, 1))
    st.mark_queued("K_Y")
    st.save()
    later = KaizenState(path=p, today=date(2026, 6, 20))
    assert later.get_days_since_queued("K_Y") == 19


def test_state_record_digest_increments_cycle(tmp_path):
    p = tmp_path / "state.json"
    st = KaizenState(path=p, today=date(2026, 6, 10))
    st.record_digest(_digest())
    assert st.cycle_count == 1
    st.record_digest(_digest())
    assert st.cycle_count == 2


# ---------------------------------------------------------------------------
# QueueWriter
# ---------------------------------------------------------------------------
def test_queue_writer_numbers_and_appends(tmp_path):
    q = tmp_path / "queue.md"
    q.write_text("# Queue\n\n## N-027: existing — BUILD\n\n## N-028: another — BUILD\n",
                 encoding="utf-8")
    qw = QueueWriter(path=q, today=date(2026, 6, 10))
    hyps = HypothesisGenerator().generate(_digest(churn_rate=0.5))  # churn + new_signal
    written = qw.append_hypotheses(hyps)
    text = q.read_text(encoding="utf-8")
    assert "## N-029:" in text
    assert "## N-030:" in text
    assert set(written) == {"K_CHURN_GUARD", "K_NEW_SIGNAL_RESEARCH"}


def test_queue_writer_dedups_by_tag(tmp_path):
    q = tmp_path / "queue.md"
    # tag already present in the live queue file
    q.write_text("# Queue\n\n## N-001: x — BUILD\n**Tag:** NIGHT_REVIEW_CHURN_GUARD\n",
                 encoding="utf-8")
    qw = QueueWriter(path=q, today=date(2026, 6, 10))
    churn = next(h for h in HypothesisGenerator().generate(_digest(churn_rate=0.5))
                 if h.id == "K_CHURN_GUARD")
    written = qw.append_hypotheses([churn])
    assert written == []  # deduped, nothing written


def test_queue_writer_empty_file_starts_at_001(tmp_path):
    q = tmp_path / "queue.md"
    qw = QueueWriter(path=q, today=date(2026, 6, 10))
    new_sig = next(h for h in HypothesisGenerator().generate(_digest())
                   if h.id == "K_NEW_SIGNAL_RESEARCH")
    qw.append_hypotheses([new_sig])
    assert "## N-001:" in q.read_text(encoding="utf-8")


# ---------------------------------------------------------------------------
# AutoImplementer
# ---------------------------------------------------------------------------
def test_auto_implementer_patches_auto_implementable(tmp_path):
    quant_log = tmp_path / "quant.md"
    quant_log.write_text(
        "# log\n\n"
        "IMPLEMENT_NOW: K_FUTURES_PAUSE OOS_SHARPE_DELTA=+0.30 "
        "CONFIG_KEY=FUTURES_LAYER_ENABLED NEW_VALUE=False\n",
        encoding="utf-8",
    )
    patches = tmp_path / "kaizen_patches.py"
    state = KaizenState(path=tmp_path / "state.json", today=date(2026, 6, 10))
    impl = AutoImplementer(quant_log_path=quant_log, patches_path=patches,
                           state=state, today=date(2026, 6, 10))
    actions = impl.run()

    assert len(actions) == 1 and actions[0]["action"] == "patched"
    body = patches.read_text(encoding="utf-8")
    assert 'KAIZEN_PATCHES[\'FUTURES_LAYER_ENABLED\'] = False' in body
    assert "kaizen:K_FUTURES_PAUSE" in body
    assert state.is_implemented("K_FUTURES_PAUSE")


def test_auto_implementer_review_only_not_patched(tmp_path):
    quant_log = tmp_path / "quant.md"
    quant_log.write_text(
        "IMPLEMENT_NOW: K_SIZING_REDUCTION OOS_SHARPE_DELTA=+0.10 "
        "CONFIG_KEY=RISK_PCT NEW_VALUE=0.5\n",
        encoding="utf-8",
    )
    patches = tmp_path / "kaizen_patches.py"
    state = KaizenState(path=tmp_path / "state.json", today=date(2026, 6, 10))
    impl = AutoImplementer(quant_log_path=quant_log, patches_path=patches,
                           state=state, today=date(2026, 6, 10))
    actions = impl.run()
    assert actions[0]["action"] == "review_required"
    assert not patches.exists()  # nothing written for review-only
    assert not state.is_implemented("K_SIZING_REDUCTION")


def test_auto_implementer_skips_already_implemented(tmp_path):
    quant_log = tmp_path / "quant.md"
    quant_log.write_text(
        "IMPLEMENT_NOW: K_FUTURES_PAUSE OOS_SHARPE_DELTA=+0.30 "
        "CONFIG_KEY=FUTURES_LAYER_ENABLED NEW_VALUE=False\n",
        encoding="utf-8",
    )
    patches = tmp_path / "kaizen_patches.py"
    state = KaizenState(path=tmp_path / "state.json", today=date(2026, 6, 10))
    state.mark_implemented("K_FUTURES_PAUSE")
    impl = AutoImplementer(quant_log_path=quant_log, patches_path=patches,
                           state=state, today=date(2026, 6, 10))
    assert impl.run() == []  # already implemented (or reverted) -> not re-added


def test_auto_implementer_value_coercion(tmp_path):
    quant_log = tmp_path / "quant.md"
    quant_log.write_text(
        "IMPLEMENT_NOW: K_ENTRY_THRESHOLD_UP_8.05 OOS_SHARPE_DELTA=+0.15 "
        "CONFIG_KEY=SWING_MIN_SCORE NEW_VALUE=8.05\n",
        encoding="utf-8",
    )
    patches = tmp_path / "kaizen_patches.py"
    state = KaizenState(path=tmp_path / "state.json", today=date(2026, 6, 10))
    impl = AutoImplementer(quant_log_path=quant_log, patches_path=patches,
                           state=state, today=date(2026, 6, 10))
    impl.run()
    body = patches.read_text(encoding="utf-8")
    assert "KAIZEN_PATCHES['SWING_MIN_SCORE'] = 8.05" in body


# ---------------------------------------------------------------------------
# End-to-end cycle
# ---------------------------------------------------------------------------
def test_run_hypothesis_cycle_force(tmp_path, monkeypatch):
    # Redirect all engine paths into tmp_path so the real repo files are untouched.
    trade_log = tmp_path / "trade_log.jsonl"
    _write_jsonl(trade_log, [
        _closed("A", "SWING", -200.0, 8.0, "2026-06-03", "2026-06-03",
                exit_reason="threshold_tie") for _ in range(20)
    ])
    monkeypatch.setattr(ke, "TRADE_LOG_PATH", trade_log)
    monkeypatch.setattr(ke, "EQUITY_LOG_PATH", tmp_path / "equity.csv")
    monkeypatch.setattr(ke, "STATE_PATH", tmp_path / "state.json")
    monkeypatch.setattr(ke, "NIGHT_QUEUE_PATH", tmp_path / "queue.md")
    monkeypatch.setattr(ke, "QUANT_LOG_PATH", tmp_path / "quant.md")
    monkeypatch.setattr(ke, "PATCHES_PATH", tmp_path / "kaizen_patches.py")

    summary = ke.run_hypothesis_cycle(force=True)
    assert summary["hypotheses_generated"] >= 1
    assert summary["hypotheses_queued"] >= 1
    # state + queue + quant log were written
    assert (tmp_path / "state.json").exists()
    assert (tmp_path / "queue.md").exists()
    assert "KAIZEN_CYCLE" in (tmp_path / "quant.md").read_text(encoding="utf-8")

    # Second run should skip the already-queued hypotheses (idempotent-ish).
    summary2 = ke.run_hypothesis_cycle(force=True)
    assert summary2["hypotheses_queued"] == 0


def test_run_hypothesis_cycle_respects_off_peak(monkeypatch):
    monkeypatch.setattr(ke, "_in_off_peak", lambda: False)
    summary = ke.run_hypothesis_cycle(force=False)
    assert summary.get("skipped") == "not_off_peak"

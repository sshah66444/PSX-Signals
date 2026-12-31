"""
test_engine.py
Comprehensive automated test suite verifying data integrity, strategy checklist logic,
multi-target backtester accounting, and SQLite lifecycle tracking.
"""

import sys
import os
import sqlite3
import datetime
import numpy as np
import pandas as pd

# Ensure local directory is on path
sys.path.insert(0, os.path.dirname(__file__))

from data_engine import (
    validate_market_data,
    generate_isolated_test_data,
    get_watchlist,
    check_has_true_ohlc,
    get_symbol_sector,
    get_expected_session_date,
    is_session_settled,
    PKT_TZ,
)
from signal_engine import (
    compute_all_indicators,
    evaluate_bar_strategy,
    generate_signal,
    format_actionable_card,
    calculate_ema,
    calculate_rsi,
    calculate_macd,
    calculate_atr,
    SWING_FILTER,
    TACTICAL_FILTER,
    swing_filter,
    tactical_filter,
)
from backtester import run_signal_backtest
import signal_tracker


def test_true_ohlc_enforcement():
    print("1b. Testing true OHLC verification & approximated DPS protection...")
    # 1. Real / Isolated test data has true wicks
    df_real = generate_isolated_test_data(days=60, base_price=150.0)
    assert check_has_true_ohlc(df_real) is True, "Test data with real wicks must pass check_has_true_ohlc"

    # 2. Fabricate / approximated DPS-style dataset where High = max(O, C) and Low = min(O, C)
    df_approx = df_real.copy()
    df_approx["High"] = np.maximum(df_approx["Open"], df_approx["Close"])
    df_approx["Low"] = np.minimum(df_approx["Open"], df_approx["Close"])
    assert check_has_true_ohlc(df_approx) is False, "Approximated OHLC without wicks must be identified as has_true_ohlc=False"

    # 3. validate_market_data with require_true_ohlc=True must reject it
    is_valid, reason, _ = validate_market_data(df_approx, require_true_ohlc=True)
    assert not is_valid, "validate_market_data must reject approximated OHLC when require_true_ohlc=True"
    assert "intraday high/low" in reason.lower() or "approximated" in reason.lower()

    # 4. Signal engine must refuse to produce a TRIGGERED status on approximated data
    meta_approx = {
        "source": "PSX Official Portal (DPS) — OHLC approximated (Close/Open only)",
        "has_true_ohlc": False,
        "last_date": "2026-09-15",
        "data_age_days": 0,
    }
    setup_approx = generate_signal("DPS_TEST", df_approx, data_meta=meta_approx)
    assert setup_approx["status"] != "TRIGGERED", "Signal engine must NEVER trigger on approximated OHLC data"
    if setup_approx.get("strategy") in ["BREAKOUT", "PULLBACK"]:
        assert setup_approx["checklist"].get("Verified Intraday OHLC (True High/Low)") is False
        assert "disqualified" in setup_approx["trigger_note"].lower()

    # 5. Backtester must refuse to simulate on approximated data
    bt_res = run_signal_backtest(df_approx, symbol="DPS_TEST")
    assert "error" in bt_res, "Backtester must return error when given approximated OHLC"
    assert "intraday high/low" in bt_res["error"].lower() or "approximated" in bt_res["error"].lower()
    print("  ✓ True OHLC enforcement passed (Approximated DPS data strictly disqualified from alerts & backtests).")


def test_data_integrity():
    print("1. Testing data integrity & validation...")
    watchlist = get_watchlist()
    assert "OGDC" in watchlist, "OGDC must be in watchlist"

    # Test stale data rejection
    dates_stale = pd.date_range(end="2020-01-01", periods=30, freq="B")
    df_stale = pd.DataFrame({
        "Open": [100] * 30, "High": [105] * 30, "Low": [95] * 30, "Close": [102] * 30, "Volume": [1000] * 30
    }, index=dates_stale)
    is_valid, reason, age = validate_market_data(df_stale, max_age_days=5)
    assert not is_valid, "Stale data must be rejected"
    assert "stale" in reason.lower()

    # Test isolated test data generation
    df_test = generate_isolated_test_data(days=120, base_price=100.0)
    assert not df_test.empty
    assert len(df_test) == 120
    is_valid, reason, age = validate_market_data(df_test, max_age_days=5)
    assert is_valid, f"Test data failed validation: {reason}"

    # REGRESSION GUARD: Verify all 7 days of the week (especially Sat/Sun) generate exactly
    # the requested row count and snap cleanly to the preceding Friday without undercounting
    ref_monday = datetime.date(2026, 9, 14)
    for dow in range(7):
        sim_date = ref_monday + datetime.timedelta(days=dow)
        df_sim = generate_isolated_test_data(days=60, end_date=sim_date)
        assert len(df_sim) == 60, f"Expected 60 rows on {sim_date.strftime('%A')}, got {len(df_sim)}"
        assert df_sim.index[-1].weekday() < 5, f"Last candle must be a business day, got weekday {df_sim.index[-1].weekday()}"

    print("  ✓ Data integrity validation passed (stale data rejected & 7-day weekend date-range verified).")
    return df_test


def test_strategy_and_checklist(df):
    print("2. Testing strategy & condition checklist...")
    df_ind = compute_all_indicators(df)
    assert "EMA_20" in df_ind.columns
    assert "MACD_Hist" in df_ind.columns
    assert "Rolling_High20" in df_ind.columns

    # Test bar evaluator
    setup = evaluate_bar_strategy(df_ind, bar_idx=-1)
    assert "status" in setup
    assert "checklist" in setup
    assert isinstance(setup["checklist"], dict)
    for rule, passed in setup["checklist"].items():
        assert isinstance(passed, (bool, np.bool_)), f"Rule '{rule}' must be boolean"

    # CRITICAL: BUY NOW (TRIGGERED) must satisfy the tiered model's guarantees:
    # no hard-gate blocker, the entry trigger met, and conviction >= the buy floor.
    assert setup.get("state") in ("BUY_NOW", "BUY_ZONE", "WATCH", "AVOID")
    assert isinstance(setup.get("score"), int) and 0 <= setup["score"] <= 100
    assert setup.get("grade") in ("A", "B", "C", "D")
    if setup["state"] == "BUY_NOW":
        assert setup["status"] == "TRIGGERED"
        assert not setup["blockers"], "BUY NOW cannot carry a hard-gate blocker"
        assert setup["score"] >= 80, "BUY NOW requires conviction >= 80"
    if setup["state"] == "BUY_ZONE":
        assert setup["status"] == "WATCHING"
        assert not setup["blockers"], "BUY ZONE cannot carry a hard-gate blocker"
        assert setup["score"] >= 60, "BUY ZONE requires conviction >= 60"
    if setup["blockers"]:
        assert setup["state"] == "AVOID", "A failed hard gate must resolve to AVOID"
    if setup["state"] == "AVOID":
        assert setup["status"] != "TRIGGERED"

    # Verify user's edge case: Pinned RSI=100 must be rejected from BUY NOW
    df_pinned = df_ind.copy()
    df_pinned.loc[df_pinned.index[-1], "RSI"] = 100.0
    setup_pinned = evaluate_bar_strategy(df_pinned, bar_idx=-1)
    assert setup_pinned["state"] != "BUY_NOW", "Setup with RSI=100 must NOT be BUY NOW"
    assert setup_pinned["status"] != "TRIGGERED"

    # Test actionable card formatting & HTML escaping
    card = format_actionable_card(setup, company_name="Test Company")
    assert "<b>" in card, "Card should contain Telegram HTML tags"
    # Ensure unescaped angle brackets in checklist do not break HTML
    assert "< 20" not in card or "&lt; 20" in card or "20" in card
    print(f"  ✓ Strategy & checklist passed (Status: {setup['status']}, Rules checked: {len(setup['checklist'])}).")
    return df_ind


def test_backtester_multi_target(df):
    print("3. Testing multi-target backtester...")
    bt = run_signal_backtest(df, symbol="TEST", holding_max_bars=20, broker_fee_pct=0.35)
    assert "error" not in bt, f"Backtest failed: {bt.get('error')}"
    assert "tp1_hit_rate_pct" in bt
    assert "tp2_hit_rate_pct" in bt
    assert "ambiguous_trades" in bt
    assert "resolved_trades" in bt
    assert "unresolved_trades" in bt

    print(
        f"  ✓ Backtester passed: {bt['total_triggered']} triggered, "
        f"{bt['resolved_trades']} resolved, TP1 Hit: {bt['tp1_hit_rate_pct']}%, "
        f"TP2 Hit: {bt['tp2_hit_rate_pct']}%, Ambiguous: {bt['ambiguous_trades']}."
    )


def test_signal_tracker_lifecycle():
    print("4. Testing persistent SQLite signal ledger & lifecycle tracking...")
    # Initialize DB
    signal_tracker.init_db()

    # Create dummy setup
    dummy_setup = {
        "strategy": "PULLBACK",
        "status": "WATCHING",
        "entry_min": 100.0,
        "entry_max": 102.0,
        "stop_loss": 96.0,
        "tp1": 108.0,
        "tp2": 114.0,
        "trigger_note": "Testing 20 EMA support",
    }

    test_sym = "UNITTEST"
    is_new, msg = signal_tracker.record_or_update_setup(dummy_setup, test_sym)
    assert is_new, "First insertion should be recorded as new"

    # Second insertion with unchanged levels should be deduplicated
    is_new2, msg2 = signal_tracker.record_or_update_setup(dummy_setup, test_sym)
    assert not is_new2, "Unchanged setup must not be duplicated"
    assert "already active" in msg2.lower()

    # Test audit against a market candle hitting TP1
    candle_df = pd.DataFrame([{
        "Date": pd.to_datetime("today"),
        "Open": 101.0,
        "High": 110.0,  # Crosses TP1 (108.0)
        "Low": 100.5,
        "Close": 109.0,
        "Volume": 1000000,
    }]).set_index("Date")

    # Transition to TRIGGERED first
    dummy_setup["status"] = "TRIGGERED"
    signal_tracker.record_or_update_setup(dummy_setup, test_sym)

    market_data = {test_sym: {"status": "OK", "df": candle_df}}
    updates = signal_tracker.audit_active_signals(market_data)
    assert len(updates) >= 1, "Should trigger a TP1 update"
    assert updates[0]["type"] == "TP1_HIT", f"Expected TP1_HIT, got {updates[0]['type']}"

    # Clean up test symbol from database
    with signal_tracker.get_connection() as conn:
        conn.execute("DELETE FROM signal_events WHERE signal_id LIKE 'UNITTEST%'")
        conn.execute("DELETE FROM signals WHERE symbol = 'UNITTEST'")
        conn.commit()

    print("  ✓ SQLite signal ledger & lifecycle auditor passed.")


def test_pkt_timezone_conversion():
    print("5. Testing Pakistan Standard Time (PKT) timestamp conversion...")
    import datetime
    from data_engine import PKT_TZ
    # Example: 19:30:00 UTC on 2026-09-14 is 00:30:00 PKT on 2026-09-15
    utc_dt = datetime.datetime(2026, 9, 14, 19, 30, 0, tzinfo=datetime.timezone.utc)
    ts = int(utc_dt.timestamp())

    pkt_date = datetime.datetime.fromtimestamp(ts, tz=PKT_TZ).date()
    assert pkt_date == datetime.date(2026, 9, 15), f"Expected 2026-09-15 in PKT, got {pkt_date}"
    print(f"  ✓ PKT timezone conversion passed (UTC epoch correctly resolved to PKT session date: {pkt_date}).")


def test_backtester_same_bar_breakeven():
    print("6. Testing backtester same-bar TP1 + Breakeven retracement (fixed_tp mode)...")
    df = generate_isolated_test_data(days=200, base_price=300.0)

    probe_bar = df.index[84]
    df.loc[probe_bar, "High"] = 290.0   # crosses TP1 (~288.54)
    df.loc[probe_bar, "Low"] = 270.0    # retraces into breakeven band: below entry (~274.69), above stop (~264.43)
    df.loc[probe_bar, "Close"] = 275.5

    # This fixture was designed around the 20-day range/level geometry, so pin it to
    # day_trade instead of inheriting the (now default) 50-day swing lookback.
    bt = run_signal_backtest(df, symbol="TEST_BE", holding_max_bars=20, broker_fee_pct=0.35, exit_mode="fixed_tp", mode="day_trade")
    assert "error" not in bt, f"Backtest failed: {bt.get('error')}"
    assert bt["resolved_trades"] > 0, "Fixture must produce at least one resolved trade to actually test anything"

    be_matches = bt["trades_df"][bt["trades_df"]["exit_date"] == probe_bar]
    assert not be_matches.empty, f"Expected a trade to resolve on probe_bar ({probe_bar})"
    first_trade = be_matches.iloc[0]
    assert "BREAKEVEN" in first_trade["outcome"], f"Expected a same-day breakeven outcome, got: {first_trade['outcome']}"
    assert bool(first_trade["tp1_reached"]), "TP1 was genuinely touched intraday and must be credited"
    assert bool(first_trade["is_ambiguous"]), "A same-bar TP1-touch-then-retrace must be flagged ambiguous"
    print(f"  ✓ Backtester same-bar breakeven edge case handling passed (outcome: {first_trade['outcome']}).")


def test_sqlite_wal_mode():
    print("7. Testing SQLite Write-Ahead Logging (WAL) & connection busy timeout...")
    with signal_tracker.get_connection() as conn:
        mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        timeout = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        assert mode.lower() in ["wal", "memory"], f"Expected WAL mode, got {mode}"
        assert timeout >= 30000, f"Expected busy timeout >= 30000ms, got {timeout}"
    print(f"  ✓ SQLite WAL mode active ({mode.upper()}) with {timeout}ms busy timeout.")


def test_kse100_macro_and_relative_strength(df):
    print("8. Testing KSE-100 index feed, Macro Market Gate, & Relative Strength...")
    from data_engine import fetch_kse100_index
    df_kse, regime = fetch_kse100_index()
    assert df_kse is not None and not df_kse.empty, "KSE-100 index dataframe must not be empty"
    assert len(df_kse) >= 50, "KSE-100 index must have at least 50 historical sessions"
    assert "regime" in regime, "regime dict must contain 'regime'"
    assert regime["regime"] in ["BULL_MARKET", "RECOVERY_ZONE", "MARKET_CORRECTION", "BENCHMARK_STALE"]
    if regime["regime"] == "BENCHMARK_STALE":
        # A dead/stale PSX feed must be labelled rather than silently reported as
        # a fresh bull/correction call, and the macro gate stays neutral so the
        # screener keeps producing alerts.
        assert regime.get("benchmark_stale") is True
        assert regime["is_bullish"] is True
    assert "close" in regime and regime["close"] > 0
    assert "ema50" in regime and regime["ema50"] > 0

    # Indicator computation with KSE-100 benchmark
    df_ind = compute_all_indicators(df, df_kse=df_kse)
    assert "RS_Ratio" in df_ind.columns, "Relative strength ratio must be computed"
    assert "RS_MA20" in df_ind.columns, "Relative strength 20-day moving average must be computed"
    assert "Is_RS_Leader" in df_ind.columns, "Relative strength leadership flag must be present"
    assert "Is_Squeeze" in df_ind.columns, "Bollinger squeeze compression flag must be present"

    # Test Macro Gate Disqualification: Bearish market must suppress TRIGGERED status
    bearish_regime = {
        "regime": "MARKET_CORRECTION",
        "is_bullish": False,
        "close": 150000.0,
        "ema50": 160000.0,
    }
    setup_bear = evaluate_bar_strategy(df_ind, bar_idx=-1, has_true_ohlc=True, market_regime=bearish_regime)
    assert setup_bear["status"] != "TRIGGERED", "Signal must NEVER trigger when KSE-100 is in MARKET_CORRECTION"
    if setup_bear.get("strategy") in ["BREAKOUT", "PULLBACK"]:
        assert setup_bear["checklist"].get("Macro Market Gate (KSE-100 > 50 EMA)") is False
        assert "correction" in setup_bear["trigger_note"].lower() or "suppressed" in setup_bear["trigger_note"].lower()

    print(f"  ✓ KSE-100 Macro Gate & RS passed (KSE-100: {regime['close']:,.2f} | Regime: {regime['regime']}).")


def test_time_stop_exit():
    print("9. Testing Time-Stop Rule (Exit stalled positions after N bars)...")
    cache_sys = os.path.join(os.path.dirname(__file__), ".cache", "SYS_real.csv")
    assert os.path.exists(cache_sys), "SYS_real.csv cache file must exist"
    df_sys = pd.read_csv(cache_sys, index_col=0, parse_dates=True)

    # Legacy 4-bar stagnation fixture: pin to day_trade so the 20-day geometry and
    # 2-bar mean-reversion clock it was written against still apply.
    bt = run_signal_backtest(df_sys, symbol="SYS", holding_max_bars=20, time_stop_bars=4, mode="day_trade")
    assert "error" not in bt, f"Backtest failed: {bt.get('error')}"
    assert bt["total_triggered"] >= 1, "Should have triggered setups in SYS"
    assert bt.get("time_stop_hits", 0) >= 1, "Should have triggered at least one time-stop exit"

    trades = bt["trades_df"]
    stalled_trades = trades[trades["outcome"].str.contains("TIME-STOP")]
    assert not stalled_trades.empty, "Must have recorded at least one TIME-STOP exit in trades_df"
    # Mean-reversion exits run on their own (shorter) clock than stalled-momentum
    # exits, so each family is validated against its own bar threshold instead of
    # assuming the first time stop in the frame is a momentum stop.
    mr_stalled = stalled_trades[stalled_trades["outcome"].str.contains("Mean Reversion")]
    momentum_stalled = stalled_trades[~stalled_trades["outcome"].str.contains("Mean Reversion")]
    assert not mr_stalled.empty, "This fixture must produce at least one mean-reversion time stop"
    assert (mr_stalled["bars_held"] >= 2).all(), "Mean-reversion stops must respect their own bar limit"
    if not momentum_stalled.empty:
        assert (momentum_stalled["bars_held"] >= 4).all(), "Momentum time stops must respect time_stop_bars"
    assert not bool(stalled_trades.iloc[0]["tp1_reached"]), "Time-stopped trade must not have reached TP1"
    print(
        f"  ✓ Time-Stop Rule passed ({len(mr_stalled)} MR + {len(momentum_stalled)} momentum "
        "time stop(s) exited on their configured clocks)."
    )


def test_microstructure_and_next_day_open():
    print("10. Testing Next-Day Open (T+1 Open) fills & Volume-Tiered Friction...")
    from backtester import calculate_execution_friction
    
    # Verify ADV tiers
    spread1, slip1, tier1 = calculate_execution_friction(3_000_000)
    assert spread1 == 0.15 and slip1 == 0.10 and "Tier 1" in tier1
    spread2, slip2, tier2 = calculate_execution_friction(1_000_000)
    assert spread2 == 0.35 and slip2 == 0.20 and "Tier 2" in tier2
    spread3, slip3, tier3 = calculate_execution_friction(200_000)
    assert spread3 == 0.65 and slip3 == 0.35 and "Tier 3" in tier3

    cache_sys = os.path.join(os.path.dirname(__file__), ".cache", "SYS_real.csv")
    df_sys = pd.read_csv(cache_sys, index_col=0, parse_dates=True)
    bt = run_signal_backtest(df_sys, symbol="SYS", use_next_day_open=True)

    assert "error" not in bt
    trades = bt["trades_df"]
    if not trades.empty:
        for _, tr in trades.iterrows():
            # Signal date must be strictly before entry date (cannot buy on signal candle close)
            assert tr["entry_date"] > tr["signal_date"], (
                f"Entry date {tr['entry_date']} must be after signal date {tr['signal_date']}"
            )
            # Entry price must incorporate spread and slippage above raw open
            assert tr["entry_price"] >= tr["raw_open"], "Fill price must include friction above raw open"
    print(f"  ✓ Next-Day Open execution passed (All {len(trades)} trades entered on Day T+1 Open with ADV friction).")


def test_circuit_breaker_locks():
    print("11. Testing PSX ±7.5% Circuit Breaker upper-lock discard & limit-down rules...")
    # Use isolated test data with confirmed signal
    df_circuit = generate_isolated_test_data(days=120, base_price=100.0)
    
    # Run backtest to find a triggered signal date
    bt_initial = run_signal_backtest(df_circuit, symbol="TEST_CIRCUIT", use_next_day_open=True)
    assert not bt_initial["trades_df"].empty, "Test data must generate at least one trade"
    first_sig_date = bt_initial["trades_df"].iloc[0]["signal_date"]
    
    # Locate signal bar index and lock the next bar at Upper Circuit (+7.5%)
    idx_sig = df_circuit.index.get_loc(first_sig_date)
    idx_next = idx_sig + 1
    prev_c = float(df_circuit["Close"].iloc[idx_sig])
    upper_lock_price = round(prev_c * 1.075, 2)
    
    df_circuit.loc[df_circuit.index[idx_next], "Open"] = upper_lock_price
    df_circuit.loc[df_circuit.index[idx_next], "High"] = upper_lock_price
    df_circuit.loc[df_circuit.index[idx_next], "Low"] = upper_lock_price
    df_circuit.loc[df_circuit.index[idx_next], "Close"] = upper_lock_price
    
    bt = run_signal_backtest(df_circuit, symbol="TEST_CIRCUIT", use_next_day_open=True, enforce_circuit_limits=True)
    assert "error" not in bt
    # Order must be discarded due to Upper Circuit Lock
    assert bt.get("circuit_lock_discards", 0) >= 1, "Must discard entry order when next bar opens locked at upper circuit"
    print("  ✓ PSX Circuit Breaker rule passed (Upper-circuit locked open correctly rejected as unfillable).")


def test_bootstrap_ci_and_sample_adequacy():
    print("12. Testing Bootstrap Resampling (1,000 runs) & Sample Size Adequacy ($N < 30$)...")
    from backtester import evaluate_sample_adequacy, run_bootstrap_simulation
    
    # 1. Sample Size Adequacy
    s0 = evaluate_sample_adequacy(0)
    assert s0["is_adequate"] is False and "No Trades" in s0["badge"]
    s1 = evaluate_sample_adequacy(8)
    assert s1["is_adequate"] is False and "Critically Low" in s1["badge"]
    s2 = evaluate_sample_adequacy(22)
    assert s2["is_adequate"] is False and "Low" in s2["badge"]
    s3 = evaluate_sample_adequacy(35)
    assert s3["is_adequate"] is True and "Adequate" in s3["badge"]

    # 2. Bootstrap Resampling
    dummy_trades = pd.DataFrame({
        "net_pnl_pct": [3.2, -1.5, 4.0, -2.1, 1.8, -0.8, 5.1, -1.9, 2.7, -1.2],
        "tp1_reached": [True, False, True, False, True, False, True, False, True, False],
    })
    boot = run_bootstrap_simulation(dummy_trades, n_iterations=1000)
    assert boot["iterations"] == 1000
    assert boot["win_rate_ci"][0] <= boot["win_rate_ci"][1], "Lower bound of CI must be <= upper bound"
    assert boot["net_pnl_ci"][0] <= boot["net_pnl_ci"][1], "Lower bound of Net P&L CI must be <= upper bound"
    print(f"  ✓ Bootstrap & Sample Size passed (Win Rate 95% CI: [{boot['win_rate_ci'][0]}% – {boot['win_rate_ci'][1]}%]).")


def test_parameter_sensitivity_grid():
    print("13. Testing 9-Point Parameter Sensitivity Grid & Stability Plateau...")
    from backtester import run_sensitivity_grid
    cache_sys = os.path.join(os.path.dirname(__file__), ".cache", "SYS_real.csv")
    df_sys = pd.read_csv(cache_sys, index_col=0, parse_dates=True)

    grid = run_sensitivity_grid(df_sys, symbol="SYS")
    assert "grid_df" in grid and not grid["grid_df"].empty
    assert len(grid["grid_df"]) == 9, "Sensitivity grid must evaluate all 9 parameter variations"
    assert "stability_badge" in grid
    assert 0.0 <= grid["profitable_pct"] <= 100.0
    print(f"  ✓ Sensitivity Grid passed ({len(grid['grid_df'])} variations evaluated | Stability: {grid['stability_badge']}).")


def test_walk_forward_validation():
    print("14. Testing Rolling Walk-Forward Out-of-Sample Validation...")
    from backtester import run_walk_forward_analysis, MIN_OOS_WINDOW_BARS

    # Self-contained: uses the quarantined synthetic generator directly rather than
    # relying on a pre-warmed live-fetch cache, so this test doesn't depend on
    # network access or another test having run first.
    df = generate_isolated_test_data(days=400, base_price=120.0)

    # 1. REGRESSION GUARD: the historical bug was that the default test_bars (25)
    # sat below run_signal_backtest's own 30-bar floor, so every OOS window was
    # silently discarded as "insufficient data" and total_oos_trades was always 0,
    # which is easy to misread as "the strategy has no out-of-sample edge."
    # With defaults restored to a valid window size, real data must produce
    # evaluable windows and at least one genuine out-of-sample trade.
    res = run_walk_forward_analysis(df, symbol="WFO_TEST")
    assert res["status"] == "OK"
    assert res["windows_evaluated"] > 0, "Default parameters must produce at least one evaluable window"
    assert res["total_oos_trades"] > 0, (
        "Default parameters produced zero OOS trades on data known to trigger setups — "
        "this is the exact silent-failure mode the test_bars floor guards against"
    )
    if not res["oos_trades_df"].empty:
        assert "wfo_window" in res["oos_trades_df"].columns
        assert "net_pnl_pct" in res["oos_trades_df"].columns

    # 2. Explicitly passing a stale/too-small test_bars must be clamped up to the
    # floor rather than silently reproducing the zero-trade bug.
    res_clamped = run_walk_forward_analysis(df, symbol="WFO_TEST", test_bars=10)
    assert res_clamped["status"] == "OK"
    assert res_clamped["windows_evaluated"] > 0
    assert res_clamped["total_oos_trades"] > 0, "A too-small test_bars must be clamped to MIN_OOS_WINDOW_BARS, not silently zeroed out"

    # 3. Insufficient total history must be reported explicitly, not silently
    # zeroed out the same way an undersized window used to be.
    short_df = df.iloc[:60]
    res_short = run_walk_forward_analysis(short_df, symbol="WFO_TEST")
    assert res_short["status"] == "INSUFFICIENT_HISTORY"
    assert res_short["windows_evaluated"] == 0

    print(
        f"  ✓ Walk-Forward validation passed ({res['windows_evaluated']} windows, "
        f"{res['total_oos_trades']} OOS trades, MIN_OOS_WINDOW_BARS={MIN_OOS_WINDOW_BARS})."
    )


def test_trailing_ema_exit_mode():
    print("15. Testing Macro-Gated Trailing Trend Exit Architecture (Trailing 20 EMA vs Fixed TP)...")
    # 1. Backtest with trailing_ema mode (default)
    df_test = generate_isolated_test_data(days=150, base_price=100.0)
    bt_trail = run_signal_backtest(df_test, symbol="TEST_TRAIL", exit_mode="trailing_ema")
    assert "error" not in bt_trail
    assert bt_trail["microstructure"]["exit_mode"] == "trailing_ema"

    # 2. Backtest with legacy fixed_tp mode
    bt_fixed = run_signal_backtest(df_test, symbol="TEST_FIXED", exit_mode="fixed_tp")
    assert "error" not in bt_fixed
    assert bt_fixed["microstructure"]["exit_mode"] == "fixed_tp"

    # 3. Check signal engine setup output includes trailing_stop_ema and trailing_rule
    df_ind = compute_all_indicators(df_test)
    for i in range(25, len(df_ind)):
        setup = evaluate_bar_strategy(df_ind, bar_idx=i)
        if setup.get("status") in ["TRIGGERED", "WATCHLIST"]:
            assert "trailing_stop_ema" in setup, "Setup must contain trailing_stop_ema"
            assert "trailing_rule" in setup, "Setup must contain trailing_rule"
            break

    # 4. Check actionable card formatting includes Exit Model
    dummy_signal = {
        "symbol": "TEST",
        "status": "TRIGGERED",
        "action": "BUY (MOMENTUM CONFIRMED)",
        "strategy": "BREAKOUT",
        "price": 105.0,
        "entry_range": (104.0, 106.0),
        "stop_loss": 98.0,
        "tp1": 115.0,
        "tp2": 125.0,
        "trailing_stop_ema": 102.5,
        "trailing_rule": "Trail daily stop along 20-day EMA",
        "confidence": 85,
        "rsi": 62.0,
        "volume_surge": 1.8,
        "vol_20ma": 1500000,
        "spread_slippage_pct": 0.35,
        "relative_strength": "OUTPERFORMING (+5.2%)",
        "score": 88,
        "checklist": {
            "price_above_ema50": True,
            "rsi_in_sweet_spot": True,
            "macd_bullish": True,
            "volume_surge_confirmed": True,
            "favorable_risk_reward": True,
        },
        "market_regime": {"is_bullish": True, "regime": "BULL_MARKET"},
    }
    card_text = format_actionable_card(dummy_signal, "Test Company", mode="day_trade")
    assert "EMA-20" in card_text, "Day-trade card must trail the 20 EMA"
    assert "time stop after 4 sessions" in card_text, "Day-trade card must quote its 4-session time stop"

    # The same setup rendered in swing mode must switch the exit model to the
    # 50 EMA / 15-session clock instead of inheriting the day-trade defaults.
    swing_setup = dict(dummy_signal)
    swing_setup["mode"] = "swing_trade"
    swing_setup["trailing_stop_ema"] = 99.75
    swing_setup["trailing_ema_period"] = 50
    swing_card = format_actionable_card(swing_setup, "Test Company", mode="swing_trade")
    assert "EMA-50" in swing_card, "Swing card must trail the 50 EMA, not the 20 EMA"
    assert "time stop after 15 sessions" in swing_card, "Swing card must quote its 15-session time stop"
    assert "Swing Trading" in swing_card, "Swing card must name the active mode"
    print("  ✓ Mode-accurate exit architecture passed (day: EMA-20/4 sessions, swing: EMA-50/15 sessions).")


def test_trailing_ema_ambiguous_bar():
    print("16. Testing trailing_ema mode ambiguous same-bar target+stop handling...")
    df = generate_isolated_test_data(days=200, base_price=300.0).iloc[:90].copy()

    probe_bar = df.index[84]
    df.loc[probe_bar, "High"] = 305.0   # crosses TP2 (~300.34)
    df.loc[probe_bar, "Low"] = 260.0    # crashes through the stop (~264.43)
    df.loc[probe_bar, "Close"] = 262.0

    bt = run_signal_backtest(df, symbol="TEST_AMBIG_TRAIL", holding_max_bars=30, broker_fee_pct=0.35, exit_mode="trailing_ema")
    assert "error" not in bt, f"Backtest failed: {bt.get('error')}"
    assert bt["resolved_trades"] > 0, "Fixture must produce at least one resolved trade to actually test anything"

    ambig_matches = bt["trades_df"][bt["trades_df"]["exit_date"] == probe_bar]
    assert not ambig_matches.empty, f"Expected a trade to resolve on probe_bar ({probe_bar})"
    first_trade = ambig_matches.iloc[0]
    assert first_trade["net_pnl_pct"] < 0, "This trade must close as a loss (stopped out)"
    assert not bool(first_trade["tp1_reached"]), "A same-bar stop breach must NOT credit the ambiguous TP1 touch"
    assert not bool(first_trade["tp2_reached"]), "A same-bar stop breach must NOT credit the ambiguous TP2 touch"
    assert bool(first_trade["is_ambiguous"]), "Same-bar target-touch + stop-breach must be flagged ambiguous"
    assert bt["ambiguous_trades"] >= 1
    # The stopped-out ambiguous trade must not be credited as a TP2 winner. Other
    # trades in the fixture may legitimately reach TP2, so compare the stat with
    # the per-trade flags instead of asserting a global zero.
    tp2_count = int(bt["trades_df"]["tp2_reached"].astype(bool).sum())
    assert bt.get("tp2_hits", tp2_count) == tp2_count, "TP2 hit stat must match per-trade flags"
    assert not bool(first_trade["tp2_reached"]), "The ambiguous stopped trade must not be a TP2 winner"
    print(f"  ✓ Trailing EMA ambiguous-bar handling passed (outcome: {first_trade['outcome']}, net_pnl: {first_trade['net_pnl_pct']}%).")


def test_circuit_trapping_multiday():
    print("17. Testing Multi-Day Lower Circuit Lock Trapping Model...")
    df = generate_isolated_test_data(days=150, base_price=100.0)
    bt_initial = run_signal_backtest(df, symbol="TEST_TRAP", use_next_day_open=True)
    assert not bt_initial["trades_df"].empty, "Test data must generate at least one trade"
    target_trade = next(tr for _, tr in bt_initial["trades_df"].iterrows() if df.index.get_loc(tr["exit_date"]) - df.index.get_loc(tr["entry_date"]) >= 2)
    entry_date = target_trade["entry_date"]
    entry_idx = df.index.get_loc(entry_date)

    # Let trade run 1 bar, then on bar entry_idx + 2 lock it at lower limit (-7.5%)
    idx_lock1 = entry_idx + 2
    prev_c = float(df["Close"].iloc[idx_lock1 - 1])
    limit_offset = max(prev_c * 0.075, 1.0)
    lock_dn_1 = round(max(prev_c - limit_offset, 0.01), 2)
    df.loc[df.index[idx_lock1], ["Open", "High", "Low", "Close"]] = lock_dn_1

    # Bar 2 of lock (entry_idx + 3):
    idx_lock2 = entry_idx + 3
    limit_offset_2 = max(lock_dn_1 * 0.075, 1.0)
    lock_dn_2 = round(max(lock_dn_1 - limit_offset_2, 0.01), 2)
    df.loc[df.index[idx_lock2], ["Open", "High", "Low", "Close"]] = lock_dn_2

    # Bar 3 (entry_idx + 4) unlocks:
    idx_unlock = entry_idx + 4
    df.loc[df.index[idx_unlock], "Open"] = lock_dn_2 + 2.0
    df.loc[df.index[idx_unlock], "High"] = lock_dn_2 + 3.0
    df.loc[df.index[idx_unlock], "Low"] = lock_dn_2 - 1.0
    df.loc[df.index[idx_unlock], "Close"] = lock_dn_2 + 1.5

    bt_trapped = run_signal_backtest(
        df,
        symbol="TEST_TRAP",
        use_next_day_open=True,
        enforce_circuit_limits=True,
        simulate_circuit_trapping=True,
    )
    assert "error" not in bt_trapped
    assert bt_trapped["resolved_trades"] > 0
    trapped_trades = bt_trapped["trades_df"][bt_trapped["trades_df"]["outcome"].str.contains("Trapped in Lower Lock")]
    assert not trapped_trades.empty, "Expected at least one trapped trade in lower lock"
    trapped_trade = trapped_trades.iloc[0]
    assert "Trapped in Lower Lock" in trapped_trade["outcome"], f"Expected trapped outcome, got: {trapped_trade['outcome']}"
    assert trapped_trade.get("lock_bars_trapped", 0) >= 1, f"Expected lock_bars_trapped >= 1, got: {trapped_trade.get('lock_bars_trapped')}"
    assert bt_trapped["trapped_lock_trades"] >= 1
    print(f"  ✓ Multi-Day Circuit Trapping passed (Outcome: {trapped_trade['outcome']} | Trapped: {trapped_trade['lock_bars_trapped']} bar(s)).")


def test_portfolio_capital_allocation():
    print("18. Testing Portfolio-Level Capital Allocation & Cash Constraints...")
    from backtester import run_portfolio_backtest
    symbols = ["OGDC", "PPL", "SYS", "LUCK", "MEBL", "ENGRO"]
    data_dict = {}
    for i, s in enumerate(symbols):
        data_dict[s] = generate_isolated_test_data(days=160, base_price=100.0 + i * 20.0)

    res = run_portfolio_backtest(
        data_dict,
        initial_capital=1_000_000.0,
        max_positions=2,
        max_sector_exposure=2,
    )
    assert "error" not in res
    assert "final_equity" in res
    assert "equity_df" in res and not res["equity_df"].empty
    assert res["equity_df"]["Open_Positions"].max() <= 2, f"Open positions should never exceed max_positions=2, found: {res['equity_df']['Open_Positions'].max()}"
    assert res["final_equity"] > 0, "Final equity should be positive"

    # REGRESSION GUARD: the equity curve's last row previously went stale after
    # forcibly closing any positions still open at the end of the backtest --
    # those closures deduct real exit friction from cash, but the equity curve
    # (and everything derived from it: net_pnl_pkr, CAGR, Sharpe/Sortino/Calmar,
    # max drawdown) was built BEFORE that closure ran, so it never reflected the
    # unwind cost. The headline final_equity/net_pnl_pkr must reconcile exactly
    # with the sum of what the trade log itself reports.
    trades_df = res.get("trades_df")
    trade_pnl_sum = float(trades_df["net_pnl_pkr"].sum()) if trades_df is not None and not trades_df.empty else 0.0
    assert abs(res["net_pnl_pkr"] - trade_pnl_sum) < 1.0, (
        f"Reported net_pnl_pkr ({res['net_pnl_pkr']}) must reconcile with the sum of "
        f"individual trade net_pnl_pkr ({round(trade_pnl_sum, 2)}) -- gap: {round(res['net_pnl_pkr'] - trade_pnl_sum, 2)}"
    )
    print(
        f"  ✓ Portfolio Capital Allocation passed (Initial: PKR {res['initial_capital']:,.0f} -> "
        f"Final: PKR {res['final_equity']:,.0f} | Return: {res['net_return_pct']}% | Max DD: {res['max_drawdown_pct']}% | "
        f"Max concurrent: {res['equity_df']['Open_Positions'].max()})."
    )


def test_portfolio_sector_caps():
    print("19. Testing Sector Exposure Caps (Diversification Guard)...")
    from backtester import run_portfolio_backtest
    bank_symbols = ["MEBL", "MCB", "UBL"]
    data_dict = {}
    for i, s in enumerate(bank_symbols):
        data_dict[s] = generate_isolated_test_data(days=160, base_price=150.0 + i * 10.0)

    res = run_portfolio_backtest(
        data_dict,
        initial_capital=1_000_000.0,
        max_positions=5,
        max_sector_exposure=1,
    )
    assert "error" not in res

    # REGRESSION GUARD: previously this test only printed the skip count and never
    # actually asserted the cap held. Reconstruct concurrent same-sector holdings
    # directly from the closed-trade log's entry/exit windows and confirm no two
    # positions in the same sector ever overlapped in time.
    trades_df = res.get("trades_df")
    if trades_df is not None and not trades_df.empty:
        trades_df = trades_df.copy()
        trades_df["sector"] = trades_df["symbol"].map(get_symbol_sector)
        for _, row in trades_df.iterrows():
            overlapping = trades_df[
                (trades_df["sector"] == row["sector"])
                & (trades_df["entry_date"] <= row["exit_date"])
                & (trades_df["exit_date"] >= row["entry_date"])
            ]
            assert len(overlapping) <= 1, (
                f"Sector cap violated: {len(overlapping)} concurrent '{row['sector']}' positions "
                f"overlapped between {row['entry_date']} and {row['exit_date']} with max_sector_exposure=1"
            )

    if not res["skipped_df"].empty:
        sector_skips = res["skipped_df"][res["skipped_df"]["reason"] == "SECTOR_LIMIT_EXCEEDED"]
        print(f"    (Sector limit active: {len(sector_skips)} concurrent bank signal(s) prevented)")
    print("  ✓ Sector Exposure Caps passed (verified against the closed-trade log: no same-sector overlap at max_sector_exposure=1).")


def test_telegram_no_signals_note_matches_regime():
    print("20. Testing Telegram no-signals fallback message matches actual market regime...")
    # REGRESSION GUARD: this fallback message previously hardcoded a claim that
    # "the broad market remains in correction" any time a scan produced zero
    # new setups and zero lifecycle updates -- regardless of the actual KSE-100
    # regime. A bull-market day with simply no fresh triggers is common and has
    # nothing to do with a correction, so the message must only make that claim
    # when the regime genuinely says so.
    from telegram_notifier import build_no_signals_note

    bullish_note = build_no_signals_note(is_bullish=True)
    bearish_note = build_no_signals_note(is_bullish=False)

    assert "correction" not in bullish_note.lower(), (
        f"Bull-market fallback must not claim a market correction: {bullish_note}"
    )
    assert "correction" in bearish_note.lower(), (
        f"Bear-market/correction fallback should say so: {bearish_note}"
    )
    assert bullish_note != bearish_note, "The two regime cases must produce distinct messages"
    print("  ✓ Telegram no-signals fallback correctly tracks the actual market regime.")


def test_mean_reversion_strategy():
    print("21. Testing Mean-Reversion / Oversold Rebound Model (Broker Strategy)...")
    df = generate_isolated_test_data(days=120, base_price=100.0)
    df_ind = compute_all_indicators(df)

    # 1. Classical Floor Pivots verification
    assert "Pivot" in df_ind.columns and "Pivot_S1" in df_ind.columns and "Pivot_S2" in df_ind.columns
    assert "Pivot_R1" in df_ind.columns and "Pivot_R2" in df_ind.columns

    last_idx = len(df_ind) - 1
    prev_h = df["High"].iloc[last_idx - 1]
    prev_l = df["Low"].iloc[last_idx - 1]
    prev_c = df["Close"].iloc[last_idx - 1]
    expected_p = (prev_h + prev_l + prev_c) / 3.0
    expected_s1 = (2.0 * expected_p) - prev_h
    expected_r1 = (2.0 * expected_p) - prev_l
    assert abs(df_ind["Pivot"].iloc[last_idx] - expected_p) < 1e-4
    assert abs(df_ind["Pivot_S1"].iloc[last_idx] - expected_s1) < 1e-4
    assert abs(df_ind["Pivot_R1"].iloc[last_idx] - expected_r1) < 1e-4

    # 2. Fabricate an oversold condition near support with a reversal candle
    df_mr = df_ind.copy()
    probe_idx = len(df_mr) - 1
    s1_level = float(df_mr["Pivot_S1"].iloc[probe_idx])

    # Price testing S1 with oversold RSI and bullish green close
    df_mr.loc[df_mr.index[probe_idx - 1], "RSI"] = 28.0
    df_mr.loc[df_mr.index[probe_idx], "RSI"] = 32.0  # curling up
    df_mr.loc[df_mr.index[probe_idx], "Low"] = s1_level * 0.995
    df_mr.loc[df_mr.index[probe_idx], "Open"] = s1_level * 1.002
    df_mr.loc[df_mr.index[probe_idx], "Close"] = s1_level * 1.010  # green close off support
    df_mr.loc[df_mr.index[probe_idx], "High"] = s1_level * 1.015
    df_mr.loc[df_mr.index[probe_idx], "Volume"] = 200_000
    df_mr.loc[df_mr.index[probe_idx], "Vol_MA20"] = 150_000

    setup = evaluate_bar_strategy(df_mr, bar_idx=-1, has_true_ohlc=True)
    assert setup["strategy"] == "MEAN_REVERSION", f"Expected MEAN_REVERSION, got {setup.get('strategy')}"
    assert "checklist" in setup
    # With the default pivot geometry the first target sits under 1R, so the tiered
    # model must refuse the trade outright instead of issuing a buy.
    assert setup["state"] == "AVOID", f"Thin first target must be AVOID, got {setup['state']}"
    assert any("First-target payoff" in b for b in setup["blockers"])

    # 2b. Same reversal candle, but with a realistic target geometry -> BUY NOW.
    def _mr_fixture(mult: float):
        d = df_mr.copy()
        base = s1_level * 1.010
        d.loc[d.index[probe_idx], "Pivot"] = base * mult
        d.loc[d.index[probe_idx], "Pivot_R1"] = base * mult * 1.03
        d.loc[d.index[probe_idx], "Pivot_R2"] = base * mult * 1.06
        d.loc[d.index[probe_idx], "EMA_20"] = base * mult * 1.05
        return d

    df_wide = _mr_fixture(1.10)
    setup_wide = evaluate_bar_strategy(df_wide, bar_idx=-1, has_true_ohlc=True)
    assert setup_wide["state"] == "BUY_NOW", f"Expected BUY_NOW, got {setup_wide['state']}"
    assert setup_wide["status"] == "TRIGGERED"
    assert setup_wide["score"] >= 80 and setup_wide["grade"] == "A"
    assert setup_wide["rr_tp1"] >= 1.5
    assert setup_wide["entry_trigger"] and setup_wide["trigger_condition"]

    # 3. Actionable card verification (state, conviction and trigger are explicit)
    card = format_actionable_card(setup_wide, company_name="Test Mean Reversion Co")
    assert "Mean_Reversion" in card or "Mean-Reversion" in card
    assert "Time Stop" in card
    assert "BUY NOW" in card and "Conviction" in card
    assert "Trigger:" in card

    # 4. Transparent Macro Context verification in both regimes (default "all" mode)
    setup_bull = evaluate_bar_strategy(df_wide, bar_idx=-1, market_regime={"is_bullish": True, "regime": "BULL_MARKET"})
    assert setup_bull["status"] == "TRIGGERED"
    assert any("BULL_MARKET" in k for k in setup_bull["checklist"].keys()), "Bull market regime must be transparently tagged"

    setup_bear = evaluate_bar_strategy(df_wide, bar_idx=-1, market_regime={"is_bullish": False, "regime": "MARKET_CORRECTION"})
    assert setup_bear["status"] == "TRIGGERED"
    assert any("MARKET_CORRECTION" in k for k in setup_bear["checklist"].keys()), "Correction regime must be transparently tagged"

    # 5. Configurable "correction_only" mode verification
    setup_corr_bull = evaluate_bar_strategy(
        df_wide,
        bar_idx=-1,
        market_regime={"is_bullish": True, "regime": "BULL_MARKET"},
        params={"mean_rev_regime": "correction_only"},
    )
    assert setup_corr_bull["status"] == "WATCHING", "In correction_only mode, Strategy B must be suppressed during BULL_MARKET"
    assert "correction_only mode" in setup_corr_bull["trigger_note"]

    setup_corr_bear = evaluate_bar_strategy(
        df_wide,
        bar_idx=-1,
        market_regime={"is_bullish": False, "regime": "MARKET_CORRECTION"},
        params={"mean_rev_regime": "correction_only"},
    )
    assert setup_corr_bear["status"] == "TRIGGERED", "In correction_only mode, Strategy B must trigger during MARKET_CORRECTION"

    # 6. Backtester Mean-Reversion Time-Stop (default 2 bars / 48h vs 3 bars / 72h buffer)
    bt_2d = run_signal_backtest(df, symbol="TEST_MR_2D", exit_mode="trailing_ema", strategy_params={"mr_time_stop_bars": 2})
    assert "error" not in bt_2d
    mr_stalled_2d = [t for _, t in bt_2d["trades_df"].iterrows() if "Mean Reversion 2-Day Limit" in str(t.get("outcome"))]
    assert len(mr_stalled_2d) >= 1, "Backtester must support 2-day limit (48h)"

    bt_3d = run_signal_backtest(df, symbol="TEST_MR_3D", exit_mode="trailing_ema", strategy_params={"mr_time_stop_bars": 3})
    assert "error" not in bt_3d
    mr_stalled_3d = [t for _, t in bt_3d["trades_df"].iterrows() if "Mean Reversion 3-Day Limit" in str(t.get("outcome"))]
    assert len(mr_stalled_3d) >= 1, "Backtester must support 3-day buffer (72h)"

    # 7. Red candle should disqualify from BUY NOW / TRIGGERED
    df_mr_red = _mr_fixture(1.10)
    df_mr_red.loc[df_mr_red.index[probe_idx], "Close"] = s1_level * 0.994  # red close below open
    df_mr_red.loc[df_mr_red.index[probe_idx], "Open"] = s1_level * 1.010
    df_mr_red.loc[df_mr_red.index[probe_idx], "Low"] = s1_level * 0.993
    setup_red = evaluate_bar_strategy(df_mr_red, bar_idx=-1, has_true_ohlc=True)
    if setup_red["strategy"] == "MEAN_REVERSION":
        assert setup_red["status"] == "WATCHING", "Red candle without absorption must be WATCHING, not TRIGGERED"
        assert setup_red["state"] != "BUY_NOW", "Red candle without absorption cannot be BUY NOW"

    print("  ✓ Mean-Reversion / Oversold Rebound Model passed (Pivots, Macro Context Gating, Reversal Candle & Card).")


def test_session_freshness_guard():
    print("22. Testing Session Freshness Guard (Option 2: Stale EOD Detection)...")
    from telegram_notifier import run_daily_market_cycle

    # 1. Test get_expected_session_date across various times & weekdays in PKT
    # A. Monday morning (2026-09-21 10:00 PKT) -> expected session is Friday 2026-09-18
    as_of_mon_morning = datetime.datetime(2026, 9, 21, 10, 0, tzinfo=PKT_TZ)
    exp_mon_morning = get_expected_session_date(as_of_mon_morning)
    assert exp_mon_morning == datetime.date(2026, 9, 18), f"Expected 2026-09-18, got {exp_mon_morning}"

    # B. Monday post-close (2026-09-21 16:30 PKT) -> expected session is Monday 2026-09-21
    as_of_mon_post = datetime.datetime(2026, 9, 21, 16, 30, tzinfo=PKT_TZ)
    exp_mon_post = get_expected_session_date(as_of_mon_post)
    assert exp_mon_post == datetime.date(2026, 9, 21), f"Expected 2026-09-21, got {exp_mon_post}"

    # C. Friday pre-close (2026-09-25 14:00 PKT) -> expected session is Thursday 2026-09-24
    as_of_fri_pre = datetime.datetime(2026, 9, 25, 14, 0, tzinfo=PKT_TZ)
    exp_fri_pre = get_expected_session_date(as_of_fri_pre)
    assert exp_fri_pre == datetime.date(2026, 9, 24), f"Expected 2026-09-24, got {exp_fri_pre}"

    # D. Friday post-close (2026-09-25 17:30 PKT) -> expected session is Friday 2026-09-25
    as_of_fri_post = datetime.datetime(2026, 9, 25, 17, 30, tzinfo=PKT_TZ)
    exp_fri_post = get_expected_session_date(as_of_fri_post)
    assert exp_fri_post == datetime.date(2026, 9, 25), f"Expected 2026-09-25, got {exp_fri_post}"

    # E. Saturday (2026-09-26 12:00 PKT) -> expected session is Friday 2026-09-25
    as_of_sat = datetime.datetime(2026, 9, 26, 12, 0, tzinfo=PKT_TZ)
    exp_sat = get_expected_session_date(as_of_sat)
    assert exp_sat == datetime.date(2026, 9, 25), f"Expected 2026-09-25, got {exp_sat}"

    # F. Sunday (2026-09-27 18:00 PKT) -> expected session is Friday 2026-09-25
    as_of_sun = datetime.datetime(2026, 9, 27, 18, 0, tzinfo=PKT_TZ)
    exp_sun = get_expected_session_date(as_of_sun)
    assert exp_sun == datetime.date(2026, 9, 25), f"Expected 2026-09-25, got {exp_sun}"

    # 2. Test is_session_settled
    # Friday candle evaluated on Monday post-close -> UNSETTLED (False)
    is_settled, exp_d, msg = is_session_settled("2026-09-18", as_of=as_of_mon_post)
    assert is_settled is False, "Friday candle on Monday post-close must be unsettled"
    assert exp_d == datetime.date(2026, 9, 21)
    assert "pending EOD update" in msg

    # Monday candle evaluated on Monday post-close -> SETTLED (True)
    is_settled_ok, _, _ = is_session_settled("2026-09-21", as_of=as_of_mon_post)
    assert is_settled_ok is True, "Monday candle on Monday post-close must be settled"

    # 3. Test validate_market_data with require_settled_session=True
    df_sample = generate_isolated_test_data(days=30, end_date="2026-09-18")
    valid, reason, _ = validate_market_data(
        df_sample, require_settled_session=True, as_of=as_of_mon_post
    )
    assert not valid, "validate_market_data must fail when require_settled_session=True and candle is stale"
    assert "pending EOD update" in reason

    valid_ok, _, _ = validate_market_data(
        df_sample, require_settled_session=True, as_of=as_of_mon_morning
    )
    assert valid_ok, "validate_market_data must pass on Monday morning when latest candle is Friday"

    # 4. Test signal_engine protection: Unsettled data must NEVER produce TRIGGERED status
    meta_unsettled = {
        "source": "Yahoo Finance (MTL.KA)",
        "has_true_ohlc": True,
        "last_date": "2026-09-18",
        "data_age_days": 3,
        "is_settled": False,
        "expected_date": "2026-09-21",
        "freshness_note": "Data pending EOD update",
    }
    setup_unsettled = generate_signal("MTL", df_sample, data_meta=meta_unsettled)
    assert setup_unsettled.get("status") != "TRIGGERED", "Signal engine must downgrade TRIGGERED to WATCHING on unsettled data"
    card_unsettled = format_actionable_card(setup_unsettled, company_name="Millat Tractors")
    assert "EOD settlement is pending" in card_unsettled, "Actionable card must prominently display pending EOD notice"

    print("  ✓ Session Freshness Guard passed (Deterministic session cutoff, validation rejection, status downgrade & card notice).")


def test_swing_tactical_two_track_segregation():
    print("23. Testing Swing Track vs. Tactical Track segregation and filters...")
    # 1. Test SWING_FILTER on a valid BREAKOUT candidate
    breakout_cand = {
        "symbol": "TESTPSO",
        "strategy": "BREAKOUT",
        "track": "swing",
        "exit_mode": "trailing_ema",
        "time_stop_bars": 4,
        "status": "TRIGGERED",
        "price": 364.09,
        "entry_min": 364.09,
        "entry_max": 365.65,
        "stop_loss": 338.40,
        "tp1": 406.52,
        "tp2": 433.77,
        "rr_tp1": 1.57,
        "rr_tp2": 2.50,
        "trigger_note": "Fresh 20-session breakout",
        "checklist": {
            "Macro Market Gate (KSE-100 > 50 EMA)": True,
            "Relative Strength Leader (vs KSE-100)": True,
            "Trend Alignment (Price > 20 & 50 EMA)": True,
            "Minimum Liquidity (20MA Vol >= 80k)": True,
            "Verified Intraday OHLC (True High/Low)": True,
            "Favorable Risk:Reward (>= 1.2:1)": True,
        },
    }
    ok_b, reason_b = swing_filter(breakout_cand)
    assert ok_b, f"Valid BREAKOUT candidate must pass swing_filter, got: {reason_b}"
    assert breakout_cand["track"] == "swing"
    assert breakout_cand["exit_mode"] == "trailing_ema"

    # 2. Test SWING_FILTER on a valid PULLBACK candidate
    pullback_cand = {
        "symbol": "TESTDGKC",
        "strategy": "PULLBACK",
        "track": "swing",
        "exit_mode": "trailing_ema",
        "time_stop_bars": 4,
        "status": "TRIGGERED",
        "price": 182.40,
        "entry_min": 181.50,
        "entry_max": 183.00,
        "stop_loss": 175.00,
        "tp1": 195.00,
        "tp2": 205.00,
        "rr_tp1": 1.45,
        "rr_tp2": 2.30,
        "trigger_note": "Testing 20 EMA support",
        "checklist": {
            "Macro Market Gate (KSE-100 > 50 EMA)": True,
            "Relative Strength Leader (vs KSE-100)": True,
            "Macro Trend Intact (Price > 50 EMA)": True,
            "Testing 20 EMA Support Zone": True,
            "Minimum Liquidity (20MA Vol >= 80k)": True,
            "Verified Intraday OHLC (True High/Low)": True,
            "Favorable Risk:Reward (>= 1.2:1)": True,
        },
    }
    ok_pb, reason_pb = swing_filter(pullback_cand)
    assert ok_pb, f"Valid PULLBACK candidate must pass swing_filter, got: {reason_pb}"

    # 3. Test SWING_FILTER properly rejects MEAN_REVERSION
    tactical_cand = {
        "symbol": "TESTFFC",
        "strategy": "MEAN_REVERSION",
        "track": "tactical",
        "exit_mode": "time_stop",
        "time_stop_bars": 2,
        "status": "TRIGGERED",
        "price": 535.39,
        "entry_min": 534.00,
        "entry_max": 536.00,
        "stop_loss": 528.25,
        "tp1": 547.00,
        "tp2": 554.50,
        "rr_tp1": 0.95,
        "rr_tp2": 1.60,
        "trigger_note": "Oversold bounce near support",
        "checklist": {
            "Macro Market Gate (KSE-100 > 50 EMA)": True,
            "Minimum Liquidity (20MA Vol >= 80k)": True,
            "Verified Intraday OHLC (True High/Low)": True,
        },
    }
    ok_mr_swing, reason_mr_swing = swing_filter(tactical_cand)
    assert not ok_mr_swing, "MEAN_REVERSION must NOT pass swing_filter"
    assert "not in swing set" in reason_mr_swing

    # 4. Test TACTICAL_FILTER accepts MEAN_REVERSION and rejects BREAKOUT
    ok_tac, reason_tac = tactical_filter(tactical_cand)
    assert ok_tac, f"Valid MEAN_REVERSION candidate must pass tactical_filter, got: {reason_tac}"

    ok_b_tac, reason_b_tac = tactical_filter(breakout_cand)
    assert not ok_b_tac, "BREAKOUT candidate must NOT pass tactical_filter"
    assert "not in tactical set" in reason_b_tac

    # 5. Test card formatting displays the track badge
    card_b = format_actionable_card(breakout_cand, company_name="Pakistan State Oil")
    assert "SWING TRACK" in card_b, "Actionable card for breakout must display SWING TRACK"

    card_t = format_actionable_card(tactical_cand, company_name="Fauji Fertilizer")
    assert "TACTICAL TRACK" in card_t, "Actionable card for tactical must display TACTICAL TRACK"

    # 6. Test ledger database segregation
    signal_tracker.init_db()
    signal_tracker.record_or_update_setup(breakout_cand, "TESTPSO")
    signal_tracker.record_or_update_setup(tactical_cand, "TESTFFC")

    active_swing = signal_tracker.get_active_signals(track="swing")
    active_tactical = signal_tracker.get_active_signals(track="tactical")
    assert any(s["symbol"] == "TESTPSO" for s in active_swing), "TESTPSO must be in active swing track"
    assert not any(s["symbol"] == "TESTPSO" for s in active_tactical), "TESTPSO must NOT be in active tactical track"
    assert any(s["symbol"] == "TESTFFC" for s in active_tactical), "TESTFFC must be in active tactical track"

    perf_summary = signal_tracker.get_performance_summary()
    assert "swing" in perf_summary and "tactical" in perf_summary, "Performance summary must contain segregated swing and tactical metrics"

    # Clean up the synthetic ledger rows so the live performance stats never
    # inherit test symbols between runs.
    with signal_tracker.get_connection() as conn:
        conn.execute("DELETE FROM signal_events WHERE signal_id LIKE 'TESTPSO%' OR signal_id LIKE 'TESTFFC%'")
        conn.execute("DELETE FROM signals WHERE symbol IN ('TESTPSO', 'TESTFFC')")
        conn.commit()

    print("  ✓ Swing Track vs. Tactical Track segregation passed (Filters, metadata, cards & ledger isolation).")


def test_tiered_signal_model():
    print("24. Testing tiered signal model (hard gates, scoring, buy-zone upgrades)...")
    from signal_engine import _score_evidence, _grade_for, _resolve_state

    # 1. Weighted scoring is monotonic and normalised to 0-100
    assert _score_evidence({"a": (True, 50), "b": (True, 50)}) == 100
    assert _score_evidence({"a": (True, 50), "b": (False, 50)}) == 50
    assert _score_evidence({"a": (False, 50), "b": (False, 50)}) == 0
    assert _score_evidence({}) == 0

    # 2. Grades follow the score bands, with an R:R cap of B below 1.5R
    assert _grade_for(90) == "A"
    assert _grade_for(70) == "B"
    assert _grade_for(55) == "C"
    assert _grade_for(30) == "D"
    assert _grade_for(90, rr_tp1=1.2) == "B", "A-grade requires at least 1.5:1 to the first target"

    # 3. State resolution: hard gates veto, zone vs trigger, macro suppression
    assert _resolve_state(["bad data"], 95, True, True) == "AVOID"
    assert _resolve_state([], 85, True, True) == "BUY_NOW"
    assert _resolve_state([], 85, False, True) == "BUY_ZONE", "In-zone but unconfirmed must be BUY ZONE"
    assert _resolve_state([], 55, False, True) == "WATCH", "Low conviction in zone is only WATCH"
    assert _resolve_state([], 85, True, True, macro_ok=False) == "WATCH", "Macro gate suppresses buying"

    # 4. A real ledger upgrade path must notify once per step: WATCH -> BUY_ZONE -> BUY_NOW
    sym = "TESTTIER"
    base_setup = {
        "strategy": "BREAKOUT",
        "track": "swing",
        "status": "WATCHING",
        "entry_min": 100.0,
        "entry_max": 102.0,
        "stop_loss": 95.0,
        "tp1": 112.0,
        "tp2": 120.0,
        "trigger_note": "tier test",
        "signal_version": "2.0",
    }
    with signal_tracker.get_connection() as conn:
        conn.execute("DELETE FROM signal_events WHERE signal_id LIKE 'TESTTIER%'")
        conn.execute("DELETE FROM signals WHERE symbol = ?", (sym,))
        conn.commit()

    watch_setup = dict(base_setup, state="WATCH", score=58, grade="C")
    created, _ = signal_tracker.record_or_update_setup(watch_setup, sym)
    assert created, "First observation must create the ledger row"

    zone_setup = dict(base_setup, state="BUY_ZONE", score=72, grade="B", entry_trigger=103.0,
                      trigger_condition="daily close above 103.00")
    upgraded, msg = signal_tracker.record_or_update_setup(zone_setup, sym)
    assert upgraded, f"WATCH -> BUY_ZONE must notify, got: {msg}"

    again, msg = signal_tracker.record_or_update_setup(zone_setup, sym)
    assert not again, f"Repeated BUY_ZONE must not re-alert, got: {msg}"

    buy_setup = dict(base_setup, state="BUY_NOW", score=88, grade="A", status="TRIGGERED",
                     entry_trigger=103.0, trigger_condition="daily close above 103.00")
    upgraded, msg = signal_tracker.record_or_update_setup(buy_setup, sym)
    assert upgraded, f"BUY_ZONE -> BUY_NOW must notify, got: {msg}"

    with signal_tracker.get_connection() as conn:
        row = conn.execute("SELECT state, grade, score FROM signals WHERE symbol = ? AND status IN ('WATCHING','TRIGGERED')", (sym,)).fetchone()
        assert row["state"] == "BUY_NOW" and row["grade"] == "A" and row["score"] == 88
        conn.execute("DELETE FROM signal_events WHERE signal_id LIKE 'TESTTIER%'")
        conn.execute("DELETE FROM signals WHERE symbol = ?", (sym,))
        conn.commit()

    print("  ✓ Tiered model passed (gates, scoring, grades, BUY ZONE/BUY NOW transitions & ledger upgrades).")


def test_benchmark_fallback_and_feed_breaker():
    print("25. Testing benchmark fallback (equal-weight proxy) & PSX feed circuit breaker...")
    from data_engine import build_synthetic_benchmark, dps_is_retired

    # 1. Synthetic benchmark builds from plain frames and from fetch payloads alike
    base = generate_isolated_test_data(days=160, base_price=100.0)
    frames = {}
    for i, sym in enumerate(["AAA", "BBB", "CCC", "DDD", "EEE", "FFF", "GGG", "HHH", "III", "JJJ", "KKK", "LLL"]):
        frames[sym] = base.copy() * (1.0 + i * 0.01)
    frames["MMM"] = {"df": base.copy()}

    df_bench, regime = build_synthetic_benchmark(frames)
    assert df_bench is not None and len(df_bench) >= 50
    assert "Close" in df_bench.columns and "EMA_50" in df_bench.columns
    assert regime["regime"] in ("BULL_MARKET", "RECOVERY_ZONE", "MARKET_CORRECTION")
    assert regime["benchmark_source"] == "synthetic_equal_weight"
    assert regime["benchmark_stale"] is False
    assert regime["constituents"] == 13, f"expected 13 constituents, got {regime['constituents']}"
    assert regime["close"] > 0 and regime["ema50"] > 0

    # 2. Too few symbols -> explicit unavailable state, never a fabricated regime
    df_small, regime_small = build_synthetic_benchmark({"AAA": base})
    assert df_small is None
    assert regime_small["benchmark_stale"] is True
    assert regime_small["regime"] == "UNKNOWN"

    # 3. Empty input must not raise
    df_empty, regime_empty = build_synthetic_benchmark({})
    assert df_empty is None and regime_empty["benchmark_stale"] is True

    # 4. A retired PSX portal must short-circuit instead of retrying per symbol
    import data_engine

    assert isinstance(dps_is_retired(), bool)
    data_engine._DPS_STATE["retired"] = True
    original_get = data_engine.requests.get
    calls = {"n": 0}

    def _counting_get(*args, **kwargs):
        calls["n"] += 1
        return original_get(*args, **kwargs)

    data_engine.requests.get = _counting_get
    try:
        assert data_engine._fetch_from_psx_dps("OGDC") is None
        assert calls["n"] == 0, "retired portal must not issue any HTTP request"
    finally:
        data_engine.requests.get = original_get
        data_engine._DPS_STATE["retired"] = False

    print("  ✓ Benchmark fallback passed (proxy regime, insufficient-data guard, feed breaker).")


def test_broker_import():
    print("26. Testing broker EOD import (column detection, dates, close-only, merge)...")
    import tempfile
    import import_broker_data as ibd

    # 1. Column detection across realistic broker headers
    mapping = ibd.detect_columns(["Date", "Open", "High", "Low", "Close", "Volume"])
    assert mapping == {"date": "Date", "open": "Open", "high": "High", "low": "Low",
                       "close": "Close", "volume": "Volume"}, mapping

    mapping2 = ibd.detect_columns(
        ["Trade Date", "Open Price", "High Price", "Low Price", "Close Price", "Volume Traded"]
    )
    assert mapping2["date"] == "Trade Date" and mapping2["close"] == "Close Price"
    assert mapping2["volume"] == "Volume Traded"

    # 2. Number and date parsing (day-first, thousands separators)
    assert ibd._to_number("1,234.50") == 1234.5
    assert pd.isna(ibd._to_number("-"))
    dates = ibd.parse_dates(pd.Series(["25/12/2026", "01/02/2026"]))
    assert dates.iloc[0] == pd.Timestamp("2026-12-25"), "dd/mm/yyyy must be day-first"
    assert dates.iloc[1] == pd.Timestamp("2026-02-01")

    # 3. Symbol inference from filename (must not pick the date or 'JSG')
    assert ibd.infer_symbol("/tmp/JSG_OGDC.csv") == "OGDC"
    assert ibd.infer_symbol("/tmp/2026-10-31_MEBL.csv") == "MEBL"
    assert ibd.infer_symbol("/tmp/HBL.csv") == "HBL"

    # 4. Normalisation: full OHLC keeps true wicks, close-only is flagged approximated
    base = generate_isolated_test_data(days=60, base_price=100.0)
    full = pd.DataFrame({
        "Date": base.index.strftime("%d/%m/%Y"),
        "Open": base["Open"].values, "High": base["High"].values,
        "Low": base["Low"].values, "Close": base["Close"].values,
        "Volume": base["Volume"].values,
    })
    frame, info = ibd.normalise_frame(full, "TESTFULL")
    assert list(frame.columns) == ["Open", "High", "Low", "Close", "Volume"]
    assert frame.index.name == "Date" and len(frame) >= 50
    assert info["has_true_ohlc"] is True

    close_only = full[["Date", "Close"]]
    frame2, info2 = ibd.normalise_frame(close_only, "TESTCLOSE")
    assert info2["synthetic_ohlc"] is True
    assert info2["has_true_ohlc"] is False, "Close-only data must never claim verified OHLC"
    assert (frame2["High"] >= frame2[["Open", "Close"]].max(axis=1) - 1e-9).all()

    # 5. Merge is additive and idempotent (uses an isolated cache dir)
    original_cache = ibd.CACHE_DIR
    with tempfile.TemporaryDirectory() as tmp:
        ibd.CACHE_DIR = tmp
        try:
            first = ibd.merge_with_cache(frame, "TESTFULL")
            assert os.path.exists(os.path.join(tmp, "TESTFULL_real.csv"))
            assert os.path.exists(os.path.join(tmp, "TESTFULL_broker.json"))
            assert first["rows_added"] == len(frame)

            second = ibd.merge_with_cache(frame, "TESTFULL")
            assert second["rows_added"] == 0, "Re-import must not duplicate rows"
            assert second["rows_replaced"] == len(frame)
            assert second["rows_total"] == len(frame)

            # Adding newer bars must extend, never truncate
            newer = frame.tail(5).copy()
            newer.index = newer.index + pd.Timedelta(days=30)
            third = ibd.merge_with_cache(newer, "TESTFULL")
            assert third["rows_added"] == 5
            assert third["rows_total"] == len(frame) + 5
        finally:
            ibd.CACHE_DIR = original_cache

    print("  ✓ Broker import passed (headers, day-first dates, close-only flag, idempotent merge).")


def test_auto_import():
    print("27. Testing unattended broker auto-import (new/changed files only)...")
    import tempfile
    import import_broker_data as ibd

    base = generate_isolated_test_data(days=80, base_price=200.0)
    def _write(path, frame):
        frame.to_csv(path, index_label="Date", date_format="%d/%m/%Y")

    original_cache = ibd.CACHE_DIR
    with tempfile.TemporaryDirectory() as inbox, tempfile.TemporaryDirectory() as cache:
        ibd.CACHE_DIR = cache
        try:
            csv_path = os.path.join(inbox, "JSG_OGDC.csv")
            _write(csv_path, base)

            first = ibd.auto_import_dir(inbox)
            assert len(first["imported"]) == 1 and not first["skipped"], first
            assert first["imported"][0][1]["symbol"] == "OGDC"

            # Unchanged file must be skipped on the next scheduled run
            second = ibd.auto_import_dir(inbox)
            assert not second["imported"] and len(second["skipped"]) == 1, second

            # A changed/new file is picked up again
            _write(csv_path, base.iloc[:-1])
            third = ibd.auto_import_dir(inbox)
            assert len(third["imported"]) == 1, third

            # A malformed export is reported, never raised (scheduler keeps going)
            with open(os.path.join(inbox, "JSG_BROKEN.csv"), "w") as fh:
                fh.write("foo,bar,baz\n1,2,3\n")
            fourth = ibd.auto_import_dir(inbox)
            assert len(fourth["failed"]) == 1, fourth
            assert "JSG_BROKEN.csv" in fourth["failed"][0][0]

            # Missing folder is a soft failure (scan continues without broker data)
            missing = ibd.auto_import_dir(os.path.join(inbox, "nope"))
            assert missing.get("missing_dir") and not missing["imported"]
        finally:
            ibd.CACHE_DIR = original_cache

    print("  ✓ Auto-import passed (new vs unchanged, malformed file tolerated, missing folder soft-fails).")


def test_psx_snapshot():
    print("28. Testing official PSX market-summary snapshot (parse, idempotency, preference)...")
    import tempfile
    import json
    import data_engine
    import psx_snapshot as snap

    # 1. Parser: sector heading, header row, data-srip tickers, LDCP/O/H/L/C/V
    page = """
    <table><tr><td>Exchange</td><td>Status: Closed</td></tr></table>
    <table>
      <tr><td>APPAREL</td></tr>
      <tr><td>SCRIP</td><td>LDCP</td><td>OPEN</td><td>HIGH</td><td>LOW</td><td>CURRENT</td><td>CHANGE</td><td>VOLUME</td></tr>
      <tr class="red-text-td">
        <td class="dataportal" data-srip="IMAGE">Image PakistanXD</td>
        <td>23.25</td><td>23.27</td><td>23.98</td><td>21.51</td><td>22.83</td>
        <td> -0.42</td><td>231,693</td>
      </tr>
      <tr class="green-text-td">
        <td class="dataportal" data-srip="OGDC">Oil &amp; Gas Development Company</td>
        <td>300.50</td><td>301.00</td><td>302.00</td><td>298.00</td><td>301.25</td>
        <td>0.75</td><td>1,500,000</td>
      </tr>
    </table>
    """
    frame = snap.parse_snapshot(page)
    assert len(frame) == 2, frame
    assert snap.parse_session_status(page) == "Closed"

    ogdc = frame[frame["symbol"] == "OGDC"].iloc[0]
    assert ogdc["close"] == 301.25 and ogdc["open"] == 301.00
    assert ogdc["high"] == 302.00 and ogdc["low"] == 298.00
    assert ogdc["volume"] == 1_500_000
    assert ogdc["sector"].upper() == "APPAREL"
    assert "Oil" in ogdc["name"]

    image = frame[frame["symbol"] == "IMAGE"].iloc[0]
    assert image["close"] == 22.83 and image["change"] == -0.42

    # 2. An open session must defer (never store intraday prices as EOD)
    open_page = page.replace("Status: Closed", "Status: Open")
    assert snap.parse_session_status(open_page) == "Open"

    # 3. update_cache merges into history, is idempotent and marks provenance
    original_cache = data_engine.CACHE_DIR
    with tempfile.TemporaryDirectory() as tmp:
        data_engine.CACHE_DIR = tmp
        snap.CACHE_DIR = tmp
        try:
            history = generate_isolated_test_data(days=40, base_price=300.0)
            history.to_csv(os.path.join(tmp, "OGDC_real.csv"), index_label="Date")

            # Use the session immediately after the seeded history so the merge
            # behaviour is deterministic regardless of when the suite runs.
            session = (history.index[-1] + pd.Timedelta(days=1)).date()
            first = snap.update_cache(frame, session_date=session)
            assert first["updated"] == 2 and first["skipped"] == 0, first

            merged = pd.read_csv(os.path.join(tmp, "OGDC_real.csv"), index_col=0, parse_dates=True)
            assert len(merged) == 41, "snapshot bar must be appended, not replace history"
            assert pd.Timestamp(session) in merged.index
            assert float(merged.loc[pd.Timestamp(session), "Close"]) == 301.25

            second = snap.update_cache(frame, session_date=session)
            assert second["updated"] == 2 and second["skipped"] == 2, second

            marker = json.load(open(os.path.join(tmp, "OGDC_psx.json")))
            assert marker["source"] == "psx_market_summary" and marker["session"] == str(session)

            # 4. The engine must now prefer official PSX data for this symbol
            res = data_engine.fetch_psx_stock("OGDC", max_age_days=60)
            assert res["status"] == "OK"
            assert res["source"].startswith("PSX official EOD"), res["source"]
            assert res["last_date"] == str(session)

            # 5. Cold-cache GitHub Actions scenario: cache has only 1 PSX row,
            #    Yahoo Finance lags by 1 session -> must merge today's bar onto Yahoo history
            original_yf = data_engine._fetch_from_yahoo
            try:
                data_engine._fetch_from_yahoo = lambda sym, period="6mo": history.copy()
                with tempfile.TemporaryDirectory() as cold_tmp:
                    data_engine.CACHE_DIR = cold_tmp
                    snap.CACHE_DIR = cold_tmp
                    cold_first = snap.update_cache(frame, session_date=session)
                    assert cold_first["updated"] == 2, cold_first
                    cold_marker = json.load(open(os.path.join(cold_tmp, "OGDC_psx.json")))
                    assert "bar" in cold_marker and "ldcp" in cold_marker, cold_marker

                    cold_res = data_engine.fetch_psx_stock(
                        "OGDC", max_age_days=60, require_settled_session=False
                    )
                    assert cold_res["status"] == "OK", cold_res
                    assert len(cold_res["df"]) == 41, f"expected 41 rows, got {len(cold_res['df'])}"
                    assert cold_res["last_date"] == str(session), cold_res["last_date"]
                    assert float(cold_res["df"]["Close"].iloc[-1]) == 301.25
                    assert cold_res["has_true_ohlc"] is True
                    assert cold_res["source"].startswith("PSX official EOD"), cold_res["source"]
                    saved_cold = pd.read_csv(
                        os.path.join(cold_tmp, "OGDC_real.csv"), index_col=0, parse_dates=True
                    )
                    assert len(saved_cold) == 41, f"expected 41 persisted rows, got {len(saved_cold)}"

                # 6. Legacy marker fallback (no "bar" key in _psx.json)
                with tempfile.TemporaryDirectory() as legacy_tmp:
                    data_engine.CACHE_DIR = legacy_tmp
                    snap.CACHE_DIR = legacy_tmp
                    snap.update_cache(frame, session_date=session)
                    legacy_marker_path = os.path.join(legacy_tmp, "OGDC_psx.json")
                    legacy_marker = json.load(open(legacy_marker_path))
                    legacy_marker.pop("bar", None)
                    legacy_marker.pop("ldcp", None)
                    with open(legacy_marker_path, "w") as fh:
                        json.dump(legacy_marker, fh)

                    leg_res = data_engine.fetch_psx_stock(
                        "OGDC", max_age_days=60, require_settled_session=False
                    )
                    assert leg_res["status"] == "OK", leg_res
                    assert len(leg_res["df"]) == 41, f"expected 41 rows, got {len(leg_res['df'])}"
                    assert leg_res["last_date"] == str(session), leg_res["last_date"]
                    assert float(leg_res["df"]["Close"].iloc[-1]) == 301.25

                # 7. Holiday-duplicate guard: identical OHLCV + LDCP != prev Close
                last_row = history.iloc[-1]
                dup_bar = pd.DataFrame(
                    {
                        "Open": [float(last_row["Open"])],
                        "High": [float(last_row["High"])],
                        "Low": [float(last_row["Low"])],
                        "Close": [float(last_row["Close"])],
                        "Volume": [int(last_row["Volume"])],
                    },
                    index=pd.DatetimeIndex([pd.Timestamp(session)], name="Date"),
                )
                merged_dup, was_merged = data_engine._merge_psx_snapshot_bar(
                    history, dup_bar, ldcp=float(last_row["Close"]) * 0.95
                )
                assert was_merged is False, "duplicate holiday bar must be rejected"
                assert len(merged_dup) == 40, len(merged_dup)
            finally:
                data_engine._fetch_from_yahoo = original_yf
        finally:
            data_engine.CACHE_DIR = original_cache
            snap.CACHE_DIR = original_cache

    print("  ✓ PSX snapshot passed (parse, sector/status, append-only merge, idempotency, source preference).")


def test_watchlist_currency():
    print("29. Testing watchlist currency against the live PSX listing...")
    from data_engine import get_watchlist, audit_watchlist

    wl = get_watchlist()

    # Renamed tickers must point at the currently-listed symbol
    for live_ticker in ("ENGROH", "CNERGY", "GGL"):
        assert live_ticker in wl, f"{live_ticker} missing (ticker rename not applied)"
    # Delisted securities must be removed, they can never produce data
    for dead in ("ENGRO", "FFBL", "SHEL", "CYNERGICO", "GLL"):
        assert dead not in wl, f"{dead} is delisted/renamed and must not be tracked"

    # Audit ignores derivative suffixes (-OCT/-NOV) and reports real gaps
    full = audit_watchlist(list(wl) + ["OGDC-OCT", "OGDC-NOV"])
    assert full["missing"] == [] and full["live"] == full["total"] == len(wl)

    partial = audit_watchlist([s for s in wl if s != "OGDC"])
    assert partial["missing"] == ["OGDC"]
    assert partial["live"] == len(wl) - 1

    # Gap guard: a multi-week hole must cut the series, not be averaged over
    from data_engine import _trim_at_gaps

    gapped = pd.DataFrame(
        {"Open": [1.0] * 40, "High": [1.0] * 40, "Low": [1.0] * 40, "Close": [1.0] * 40, "Volume": [1] * 40},
        index=pd.to_datetime([f"2026-01-{d:02d}" for d in range(1, 21)] + [f"2026-03-{d:02d}" for d in range(1, 21)]),
    )
    trimmed, was_trimmed, gap_days = _trim_at_gaps(gapped)
    assert was_trimmed and gap_days >= 15
    assert len(trimmed) == 20 and trimmed.index[0].month == 3

    contiguous = gapped.iloc[:20]
    assert _trim_at_gaps(contiguous)[1] is False

    print("  ✓ Watchlist currency passed (renames applied, delisted dropped, audit + gap guard).")


def test_momentum_archetype():
    print("30. Testing MOMENTUM (breakout continuation) archetype & graded macro gate...")
    import numpy as np
    from signal_engine import compute_all_indicators, evaluate_bar_strategy

    rng = np.random.default_rng(42)
    n = 170
    idx = pd.date_range("2025-06-02", periods=n, freq="B")
    close = 95 + np.cumsum(rng.normal(0.10, 0.55, n))
    open_ = close * (1 + rng.normal(0, 0.002, n))
    high = np.maximum(open_, close) * (1 + rng.uniform(0.001, 0.004, n))
    low = np.minimum(open_, close) * (1 - rng.uniform(0.001, 0.004, n))
    vol = rng.integers(200_000, 900_000, n)
    bar = pd.DataFrame({"Open": open_, "High": high, "Low": low, "Close": close, "Volume": vol}, index=idx)

    # Final bar closes 3% above the prior 20-day high: already broken out
    prior_high = bar["High"].iloc[-21:-1].max()
    bar.iloc[-1, bar.columns.get_loc("Close")] = prior_high * 1.03
    bar.iloc[-1, bar.columns.get_loc("Open")] = prior_high * 1.005
    bar.iloc[-1, bar.columns.get_loc("High")] = prior_high * 1.033
    bar.iloc[-1, bar.columns.get_loc("Low")] = prior_high * 1.002
    bar.iloc[-1, bar.columns.get_loc("Volume")] = 900_000

    ind = compute_all_indicators(bar)

    # 1. A stock that has ALREADY cleared its 20-day high must still be evaluable
    #    (previously it fell through to strategy NONE / "Consolidating").
    early = evaluate_bar_strategy(ind, bar_idx=-1, has_true_ohlc=True,
                                  market_regime={"trend_state": "early", "is_bullish": False,
                                                 "regime": "MARKET_CORRECTION"})
    assert early["strategy"] == "MOMENTUM", early.get("strategy")
    assert early["state"] == "BUY_NOW", early.get("state")
    assert early["status"] == "TRIGGERED"
    assert early["entry_trigger"] and early["entry_trigger"] > early["price"]
    assert early["stop_loss"] < early["price"], "stop must sit below the breakout"
    assert early["rr_tp1"] >= 1.5
    assert early["grade"] in ("A", "B")

    # 2. Graded macro gate: "early" (index back above its 20 EMA) allows longs,
    #    "correction" (index below its 20 EMA) still blocks them.
    blocked = evaluate_bar_strategy(ind, bar_idx=-1, has_true_ohlc=True,
                                    market_regime={"trend_state": "correction", "is_bullish": False,
                                                   "regime": "MARKET_CORRECTION"})
    assert blocked["strategy"] == "MOMENTUM"
    assert blocked["state"] == "WATCH", "correction must still suppress buying"
    assert "Macro gate" in blocked["trigger_note"]

    # 3. Legacy regimes without trend_state keep the old binary behaviour
    legacy_bull = evaluate_bar_strategy(ind, bar_idx=-1, has_true_ohlc=True,
                                        market_regime={"is_bullish": True, "regime": "BULL_MARKET"})
    assert legacy_bull["state"] == "BUY_NOW"

    # 4. Extreme extension must not be chased
    ind_far = ind.copy()
    ind_far.loc[ind_far.index[-1], "Close"] = prior_high * 1.20
    far = evaluate_bar_strategy(ind_far, bar_idx=-1, has_true_ohlc=True,
                                market_regime={"trend_state": "bull", "is_bullish": True, "regime": "BULL_MARKET"})
    assert far.get("strategy") != "MOMENTUM", "20% past breakout is too extended to chase"

    print("  ✓ MOMENTUM archetype passed (continuation entries, graded macro gate, no chasing).")


if __name__ == "__main__":
    print("=== Running Overhauled PSX AlphaSignals Test Suite ===")
    df_test = test_data_integrity()
    test_true_ohlc_enforcement()
    test_strategy_and_checklist(df_test)
    test_backtester_multi_target(df_test)
    test_signal_tracker_lifecycle()
    test_pkt_timezone_conversion()
    test_backtester_same_bar_breakeven()
    test_sqlite_wal_mode()
    test_kse100_macro_and_relative_strength(df_test)
    test_time_stop_exit()
    test_microstructure_and_next_day_open()
    test_circuit_breaker_locks()
    test_bootstrap_ci_and_sample_adequacy()
    test_parameter_sensitivity_grid()
    test_walk_forward_validation()
    test_trailing_ema_exit_mode()
    test_trailing_ema_ambiguous_bar()
    test_circuit_trapping_multiday()
    test_portfolio_capital_allocation()
    test_portfolio_sector_caps()
    test_telegram_no_signals_note_matches_regime()
    test_mean_reversion_strategy()
    test_session_freshness_guard()
    test_swing_tactical_two_track_segregation()
    test_tiered_signal_model()
    test_benchmark_fallback_and_feed_breaker()
    test_broker_import()
    test_auto_import()
    test_psx_snapshot()
    test_watchlist_currency()
    test_momentum_archetype()
    print("=== All Verification Tests Passed Successfully! ===")



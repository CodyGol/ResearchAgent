-- Paper-trade leaderboard. One row per strategy and entry mode.
-- Unfilled and expired signals count in n_signals and contribute 0 to avg_ev_per_signal_c.

SELECT
    strategy_id,
    entry_mode,
    COUNT(*) AS n_signals,
    COUNT(*) FILTER (WHERE fill_entry_price IS NOT NULL) AS n_filled,
    ROUND(
        100.0 * COUNT(*) FILTER (WHERE fill_entry_price IS NOT NULL) / NULLIF(COUNT(*), 0),
        2
    ) AS fill_pct,
    COUNT(*) FILTER (WHERE status = 'CLOSED_TP') AS tp_hits,
    COUNT(*) FILTER (WHERE outcome = 'WON' OR status = 'CLOSED_TP') AS wins,
    COALESCE(SUM(net_pnl_c), 0) AS total_net_pnl_c,
    ROUND(AVG(net_pnl_c) FILTER (WHERE fill_entry_price IS NOT NULL), 2) AS avg_ev_per_filled_c,
    ROUND(COALESCE(SUM(net_pnl_c), 0) / NULLIF(COUNT(*), 0), 2) AS avg_ev_per_signal_c
FROM paper_trades
GROUP BY strategy_id, entry_mode
ORDER BY strategy_id, entry_mode;

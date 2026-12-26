"""Offline reporting: missing costs, failures and matched cluster handling."""

import pytest

from report_neon_campaign import ARMS, clustered_deltas, summarize


def row(task, arm, passed, usd, *, timeout=False):
    return dict(
        task_id=task,
        arm=arm,
        cost_usd=usd,
        verification_status="passed" if passed else "failed",
        execution_status="timed_out" if timeout else "completed",
    )


def test_missing_cost_is_neither_zero_spend_nor_a_dropped_attempt():
    one = row("T", "baseline", True, 2.0)
    failed = row("T", "baseline", False, 1.0)
    unknown = row("T", "baseline", False, None, timeout=True)
    assert summarize([one, failed, unknown]) == dict(
        attempts=3,
        passes=1,
        pass_pct=33.33,
        timeouts=1,
        unpriced=1,
        recorded_usd=3.0,
        recorded_usd_per_pass=3.0,
    )
    assert summarize([unknown])["recorded_usd"] is None
    assert summarize([])["recorded_usd_per_pass"] is None


def test_cluster_bootstrap_reuses_draws_across_arms():
    rows = [
        row(task, arm, True, cost if arm == "baseline" else cost - 1)
        for task, cost in (("A", 2.0), ("B", 20.0))
        for arm in ARMS
    ]
    stats = clustered_deltas(rows, seed=4, draws=100)
    for v in stats.values():
        assert v["pass_delta_pp_95"] == [0.0, 0.0]
        assert v["recorded_usd_per_pass_delta_95"] == pytest.approx([-1.0, -1.0])

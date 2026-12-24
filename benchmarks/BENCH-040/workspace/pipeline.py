from aggregator import group_sum
from joiner import inner_join
from planner import optimize_steps
from serializer import serialize_rows
from window import sliding_mean


def run_summary(left, right, key, value_col, win_size):
    joined = inner_join(left, right, key)
    totals = group_sum(joined, key, value_col)
    vals = [totals[k] for k in sorted(totals)]
    return serialize_rows({"totals": totals, "window": sliding_mean(vals, win_size)})

def group_sum(rows, key_col, val_col):
    out = {}
    for r in rows:
        k = r[key_col]
        v = r.get(val_col)
        if v is None:
            continue
        out[k] = out.get(k, 0) + v
    return out

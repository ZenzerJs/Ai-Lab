def group_sum(rows, key_col, val_col):
    # Bug: treats None as crash instead of skipping missing values
    out = {}
    for r in rows:
        k = r[key_col]
        out[k] = out.get(k, 0) + r[val_col]
    return out

def inner_join(left, right, key_col):
    # Bug: overwrites duplicate right keys instead of producing all matches
    idx = {r[key_col]: r for r in right}
    out = []
    for l in left:
        if l[key_col] in idx:
            merged = dict(l)
            merged.update(idx[l[key_col]])
            out.append(merged)
    return out

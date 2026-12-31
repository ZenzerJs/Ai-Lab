def inner_join(left, right, key_col):
    idx = {}
    for r in right:
        idx.setdefault(r[key_col], []).append(r)
    out = []
    for l in left:
        for r in idx.get(l[key_col], ()):
            merged = dict(l)
            merged.update(r)
            out.append(merged)
    return out

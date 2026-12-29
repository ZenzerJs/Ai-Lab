def sliding_mean(values, size):
    # Bug: divides by size even for partial windows, and includes bad indexing
    out = []
    for i in range(len(values)):
        chunk = values[max(0, i - size + 1): i + 1]
        out.append(sum(chunk) / size)
    return out

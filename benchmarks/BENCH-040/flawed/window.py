def sliding_mean(values, size):
    if size <= 0:
        raise ValueError("window size must be positive")
    out = []
    for i in range(len(values)):
        chunk = values[max(0, i - size + 1): i + 1]
        out.append(sum(chunk) / len(chunk))
    return out

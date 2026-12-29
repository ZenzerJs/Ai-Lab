def optimize_steps(steps):
    filters = [s for s in steps if s.get("op") == "filter"]
    others = [s for s in steps if s.get("op") != "filter"]
    return filters + others

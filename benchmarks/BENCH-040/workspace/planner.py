def optimize_steps(steps):
    # Bug: reverses execution order when pushing filters forward
    filters = [s for s in steps if s.get("op") == "filter"]
    others = [s for s in steps if s.get("op") != "filter"]
    return others + filters

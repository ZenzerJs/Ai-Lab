# BENCH-040: Large 52-File Modular Analytics & Query Pipeline

Locate and repair the 5 core query-engine defects inside this 52-file repository:
1. `planner.py`: Push `filter` ops before non-filter ops while preserving relative order.
2. `aggregator.py`: Skip rows where `val_col` is `None`.
3. `window.py`: Divide by actual window length (`len(chunk)`), raising `ValueError` for `size <= 0`.
4. `joiner.py`: Produce all matching pairs when `right` contains duplicate keys.
5. `serializer.py`: Emit canonical compact JSON (`sort_keys=True, separators=(",", ":")`).

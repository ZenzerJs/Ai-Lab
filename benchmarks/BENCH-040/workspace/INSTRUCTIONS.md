# BENCH-040: Large 52-File Modular Analytics & Query Pipeline

Locate and repair the 5 core query-engine defects inside this 52-file repository:
1. `planner.py`: Push `filter` ops before non-filter ops while preserving relative order.
2. `aggregator.py`: Skip rows where `val_col` is `None`.
3. `window.py`: Divide by actual window length (`len(chunk)`), raising `ValueError` for `size <= 0`.
4. `joiner.py`: `inner_join(left, right, key_col)` returns a list of merged
   rows for every matching pair. Visit left rows in input order. For each
   left row, emit all matching right rows in their input order. Keep duplicates
   on both sides and skip unmatched rows. Right values win for shared fields.
5. `serializer.py`: Emit canonical compact JSON (`sort_keys=True, separators=(",", ":")`).

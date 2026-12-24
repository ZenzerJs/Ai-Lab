# BENCH-037: Config Cascade & Feature-Flag Rollout Engine

Fix 5 configuration propagation defects across this 15-file package:
1. `merge.py`: `deep_merge` must never mutate `base` or `override`.
2. `list_policy.py`: Honor `mode="replace"` vs `mode="append"`.
3. `bucketing.py`: Use deterministic `sha256(f"{flag_name}:{user_id}")` first 8 bytes big-endian mod 100.
4. `prereqs.py`: Detect cyclic prerequisites and raise `FlagCycleError`.
5. `diff.py`: Include `removed` keys in `diff_configs`.

# BENCH-036: Multi-Layer L1/L2 Cache & Tag Invalidator

Fix 5 cache consistency defects across this 15-file caching package:
1. `lru.py`: Move accessed keys to MRU position on `get`.
2. `ttl.py`: Treat `now >= expires_at` as expired.
3. `invalidator.py`: Delete invalidated keys from both L1 and L2 and drop tag metadata.
4. `singleflight.py`: Always release in-flight lock in `finally`.
5. `namespace.py`: Remove cleared keys from the tag index.

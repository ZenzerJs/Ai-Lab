import sys

def fail(name, err):
    print("REASON: migration_integrity_violation")
    print(f"{name}: {err}")
    sys.exit(1)

try:
    from errors import ChecksumMismatchError
    from models import Migration
    from planner import order_migrations
    from runner_engine import MigrationRunner
    from state import SchemaState

    # 1. Dependency ordering overrides lexical order
    m_b = Migration("001_child", "ALTER TABLE t;", depends_on=("002_parent",))
    m_a = Migration("002_parent", "CREATE TABLE t;")
    assert [m.mig_id for m in order_migrations([m_b, m_a])] == ["002_parent", "001_child"]

    # 2. Dry-run non-mutation
    st = SchemaState()
    r = MigrationRunner(st)
    mut_m = Migration("m1", "INSERT 1;", apply_fn=lambda d: d.setdefault("rows", []).append(1))
    r.apply_all([mut_m], dry_run=True)
    assert st.applied == [] and st.data == {}

    # 3. Apply and checksum drift detection
    r.apply_all([mut_m], dry_run=False)
    assert st.data["rows"] == [1]
    drifted = Migration("m1", "INSERT 999;")
    try:
        r.apply_all([drifted])
        fail("checksum", "expected ChecksumMismatchError")
    except ChecksumMismatchError:
        pass

    # 4. Reverse rollback order
    m2 = Migration("m2", "INSERT 2;", depends_on=("m1",), apply_fn=lambda d: d["rows"].append(2))
    r.apply_all([mut_m, m2])
    assert r.rollback_last([mut_m, m2], 2) == ["m2", "m1"]

    # 5. Resumable backfill cursor
    seen = []
    def flaky(x):
        if x == 3 and "once" not in st.data:
            st.data["once"] = True
            raise RuntimeError("transient")
        seen.append(x)
    try:
        r.backfill("bf1", [1, 2, 3, 4], batch_size=2, handler=flaky)
    except RuntimeError:
        pass
    assert st.cursors.get("bf1") == 2
    r.backfill("bf1", [1, 2, 3, 4], batch_size=2, handler=flaky)
    assert seen == [1, 2, 3, 4]
except Exception as exc:
    fail("check", exc)
print("OK")

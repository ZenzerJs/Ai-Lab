from models import Migration
from runner_engine import MigrationRunner
from state import SchemaState


def test_single_migration():
    st = SchemaState()
    r = MigrationRunner(st)
    out = r.apply_all([Migration("001", "CREATE TABLE t(id INT);")])
    assert out == ["001"]

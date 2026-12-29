def execute_apply(migration, state, dry_run: bool = False) -> None:
    # Bug: invokes apply_fn even when dry_run=True
    migration.apply_fn(state.data)

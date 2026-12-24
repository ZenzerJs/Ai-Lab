def execute_apply(migration, state, dry_run: bool = False) -> None:
    if dry_run:
        return
    migration.apply_fn(state.data)

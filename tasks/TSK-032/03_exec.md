# TSK-032 — Execution

Apply surgical range edits to the four test cases, sidebar structure and styles, README data, and knowledge log. Replace the generated screenshot with a fresh capture of the same dashboard. All production runner code stays untouched.

- test_tree_files_keeps_internal_symlinks_rejects_escapes handles only WinError 1314 with controlled Path metadata. All other failures propagate. Check the walk and its filtered file map.
- Workspace ownership uses a supplied UID, permission preservation guards chmod and the actual initial mode, and writable-root refusal tests separate group and other modes.
- Shell and the sidebar styles group related routes, replace duplicate links and the promotional box with a compact resource section, and adapt gaps by viewport height.
- README and docs describe the test behavior, the six pages and the snapshot. The new JPEG captures the local production build.

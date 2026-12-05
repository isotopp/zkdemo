# T-04 · Browse the complete tree

- The behavior tests first found that `lslr` emitted only `/`, then that entries lacked Stat data and the default output was JSON. Each passed after its corresponding change.
- Against a real ZooKeeper 3.10.0 fixture on a free loopback port, two CLI runs produced the same complete depth-first listing. The tests compared every Stat field with ZooKeeper's own metadata, including a nonzero ephemeral owner and a changed version. The tree contained binary data to exercise metadata retrieval independently of payload encoding.
- The default Rich table showed all headers, a wide Unicode path, and complete field values when captured through a pipe. A CLI run against an unavailable port exited non-zero with a connection diagnostic and empty stdout.
- The host's port 2181 was already occupied. The exact default-port case is isolated locally and skips when another service owns that port. It is checked separately in a disposable Linux container before integration.
- Host verification passed with 4 focused tests and 17 tests in the full suite. Each run skipped the occupied default-port case. Ruff lint and format checks and `uv run ty check` passed.

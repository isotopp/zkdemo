# T-13 · Follow ensemble changes

- The CLI test initially reached the original advertised alternate, then failed
  to apply a real port reconfiguration. Both foreground commands now pass two
  successive reconfigurations of an isolated ZooKeeper 3.10 participant and
  observer. Each starts with one dotenv hint and uses addresses that were only
  in the advertised configuration. The dotenv bytes remain identical.
- The client continued publishing data changes. The server restored its
  registration under a new owner after confirmed expiry during the second
  migration. The tests observe Kazoo's complete reconnect pool and successful
  real traffic through the new listener.
- Refresh uses a synchronized read with a one-shot watch on that read. It
  validates the entire result before calling Kazoo's host update and retains
  the previous set on an invalid reply. A reconnect also schedules a refresh.
- The focused cases passed. The full host gate passed with 147 tests and two
  isolation skips previously verified in Linux. Ruff lint, Ruff formatting,
  and ty passed.

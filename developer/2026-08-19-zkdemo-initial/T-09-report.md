# T-09 · Recover the endpoint client

- The CLI originally exited when a loopback relay cut the real ZooKeeper connection with a watched read outstanding. The same process now survives, publishes membership changes made during the outage, re-arms data and child watches, and publishes a later item update and removal. The fixture briefly pauses its own JVM to hold the outstanding read, then resumes the JVM before making changes while the CLI relay remains disconnected.
- A ZooKeeper transaction deletes the last member and its cluster together. The client reports the missing cluster, exits non-zero, and leaves the previous complete file available. Separate live LF and NUL update cases identify the affected member and preserve the same bytes.
- The focused suite passed (15) against real ZooKeeper 3.10.0. The full suite, Ruff lint, Ruff format check, and ty passed. The full suite skipped the existing default-port case because an independent process owns port 2181 on this host.

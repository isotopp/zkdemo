# T-05 · Register an ephemeral member

- The CLI tests first reproduced the missing command, empty conflict and ephemeral-parent diagnostics, and acceptance of invalid path components and LF payloads. Each failed case passed after the corresponding behavior was added.
- Against ZooKeeper 3.10.0, two foreground processes registered under the same new persistent parent with distinct nonzero ephemeral owners. Stored bytes matched the argument data, including spaces, non-ASCII text, CR and invalid UTF-8. A duplicate preserved the original registration. SIGTERM removed only the exiting process's member.
- Cluster creation uses an atomic create. When it reports an existing znode, the command checks that znode's ephemeral owner before proceeding. ZooKeeper rejects child creation under an ephemeral parent.
- CLI tests also verified rejection of invalid cluster and member components and a connection diagnostic for an unavailable endpoint. The focused suite passed 18 cases. The full suite, Ruff lint and format checks, and ty passed.

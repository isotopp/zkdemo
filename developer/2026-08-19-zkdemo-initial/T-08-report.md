# T-08 · Converge after membership changes

- Ran the installed CLI against real isolated ZooKeeper 3.10.0. The zero-delay case first failed because the option was unavailable. It now publishes each successive addition, two updates to the same member, and final removal, with an empty file at the end.
- Held the first jitter sample at the random boundary while changing a member twice. The member watch fired before the hold was lifted, and the filesystem trace showed one replacement after the burst in addition to the initial render. Both the explicit 0.5-second limit and the default 3.0-second limit supplied a lower bound of zero.
- Paused after a real watched child-list reply and changed the cluster during startup. The addition converged, and the disappearance case failed until the client retried a stale child list. Repeated reader observations of six replacements all returned complete snapshots.
- The replacement trace confirmed a same-directory `<outfile>.<pid>` source. The client attaches child and member data watches while collecting the next snapshot, before waiting for jitter.
- The focused suite passed (11) and the full suite passed (28, no skips). Ruff lint, Ruff format check, and ty passed.

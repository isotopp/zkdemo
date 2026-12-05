# T-06 · Recover server registration

- Both tests exercised the foreground CLI against an isolated real ZooKeeper 3.10.0 server. A controllable TCP relay interrupted the CLI while a separate Kazoo session queried the real server.
- After a brief interruption, ZooKeeper traffic resumed and the same process retained its member data and ephemeral owner. The original implementation passed this case.
- With the relay blocked, the observer confirmed the original member disappeared as its session expired. The original implementation then failed to restore it. With session-aware registration, the same process restored the same bytes under a new nonzero owner. The cluster znode and unrelated ephemeral member survived.
- The CLI listens for reconnection and registers against a new session ID. An ambiguous create can be retried if the existing member belongs to the current session. A conflicting member owned by another session remains protected.
- The focused suite passed both cases on repeated runs. The full suite passed 42 tests without skips. Ruff lint and format checks, ty and Git whitespace checks passed.

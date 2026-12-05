# T-07 · Render the initial endpoint file

- Exercised the installed `zktest client` through subprocesses against isolated ZooKeeper 3.10.0. The first snapshot test originally failed on the missing CLI command and passed after registration and publication. Empty membership replaced existing content with zero bytes and the output survived process termination.
- Compared sorted endpoint lines byte for byte, including an IP address and port, UTF-8 text, invalid UTF-8, and a carriage return. The initial render created missing parent directories and used a same-directory PID-suffixed file with atomic replacement.
- Verified red and green behavior for the missing-cluster diagnostic and separate LF and NUL member payloads. Invalid payloads identified the member and preserved the last published bytes.
- Focused tests passed (5) and the full suite passed (18, no skips). Ruff lint, Ruff format check, and ty passed.

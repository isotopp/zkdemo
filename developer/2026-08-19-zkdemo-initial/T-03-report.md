# T-03 · Read raw znode data

- The CLI byte tests first failed on the missing command. Once the command
  returned data, the missing-znode case exposed the absent diagnostic.
- Five focused tests passed. Real ZooKeeper supplied the payload containing a
  NUL, invalid UTF-8, and a trailing LF, plus an empty payload. Relative and
  missing paths and an unavailable endpoint all failed with empty stdout and
  the corresponding stderr diagnostic.
- The full gate passed with 22 tests and no skips. Ruff lint, Ruff formatting,
  and ty also passed.

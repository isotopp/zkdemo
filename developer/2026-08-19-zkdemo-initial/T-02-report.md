# T-02 · List immediate children

- The CLI tests first failed on the missing command, then on missing default
  table output, then on absent path diagnostics. The final implementation passed
  all four focused cases against real ZooKeeper.
- JSON identifies the requested parent and contains only sorted immediate
  children. Text renders a color-free table and identifies an empty parent.
  Relative and missing paths each exit with distinct stderr diagnostics.
- The full gate passed with 17 tests and no skips. Ruff lint, Ruff formatting,
  and ty also passed.

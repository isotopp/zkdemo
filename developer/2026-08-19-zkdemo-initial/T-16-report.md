# T-16 · Establish the new CLI and test foundation

- Recovered the package metadata, Python pin, and lockfile from `0101505`. The CLI and tests start from fresh source.
- `uv sync --locked --offline` installed the project into a fresh environment. The help smoke test first failed because the entry point could not import `zkdemo.cli`. After adding the CLI, `uv run zktest --help` exited successfully and displayed usage.
- The fixture test first failed because there was no fixture. It now opens a real client session against an isolated ZooKeeper 3.10.0 single participant on an available loopback port, reads the advertised endpoint from `/zookeeper/config`, and confirms the fixture stops and reaps its process and removes the runtime directory.
- The focused checks and `uv run pytest` passed with two tests and no skips. `uv run ruff check`, `uv run ruff format --check`, `uv run ty check`, and `uv lock --check` all passed.

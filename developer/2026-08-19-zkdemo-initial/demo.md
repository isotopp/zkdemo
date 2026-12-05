# ZooKeeper CLI operator demo

Start in the repository at integration revision `aecbcd0`. Install Java,
ZooKeeper 3.5 or later, and `uv`. Make `zkServer` or `zkServer.sh` available
on `PATH`, or set `ZOOKEEPER_HOME` to an installation with
`bin/zkServer.sh`. The scenario creates its own znodes and needs a free
loopback port. It uses port 2181 by default. From a terminal where another
service owns 2181, set `ZKDEMO_DEMO_PORT` to a free port before pasting the
block.

## Run a local registry and publish endpoints

Paste the whole block into a terminal from the repository root. It uses a
temporary working directory, dotenv file, and ZooKeeper data directory. Its
exit handler stops the demo processes and removes those files.

```bash
bash <<'ZKDEMO'
set -euo pipefail
repo=$(pwd)
uv sync --locked
cli=$(uv run python -c 'import sys; from pathlib import Path; print(Path(sys.executable).with_name("zktest"))')
work=$(mktemp -d)
hosts="127.0.0.1:${ZKDEMO_DEMO_PORT:-2181}"
output="$work/out/endpoints"
export ZKDEMO_RUNTIME_DIR="$work/runtime"
unset ZKTEST_HOSTS ZKTEST_TIMEOUT ZKTEST_CLUSTER ZKTEST_NODE_NAME ZKTEST_DELAY ZKTEST_FILE
server_pid=
client_pid=

cleanup() {
  for pid in "$client_pid" "$server_pid"; do
    if [[ -n "$pid" ]]; then
      kill "$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true
    fi
  done
  "$repo/scripts/stop-zookeeper" >/dev/null 2>&1 || true
  cd "$repo"
  rm -rf "$work"
}
trap cleanup EXIT

cd "$work"
cat > .env <<DOTENV
ZKTEST_HOSTS='$hosts'
ZKTEST_TIMEOUT=2
ZKTEST_CLUSTER=demo
ZKTEST_NODE_NAME=west
ZKTEST_DELAY=0
ZKTEST_FILE='$output'
DOTENV

wait_snapshot() {
  local expected=$1
  for ((attempt = 0; attempt < 120; attempt++)); do
    if [[ -f "$output" ]] && cmp -s <(printf '%s' "$expected") "$output"; then
      return 0
    fi
    sleep 0.05
  done
  cat "$output" >&2 || true
  return 1
}

put_member() {
  uv run --project "$repo" python - "$hosts" "$1" <<'PY'
import sys
from kazoo.client import KazooClient

zk = KazooClient(hosts=sys.argv[1])
zk.start(timeout=5)
try:
    if sys.argv[2] == "delete":
        zk.delete("/demo")
    else:
        zk.set("/demo/west", bytes.fromhex(sys.argv[2]))
finally:
    zk.stop()
    zk.close()
PY
}

"$repo/scripts/start-zookeeper"
uv run --project "$repo" zktest lslr
ZKTEST_HOSTS=127.0.0.1:1 "$cli" --hosts "$hosts" --timeout 2 lslr --format json > tree.json

uv run --project "$repo" python - "$hosts" <<'PY'
import sys
from kazoo.client import KazooClient

zk = KazooClient(hosts=sys.argv[1])
zk.start(timeout=5)
try:
    zk.create("/payload", b"A\x00B\n")
    zk.ensure_path("/parent/z")
    zk.ensure_path("/parent/a/nested")
finally:
    zk.stop()
    zk.close()
PY
"$cli" lr /parent
"$cli" lr /parent --format json
"$cli" lr /parent/z
"$cli" cat /payload | od -An -tx1
if "$cli" lr parent; then exit 1; fi
if "$cli" cat /missing; then exit 1; fi

"$cli" server --endpoint 127.0.0.1:3306 > server.log 2>&1 &
server_pid=$!
for ((attempt = 0; attempt < 100; attempt++)); do
  if "$cli" cat /demo/west > registered 2>/dev/null; then break; fi
  sleep 0.05
done
cmp registered <(printf %s '127.0.0.1:3306')
if "$cli" server --endpoint duplicate; then exit 1; fi
"$cli" client > client.log 2>&1 &
client_pid=$!
wait_snapshot $'127.0.0.1:3306 # west\n'

put_member 726177ff0d
wait_snapshot $'raw\xff\r # west\n'
put_member 6261640a
if wait "$client_pid"; then exit 1; fi
client_pid=
grep 'contains LF or NUL' client.log
cmp "$output" <(printf %s $'raw\xff\r # west\n')

put_member 3132372e302e302e313a33333036
"$cli" client > client.log 2>&1 &
client_pid=$!
wait_snapshot $'127.0.0.1:3306 # west\n'
kill "$server_pid"
wait "$server_pid"
server_pid=
wait_snapshot ''
put_member delete
if wait "$client_pid"; then exit 1; fi
client_pid=
grep 'does not exist' client.log
test -f "$output" && test ! -s "$output"

"$repo/scripts/stop-zookeeper"
if "$cli" --timeout 0.3 cat /payload; then exit 1; fi
"$repo/scripts/start-zookeeper"
"$cli" cat /payload | cmp - <(printf 'A\000B\n')
"$repo/scripts/stop-zookeeper"
echo 'Verified readiness, listing, exact bytes, file updates, diagnostics, and restart persistence.'
ZKDEMO
```

- The first `lslr` prints a table rooted at `/` with all ZooKeeper Stat
  fields. The JSON call succeeds even with a conflicting `ZKTEST_HOSTS`
  environment value because the global `--hosts` option wins.
- `lr /parent` lists `a` and `z` in order. `lr /parent/z` identifies the
  childless parent, and `cat /payload` prints bytes `41 00 42 0a` through
  `od`. Relative and missing znodes produce distinct errors.
- The server stays in the foreground and registers `/demo/west`. A duplicate
  is rejected. The client writes `127.0.0.1:3306 # west` and then publishes
  the changed endpoint with the original invalid UTF-8 and CR bytes intact.
  An LF update identifies the invalid member and leaves the previous file
  available.
- Stopping the registration removes its ephemeral member. The client
  publishes an empty file, then exits when the cluster itself is deleted.
  After stopping and restarting ZooKeeper, the persistent payload contains
  the same four bytes.

## Exercise recovery and default lookup

From the same revision, run the focused integration scenarios. These tests
start and clean up their own real ZooKeeper processes.

```bash
uv run --locked pytest -q \
  tests/test_discovery.py tests/test_ensemble_recovery.py \
  tests/test_server_recovery.py tests/test_client.py tests/test_configuration.py
```

The checks cover the advertised alternate endpoint, two real ensemble port
changes, temporary disconnection, confirmed session expiry, watch recovery,
debounce, atomic file replacement, and dotenv precedence. Unreadable or
malformed initial configuration fails before a command runs.

To exercise the built-in port and real system file, run the following in a
disposable Docker or Podman container with a free port 2181 and a writable
temporary `/etc`. The tests verify that the system file is absent before
creating it and remove it when finished.

```bash
ZKDEMO_TEST_SYSTEM_CONFIG=1 uv run --locked pytest -q \
  'tests/test_lslr.py::test_lslr_lists_every_node_in_stable_depth_first_order[default-port]' \
  tests/test_configuration.py::test_config_falls_through_to_real_system_path \
  tests/test_standalone.py::test_default_port_starts_ready \
  tests/test_standalone.py::test_system_file_fallback_starts_and_stops
```

The default commands connect to the isolated service at `127.0.0.1:2181`.
Removing the working-directory and home files exposes the real system file
as the remaining source for defaults.

## Verification

Verified at `aecbcd0` with ZooKeeper 3.10.0 in a disposable Linux container.
The full suite passed all 166 tests, including the default-port and system-file
cases. The registry walkthrough completed and verified that the persistent
payload survived restart. Ruff lint and formatting, ty, and the lockfile check
also passed.

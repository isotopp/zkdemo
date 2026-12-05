# ZooKeeper inspection CLI user stories

Each story is done when its tests pass through the public CLI or scripts.
Build one behavior at a time. First show that a test fails for the expected
reason, then make it pass and refactor with the tests green. Run the full
suite before closing the story. Use real standalone ZooKeeper for integration
tests. Use a real ensemble for cases that require ensemble reconfiguration.

## Load command defaults from a dotenv file

As a developer, I want `uv run zktest` to load shared connection and command
defaults from a dotenv file, so that I do not have to repeat the same
ZooKeeper and cluster options on every invocation.

Acceptance criteria:

- Before parsing command defaults, `zktest` looks for configuration files in
  this exact order and loads only the first one that exists:
  1. `.env` in the current working directory
  2. `$HOME/.zktest.ini`
  3. `/etc/zktest.ini`
- All three files use dotenv syntax (`NAME=VALUE`, optional quoting, blank
  lines, and lines beginning with `#` as comments); the `.ini` suffix does not
  imply INI sections.
- The supported settings are `ZKTEST_HOSTS`, `ZKTEST_CLUSTER`, `ZKTEST_DELAY`,
  `ZKTEST_NODE_NAME`, and `ZKTEST_FILE`. `ZKTEST_TIMEOUT`, which controls the
  ZooKeeper connection timeout, may also be supplied by the file.
- Values already present in the process environment are not overwritten by
  values from a file. An explicit command-line option takes precedence over
  the process environment or loaded file, which in turn takes precedence over
  a built-in default. `--hosts` and `--timeout` are global options supplied
  before the subcommand.
- `ZKTEST_HOSTS` is a comma-separated list of ZooKeeper client endpoints,
  such as `zk1.example:2181,zk2.example:2181,zk3.example:2181`. These endpoints
  are bootstrap hints: the client tries them until it establishes a session,
  then replaces them with the ensemble's current advertised client endpoint
  set from `/zookeeper/config`.
- After the initial discovery, `zktest` watches `/zookeeper/config`. When the
  ensemble configuration changes, it synchronizes and reads the configuration
  again, validates a non-empty client endpoint set, and updates the addresses
  Kazoo will use for subsequent reconnects. A discovered set is scoped to the
  running process and is not written back to a dotenv file.
- Ensemble discovery requires ZooKeeper 3.5 or newer and a configuration that
  advertises a usable client endpoint for every participant and observer. If a
  hint accepts the connection but the current ensemble endpoint set cannot be
  read or is malformed or incomplete, the command exits non-zero with a clear
  diagnostic instead of silently continuing with stale hints.
- The built-in ZooKeeper bootstrap hint remains `127.0.0.1:2181`; the built-in
  delay remains `3.0` seconds. Cluster, node name, and output file have no
  built-in defaults.
- ZooKeeper hosts apply to every subcommand. Cluster applies to `server` and
  `client`, node name applies to `server`, and delay and output file apply to
  `client`. The server endpoint has no configured or built-in default and must
  always be supplied as `--endpoint`. When any other required value has neither
  a command-line value nor a configured default, argument parsing fails with a
  clear diagnostic.
- Configured values receive the same validation as their command-line
  equivalents. Every host entry must contain a valid hostname or bracketed IP
  address and an integer port from 1 through 65535; empty entries are rejected.
  Delay and timeout must be finite non-negative numbers, and configured cluster
  and node names must be valid single ZooKeeper path components.
- Finding no configuration file is not an error. If the selected file exists
  but cannot be read, contains invalid dotenv syntax, or contains an invalid
  value used by the command, `zktest` exits non-zero with a diagnostic that
  names the file and setting when available. Resolve precedence before
  validating the setting values used by the active command.
- The repository contains a fully commented `sample.env` documenting every
  supported setting, the lookup order, and the precedence rules. Users can
  copy it to one of the lookup locations and uncomment the settings they need.

Definition of done (tests)

- In an isolated environment, give the three dotenv files distinct values.
  Verify that the CLI uses the first existing file, does not fill missing
  settings from later files, and falls back in the documented order as files
  are removed. Check quoted values, comments, and blank lines in each location.
- Supply conflicting values through CLI options, the process environment, and
  a dotenv file. Verify their precedence through the commands' observable
  behavior. With no file or overrides, verify the built-in host and delay
  defaults and the errors for missing required values. Verify that `server`
  still requires `--endpoint`.
- Exercise the supported settings through the commands that consume them.
  Check that invalid file values and their CLI equivalents are both rejected.
  Cover malformed hosts, invalid delay or timeout, and invalid path components.
- Use unreadable, malformed, and invalid-value configuration files. Verify a
  non-zero exit and a diagnostic that identifies the file and, where
  applicable, the offending setting.
- Bootstrap a long-running CLI command through one reachable hint in a list.
  Change the real ensemble's advertised endpoints and make the original
  endpoint unavailable. Verify that the command resumes its work through the
  updated endpoints while the dotenv file stays byte-for-byte unchanged.
- Connect to a reachable bootstrap endpoint whose ensemble configuration is
  unreadable, malformed, or incomplete. Verify a non-zero exit with a clear
  configuration diagnostic.
- Check that `sample.env` documents each supported setting, lookup order, and
  precedence, and that copying it with its settings commented out preserves
  the defaults.

## Start and stop a standalone development ZooKeeper server

As a developer, I want to start and stop a local standalone ZooKeeper server
with repository scripts, so that I can develop and test `zktest` against a
real ZooKeeper instance.

Acceptance criteria:

- `scripts/start-zookeeper` starts a single local ZooKeeper server, and
  `scripts/stop-zookeeper` stops the instance the start script manages.
- Both scripts use the dotenv lookup and environment precedence defined above.
  With the default configuration, `zktest` connects to the managed server at
  `127.0.0.1:2181`. The scripts accept a single local `ZKTEST_HOSTS` endpoint.
- The start script reports success only once the server accepts ZooKeeper
  client connections.
- Stopping the server preserves its data so persistent znodes remain available
  after a restart.
- `zktest` integration tests use a real standalone ZooKeeper server.

Definition of done (tests)

- Run `scripts/start-zookeeper` with the defaults and immediately connect
  with `uv run zktest lslr` after the script succeeds.
- Repeat with an isolated dotenv file setting a different local client port.
  In a separate case, override that port from the process environment. Verify
  that `zktest` reaches the configured endpoint and that the stop script
  stops the same instance while an independent instance stays reachable.
- Create a persistent znode with known data, stop the managed server, and
  verify its endpoint stops accepting ZooKeeper sessions. Restart it and
  read the same data with `uv run zktest cat`.

## Browse the complete znode tree

As a developer, I want to run `uv run zktest lslr` to see the complete znode
structure of the running local ZooKeeper instance, so that I can understand its
current state without opening an interactive ZooKeeper shell.

Acceptance criteria:

- The command connects to the local server at `127.0.0.1:2181` by default.
- It starts at `/` and prints every reachable znode path in a deterministic,
  depth-first order.
- It displays every standard ZooKeeper `Stat` metadata field for each znode,
  including transaction IDs, timestamps, versions, data length, child count,
  and ephemeral owner.
- It accepts `--format text|json`, defaulting to `text`. Text output is a
  color-free, headered table rendered by `rich`; JSON output is a single valid
  JSON document with no table or diagnostic text on standard output.
- It exits with a clear non-zero error when the server is unavailable.

Definition of done (tests)

- Populate a real local ZooKeeper server with siblings and nested children.
  Run `lslr` twice against the unchanged tree using the default connection
  settings. Verify that each run lists `/` and every reachable path in the
  same depth-first order.
- Run with the default format and with `--format json`. Verify a color-free
  table with headers in the first case and one parseable JSON document in
  the second. Verify the standard `Stat` fields and compare their values with
  ZooKeeper metadata for the fixture nodes.
- Run against an unavailable server and verify a non-zero exit and a clear
  connection diagnostic.

## List one znode's children

As a developer, I want to run `uv run zktest lr <znode-path>` to list one
znode and its immediate children, so that I can inspect a focused part of the
ZooKeeper tree.

Acceptance criteria:

- `<znode-path>` is an absolute ZooKeeper path, such as `/brokers/ids`.
- The output identifies the requested znode and lists only its direct children
  in a deterministic order.
- It accepts `--format text|json`, defaulting to `text`. Text output is a
  color-free, headered table rendered by `rich`; JSON output is a single valid
  JSON document with no table or diagnostic text on standard output.
- The command reports a missing znode clearly and exits non-zero.

Definition of done (tests)

- Create a parent with direct children and a grandchild, plus an unrelated
  sibling. Run `lr` on the parent and verify that it identifies the parent and
  lists exactly its direct children in the same order on repeated runs.
- Verify that the default output is a color-free table with headers and that
  `--format json` produces one parseable JSON document with the same result.
- Run `lr` with a relative path and with a missing absolute path. Verify
  a non-zero exit and the corresponding diagnostic in each case.

## Read znode data

As a developer, I want to run `uv run zktest cat <znode-path>` to print the
data stored in one znode, so that I can inspect configuration and state values
without using the interactive ZooKeeper client.

Acceptance criteria:

- `<znode-path>` is an absolute ZooKeeper path.
- The znode's raw data bytes are written to standard output without extra
  formatting or content protection.
- Empty znode data succeeds and produces no data output.
- A missing znode or unavailable server produces a clear non-zero error.

Definition of done (tests)

- Store binary data, including a NUL byte and a trailing newline. Run `cat`
  and compare stdout byte-for-byte with the stored payload.
- Read an empty znode and verify a zero exit status and zero stdout bytes.
- Run `cat` with a relative path, a missing znode, and an unavailable server.
  Verify a non-zero exit and the corresponding diagnostic in each case.

## Register an available server ephemerally

As a server process, I want to run
`uv run zktest server --cluster <cluster> --name <name> --endpoint <endpoint>`
when I come online, so that clients can discover my endpoint through ZooKeeper
while my process is running.

For example:

```console
uv run zktest server --cluster bpdb --name bpdb17 --endpoint 10.1.1.1:3306
```

Acceptance criteria:

- The command creates the cluster znode, `/bpdb` in the example, when it does
  not already exist. It uses an atomic create and treats an “already exists”
  result as success only for this persistent parent znode.
- It creates `/bpdb/bpdb17` as an ephemeral znode, with the bytes of
  `10.1.1.1:3306` as its data.
- The command remains in the foreground while its ZooKeeper session is live.
  On process exit, ZooKeeper automatically removes the ephemeral member znode.
- After a confirmed ZooKeeper session expiration, the command establishes a new
  session and re-creates its own ephemeral member znode. A temporary
  connection interruption must not cause a duplicate registration attempt
  while the original session can still recover.
- It fails clearly if the member znode already exists; it must not silently
  overwrite an endpoint or terminate the existing server registration.
- Cluster and member names must be valid single ZooKeeper path components and
  must not contain carriage-return or newline characters.
- The usual endpoint form is `<ip address>:<port number>` and the expected
  encoding is UTF-8. ZooKeeper stores opaque bytes. The command preserves
  those bytes and validates only that they contain neither LF (`0x0A`) nor NUL
  (`0x00`).
- A missing ZooKeeper server or a ZooKeeper connection failure produces a clear
  non-zero error.

Definition of done (tests)

- Start two `server` processes with distinct names in the same absent cluster.
  Verify that both register successfully, the parent is persistent, and each
  member has a nonzero ephemeral owner and the exact bytes supplied as
  its endpoint. Verify the commands remain running while their sessions are
  live. Exit one process and verify that its member disappears while the
  parent and the other member remain.
- Start a second process with the same cluster and member name. Verify a
  non-zero exit and a clear conflict diagnostic, and confirm the original
  endpoint is still registered under its original session.
- Interrupt connectivity briefly and verify that the process resumes with the
  same ephemeral owner. Force session expiration in a separate case and
  verify that the same process restores its endpoint under a new owner.
- Verify that an opaque endpoint with spaces and non-ASCII bytes is stored
  byte-for-byte. Where the platform supports byte-valued process arguments,
  include a byte sequence that is invalid UTF-8. Check that an endpoint with LF
  is rejected and that invalid cluster and member path components, including
  names with CR or LF, are rejected.
- Run against an unavailable server and verify a non-zero exit and a clear
  connection diagnostic.

## Render a cluster endpoint file after changes

As a client process, I want to run
`uv run zktest client --cluster <cluster> --file <outfile> [--delay <float-secs>]`
so that a local file is updated with every endpoint currently registered in a
cluster after the membership changes settle.

For a cluster containing `bpdb17` at `10.1.1.1:3306`, the output file contains:

```text
10.1.1.1:3306 # bpdb17
```

Acceptance criteria:

- The command validates that `--delay` is a finite float greater than or equal
  to zero. Default is 3.0.
- A missing cluster is a fatal error with a clear diagnostic; the command does
  not wait for that cluster to be created.
- It creates the full parent path for `--file`, then immediately renders the
  current cluster membership before waiting for ZooKeeper events.
- It watches the cluster znode for child additions and removals, and watches
  each current member for data changes, re-registering all ZooKeeper watches
  after every notification.
- On a change, it waits for a randomly chosen interval from zero through the
  configured maximum delay. Multiple changes during that period are coalesced
  into one render after the final change (debouncing).
- It guarantees eventual convergence to the current cluster state, not an
  output record of every transient change. It re-arms its watches before each
  jitter delay and performs a complete rescan after reconnecting.
- The render reads every current direct child of the cluster, fetches its data,
  sorts output by member name, and writes one `<endpoint> # <name>` line per
  member, terminated by LF. It copies endpoint bytes verbatim, without
  decoding them or attaching a media type or character set to the file.
- Each render writes to `<outfile>.<pid>` in the same directory and atomically
  replaces `<outfile>` with `rename(2)`, so readers never observe a partial
  list. An existing output file is a valid replacement target.
- An empty cluster produces an empty output file.
- The command never deletes the output file or otherwise cleans it up.
- A target file has one client writer. The PID suffix avoids temporary-file
  collisions, but concurrent writers would still race to replace the target.
- The command remains running and reconnects/re-registers watches after a
  transient ZooKeeper connection loss.
- If the cluster is deleted after startup, the command exits with a clear
  diagnostic and leaves its most recently rendered output file in place.
- Member data containing LF or NUL produces a clear diagnostic identifying
  the member. Preserve the last complete file if one exists.

Definition of done (tests)

- Start `client` with a populated cluster and a target in a missing parent
  directory. Verify that it creates the directory and renders the initial
  snapshot without waiting for a membership change. Verify exact line format
  and sorting by member name. Compare the output bytes with fixture data
  containing an endpoint with non-ASCII text and one with invalid UTF-8 bytes.
  Repeat with an empty cluster and with a target file that already exists.
- Add, remove, and update members in successive rounds. Verify that each
  round eventually appears in the file, including another data update to the
  same member and the removal of the final member.
- Exercise a burst of changes while a render is pending and verify convergence
  to the final state in a single render for that burst. Verify that readers
  observe complete snapshots during replacement. Cover zero delay, an explicit
  positive maximum, and the 3.0-second default without expecting a specific
  random delay.
- Interrupt the client's connection, change membership while it is offline,
  and reconnect. Verify that the output converges and that later changes are
  still reflected in the file.
- Start with a missing cluster, then separately delete the cluster after a
  successful render. Verify a non-zero exit and a clear diagnostic in both
  cases, and verify that the last rendered file survives the second case.
- Verify that a negative, non-finite, or non-numeric delay fails with a clear
  diagnostic. Supply member data containing LF and NUL in separate cases
  through ZooKeeper. Verify that each diagnostic identifies the member and
  any previously rendered file stays byte-for-byte intact.

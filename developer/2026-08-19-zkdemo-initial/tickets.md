# ZooKeeper inspection CLI tickets

```mermaid
flowchart TB
    T16["T-16 · Establish the new CLI and test foundation"]
    T12["T-12 · Discover advertised endpoints"]
    T02["T-02 · List immediate children"]
    T03["T-03 · Read raw znode data"]
    T04["T-04 · Browse the complete tree"]
    T05["T-05 · Register an ephemeral member"]
    T06["T-06 · Recover server registration"]
    T07["T-07 · Render the initial endpoint file"]
    T08["T-08 · Converge after membership changes"]
    T09["T-09 · Recover the endpoint client"]
    T11["T-11 · Resolve dotenv defaults"]
    T13["T-13 · Follow ensemble changes"]
    T14["T-14 · Manage standalone ZooKeeper"]
    T15["T-15 · Verify sample.env"]
    T16 --> T12
    T12 --> T02
    T12 --> T03
    T12 --> T04
    T12 --> T05
    T12 --> T07
    T05 --> T06
    T07 --> T08
    T08 --> T09
    T06 --> T13
    T09 --> T13
    T11 --> T13
    T02 --> T11
    T03 --> T11
    T04 --> T11
    T05 --> T11
    T07 --> T11
    T11 --> T14
    T11 --> T15
```

Approved plan for rebuilding from the revised user stories. This plan was
prepared against `67f7b38`.
Integration branch: `codex/zkdemo-initial`.
Starting commit: `c49737ed4ee340405f8f79d20315f95c2b9dd038`.

## Story references

IDs below refer to the current headings in [user-stories.md](user-stories.md).

| ID | Story |
| --- | --- |
| US-01 | Load command defaults from a dotenv file |
| US-02 | Start and stop a standalone development ZooKeeper server |
| US-03 | Browse the complete znode tree |
| US-04 | List one znode's children |
| US-05 | Read znode data |
| US-06 | Register an available server ephemerally |
| US-07 | Render a cluster endpoint file after changes |

## Shared definition of done

- Start with the first listed behavior through `uv run zktest` or the documented
  scripts. Add one failing test for the next behavior, make the smallest change
  that passes, and refactor with the tests green before moving on. Reuse coverage
  established by earlier tickets in this plan.
- Exercise real isolated ZooKeeper fixtures. Create and inspect fixture state
  through the ZooKeeper client API. Use a disposable real ensemble for
  reconfiguration. Required behavior needs passing evidence even if the existing
  suite skips when the ZooKeeper executable is unavailable.
- For code tickets, run the ticket's focused tests and `uv run pytest`,
  `uv run ruff check`, `uv run ruff format --check`, and `uv run ty check`.
  For T-15, record its manual checks. Commit a short report in this epic
  directory with the evidence for each ticket.
- Merge one green ticket at a time into the epic integration branch. Repeat
  the relevant checks on the merged result before marking the ticket complete
  or starting its dependents. Record the status and merge commit in this file.

## T-16 · Establish the new CLI and test foundation

**Stories** US-01, US-02, US-03, US-04, US-05, US-06, US-07 · **Prerequisites** none

1. Replace the legacy source, scripts, and tests with a fresh baseline on the
   epic integration branch. Retain the package metadata and development tooling
   needed to run it.
2. Verify a fresh install exposes `uv run zktest --help` with zero exit status.
   Register subcommands in the tickets that deliver their first working behavior.
3. Give CLI integration tests an isolated real single-participant ZooKeeper
   fixture with a usable `/zookeeper/config`. Verify session readiness through
   the public ZooKeeper client API and confirm the fixture tears down its process
   and runtime files. This fixture precedes the public management scripts in T-14.

**Evidence** CLI help smoke test and real-fixture startup and teardown checks.

## T-12 · Discover advertised endpoints

**Stories** US-01, US-03 · **Prerequisites** T-16

1. Use `lslr --format json` as the first working command. Supply a list of
   bootstrap hints through `ZKTEST_HOSTS` with one reachable endpoint. Verify
   the command can list `/` and that the shared connection code synchronizes
   and reads `/zookeeper/config` before handing the session to the command.
2. Verify discovery on a supported single-participant instance and on an
   ensemble with a participant and an observer. The connection must use the
   complete validated advertised set for reconnects. T-13 verifies that
   behavior through long-running commands.
3. With a reachable bootstrap, verify unreadable, malformed, empty, incomplete,
   or legacy configurations fail non-zero with a clear configuration
   diagnostic. Use a real fixture for reachable positive and unreadable cases.
   Use controlled configuration replies at the ZooKeeper protocol boundary
   for malformed cases that the real server refuses to advertise.

**Evidence** CLI-level discovery tests and review of the shared connection
path. Confirm it applies the complete endpoint set to Kazoo and requires
ZooKeeper 3.5 or newer for discovery.

## T-02 · List immediate children

**Story** US-04 · **Prerequisites** T-12

1. Through `lr <absolute-path> --format json`, verify the requested parent and
   exactly its direct children in stable order. Seed a grandchild and an
   unrelated sibling. Include a childless parent.
2. Verify the default color-free Rich table has headers, identifies the parent
   even when it has no children, and shows the same children as the single JSON
   document. Keep diagnostics off stdout.
3. Verify relative paths and missing absolute paths exit non-zero with distinct
   diagnostics.

**Evidence** CLI output and exit-status tests, including parent identity in
the text output for an empty listing.

## T-03 · Read raw znode data

**Story** US-05 · **Prerequisites** T-12

1. Through `cat <absolute-path>`, compare stdout byte-for-byte with a payload
   containing a NUL and a trailing newline. An empty znode exits successfully
   with zero stdout bytes.
2. Verify that a relative path, missing znode, and unavailable endpoint each
   exit non-zero with a diagnostic on stderr and no data on stdout.

**Evidence** Byte-level subprocess assertions and stderr checks for each error.

## T-04 · Browse the complete tree

**Story** US-03 · **Prerequisites** T-12

1. With no configuration overrides and an isolated server at
   `127.0.0.1:2181`, run `lslr` twice. Verify `/` and every reachable znode
   appear in the same depth-first order with siblings and nested children.
2. Compare each standard ZooKeeper `Stat` field against fixture metadata.
   Verify the default color-free Rich table with headers and a single clean
   JSON document with `--format json`.
3. Verify an unavailable endpoint produces a non-zero connection diagnostic.

**Evidence** CLI listing and metadata comparisons. Run the default-port case
in an isolated environment that owns port 2181.

## T-05 · Register an ephemeral member

**Story** US-06 · **Prerequisites** T-12

1. Start two `server` processes with distinct names against an absent cluster
   and verify both stay in the foreground. Check the persistent parent and each
   member's nonzero ephemeral owner and exact endpoint bytes, including an
   opaque endpoint with spaces and non-ASCII text. Where byte-valued process
   arguments are supported, include invalid UTF-8. Review that the parent is created
   atomically and that only a persistent parent's existing result is accepted.
2. Start a duplicate process and verify a non-zero conflict diagnostic and
   unchanged original data and owner. Exit one original process and verify only
   its member disappears.
3. Verify invalid cluster and member path components, including names with CR
   or LF, fail. Endpoint data is valid as raw bytes except for LF (`0x0A`) or
   NUL (`0x00`). Verify LF through the CLI. Cover NUL through ZooKeeper in T-07
   because process arguments cannot carry it. Verify an unavailable server
   produces a clear non-zero connection diagnostic.

**Evidence** CLI subprocess tests and ZooKeeper metadata to verify ownership.

## T-06 · Recover server registration

**Story** US-06 · **Prerequisites** T-05

1. Interrupt connectivity for less than the negotiated session timeout. Verify
   the same `server` process resumes without a duplicate conflict and its znode
   retains its ephemeral owner and data.
2. In a separate case, confirm session expiration through the fixture, then
   restore connectivity. Verify the same process restores its member with the
   original data under a new owner. Confirm the parent and unrelated members
   survive.

**Evidence** Subprocess cases against real ZooKeeper that distinguish temporary
disconnection from confirmed session expiration.

## T-07 · Render the initial endpoint file

**Story** US-07 · **Prerequisites** T-12

1. Launch `client --cluster ... --file ...` for a populated cluster. Verify
   it creates missing parent directories and promptly writes the initial
   snapshot without a ZooKeeper change. Expect one exact `<endpoint> # <name>`
   line per direct child, sorted by member name and terminated by LF. Compare
   file bytes with fixture values containing an IP and port, non-ASCII text,
   a CR byte, and invalid UTF-8. Preserve each endpoint byte as supplied.
2. Verify an existing target is replaced and an empty cluster produces a
   zero-byte file. After the process exits, the last output remains available.
3. Verify a missing cluster fails immediately. Seed LF and NUL in member data
   in separate cases. Verify each diagnostic identifies the member and leaves
   any previously published snapshot intact.

**Evidence** Initial render and error cases through the CLI with membership
seeded through the ZooKeeper client API.

## T-08 · Converge after membership changes

**Story** US-07 · **Prerequisites** T-07

1. With `client --delay 0`, add, update twice, and remove a member in successive
   rounds. Drop the final child and verify an empty file. Exercise a change near
   initial watch installation and a child disappearing while it is being read.
   Both must converge while the cluster exists.
2. With a positive maximum, produce a burst while a render is pending and
   verify one replacement for the burst after its final change. Use a
   controlled time or random boundary if needed to guarantee the overlap.
   Exercise the public CLI with zero delay, an explicit positive maximum,
   and the 3.0-second default. Check the allowed delay bounds without relying
   on a sampled delay or assuming predictable process scheduling.
3. Observe output throughout repeated replacements and verify every read is a
   complete old or new snapshot. Review that watches for the cluster's children
   and each current member's data are re-armed before waiting on each change.
   Confirm replacement uses a same-directory `<outfile>.<pid>` and an atomic
   rename. Each target has one client writer.

**Evidence** Watch and atomicity cases through the CLI. Observe file
replacements separately from final file contents to verify coalescing.

## T-09 · Recover the endpoint client

**Story** US-07 · **Prerequisites** T-08

1. Interrupt the running client's connection and change membership while it is
   offline. Reconnect and verify that the same process rescans and converges.
   A subsequent member data change and child removal must still appear.
2. Delete the cluster after a successful render. Verify the process exits
   non-zero with a clear cluster diagnostic and the last file survives. Check
   that a member update containing LF or NUL after startup also identifies the
   member in the diagnostic and preserves the last complete file.

**Evidence** Recovery, cluster deletion, and malformed updates through the
public CLI against real ZooKeeper.

## T-11 · Resolve dotenv defaults

**Stories** US-01, US-07 · **Prerequisites** T-02, T-03, T-04, T-05, T-07

1. Run public commands with distinct files in the working directory, home, and
   system location. Remove them in lookup order to prove first-existing
   selection and fallback. Include quotes, comments, and blank lines at each
   location. An incomplete first file never borrows settings from later files.
2. Verify explicit options override environment and the environment overrides
   the selected file. Accept `--hosts` and `--timeout` as global options before
   the subcommand. Exercise both across commands, cluster on `server` and
   `client`, node name on `server`, and file and delay on `client`.
   With all overrides absent, verify host `127.0.0.1:2181`, delay `3.0`, and
   required cluster, node name and file options. `server` always requires
   `--endpoint`.
3. Verify equivalent validation across the supported sources. Cover hostnames,
   bracketed IPs, empty host entries, missing or invalid ports and bounds
   `1`–`65535`, non-numeric and non-finite delay and timeout, negative values,
   zero, and valid and invalid ZooKeeper path components. Always reject invalid
   syntax in the selected file. Validate setting values after resolving
   precedence for the active command. Verify a valid override works when a
   file value is invalid and an invalid value for another command is ignored.
   Diagnostics for unreadable files, invalid syntax, and invalid effective
   file values name the file and identify the setting when available.

**Evidence** Public CLI precedence and validation cases. Isolate the
system-file case so it never writes to the host's `/etc`. Exercise the
documented `server` and `client` flow with defaults supplied by a dotenv file.

## T-13 · Follow ensemble changes

**Story** US-01 · **Prerequisites** T-06, T-09, T-11

1. Bootstrap a long-running CLI through one reachable hint. Block access to it
   without reconfiguring the ensemble. Verify reconnect through an alternate
   endpoint present in the initially advertised set only.
2. Bootstrap through one reachable hint from a dotenv file, then reconfigure
   a real ensemble to advertise new client endpoints. Make the bootstrap
   endpoint unavailable and verify the same process resumes useful work through
   a newly advertised endpoint. Compare the dotenv file byte-for-byte before
   startup and after reconnection.
3. Apply another configuration change after reconnecting to verify discovery
   continues. Exercise the connection path for both `server` and `client`.
   Review that refresh synchronizes and reads the new complete set and re-arms
   the configuration watch. Incomplete or invalid updates must never replace
   the last validated endpoint set with partial addresses.

**Evidence** Real-ensemble CLI cases showing useful work after reconnection.

## T-14 · Manage standalone ZooKeeper

**Story** US-02 · **Prerequisites** T-11

1. Run `scripts/start-zookeeper` with defaults and immediately connect using
   `uv run zktest lslr` after it succeeds. Success means a ZooKeeper client
   session can open and the managed instance advertises its client endpoint.
2. Repeat with an isolated dotenv file setting a different local endpoint,
   then with an environment override. Verify `scripts/stop-zookeeper` follows
   the same lookup and precedence, stops the correct instance, and leaves an independent
   instance reachable. Exercise cwd, home, and system fallback with the same
   isolation used for T-11.
3. Create a persistent znode. Stop the managed instance, verify that it no
   longer accepts sessions, restart it, and read the same bytes via
   `uv run zktest cat`.
4. The scripts use `127.0.0.1:2181` by default and accept a single local
   `ZKTEST_HOSTS` endpoint. A multi-endpoint or nonlocal setting fails with a
   diagnostic. The two extensionless scripts replace the former `.sh` entry
   points. Update the setup instructions to use the new names.

**Evidence** Public script coverage alongside the real-server fixture. Prefer
Python entry points that share the CLI's dotenv parser, host validation, and
readiness probe logic. Verify the documented invocations from a clean setup.

## T-15 · Verify sample.env

**Story** US-01 · **Prerequisites** T-11

Ensure `sample.env` stays fully commented and documents the six supported
settings, search order, precedence, built-in defaults, the global `--hosts`
and `--timeout` options, bootstrap and discovery behavior, and the mandatory
`server --endpoint` option.

**Evidence** Review the file against the approved configuration contract. Copy
the commented sample as `.env` into an isolated working directory and manually
verify the same CLI defaults and required options as with no configuration file.

## Shared-code conflicts

- T-02, T-03, T-04, T-05 and T-11 may touch `cli.py`. T-02, T-03 and T-04 may
  also touch `listing.py`. Compare planned edits before dispatching these tickets.
- Coordinate T-05 and T-11 on component validation. T-11 and T-12 also share
  endpoint validation. T-11 and T-14 share configuration loading. Keep a single
  validation and configuration path for the CLI and scripts.
- T-06 and T-09 can overlap with T-13 where the commands handle connection
  changes. Coordinate edits to `tests/conftest.py` and ensemble fixtures across
  the integration tickets. Run conflicting edits in sequence and isolate ports
  and runtime directories for tests that run in parallel.

## Notes

- The revised stories are the source of truth for the new implementation and
  its acceptance tests. The standalone command interface is
  `scripts/start-zookeeper` and `scripts/stop-zookeeper`.
- Historical IDs with matching outcomes were retained. T-01 and T-10 remain
  retired. T-16 establishes the fresh implementation and fixture baseline.

## Integration status

| Ticket | Status | Merge commit |
| --- | --- | --- |
| T-16 | Complete, merged checks passed | `489f56d` |
| T-12 | Complete, merged checks passed | `41afc43` |
| T-02 | Complete, merged checks passed | `13c2161` |
| T-07 | Complete, merged checks passed | `0cc6d9f` |
| T-05 | Complete, merged checks passed | `54cfb95` |
| T-04 | Complete, merged checks passed, including port 2181 in Linux | `2757ad3` |
| T-03 | Complete, merged checks passed | `00ec7a8` |
| T-08 | Complete, merged checks passed | `240a5ee` |
| T-06 | Complete, merged checks passed | `1a40c8e` |
| T-09 | Complete, merged checks passed | `979b951` |
| T-11 | Complete, merged checks passed, including the real system file in Linux | `10a5af2` |
| T-15 | Complete, merged manual verification passed at real port 2181 in Linux | `b9aef4c` |
| T-13 | Complete, merged checks passed | `c8ff37e` |
| T-14 | Complete, merged checks passed, including port 2181 and the real system file in Linux | `a2ddd00` |

# ZooKeeper CLI epic review

Standards and specification were reviewed independently from
`c49737ed4ee340405f8f79d20315f95c2b9dd038` through `a2ddd00`.
The follow-up implementation is integrated at `aecbcd0`.

## Standards

- **Null data at the Kazoo boundary.** ZooKeeper can return a null payload,
  which caused `cat` and the endpoint renderer to raise `TypeError`. Both
  now handle it as empty data. Real CLI regression cases cover both paths
  in `1f1f7b7`.
- **Retry after an interrupted standalone setup.** The configuration file
  served as the initialization marker during an in-place write. The
  management command now publishes the complete configuration with an
  atomic rename. An injected partial write and successful retry through
  the public script cover the fix in `8edafb0`.
- **Inherited CLI test settings.** Ordinary CLI invocations could inherit
  a developer's dotenv files and environment. The suite now starts those
  invocations in isolated directories with controlled settings.
  Running from a directory with a malformed dotenv file established the
  failure and verified the correction in `8edafb0`.
- **Duplicated fixture and launcher configuration.** The isolated fixture
  and management scripts each generate a single-participant configuration.
  Independent provisioning is intentional. The script tests exercise the
  production launcher and compare its advertised identity, and CLI tests
  exercise separately provisioned ZooKeeper.

The first full Linux run also exposed a znode shared between two dotenv
tests. The system-path scenario now uses its own cluster names. All 96
configuration and script cases then passed together in isolated Linux.

## Spec

- **Empty payloads.** The US-05 null-payload case and its US-07 membership
  equivalent are covered by the byte-level CLI fixes above.
- **Cluster replacement after deletion.** The endpoint client now checks the
  cluster's creation transaction ID, including after reconnect. A regression
  test deletes and recreates the cluster during a partition and verifies that
  the client preserves its last output and exits with a cluster diagnostic.
  The `lr` parent label was also adjusted to preserve long paths in text.
- **Watch recovery after a denied read.** After a one-shot watch fires, the
  worker backs off and retries an unreadable refresh. A real ACL change
  proves that the same session restores the watch and applies the new
  advertised set when access returns.
- **Incomplete hierarchical membership.** The parser checks group and weight
  references against the full server list before handing any endpoint to
  Kazoo. Protocol-boundary cases cover the missing-member diagnostic.
- **Timing of the reconnect pool change.** Every complete configuration is
  applied through Kazoo's public host update API. Kazoo can still attempt an
  already-resolved address from an in-flight connection cycle before its next
  lookup. The integration cases verify useful work through initial alternate
  endpoints and newly advertised addresses on the same CLI processes.
  [Kazoo host-update API](https://kazoo.readthedocs.io/en/stable/api/client.html#kazoo.client.KazooClient.set_hosts)

The scripts expose the documented `ZKDEMO_RUNTIME_DIR` override to keep
independent instances and their data separate during development and checks.

Four findings were recorded under Standards and five under Spec. The most
consequential Standards issue was the unrecoverable partial configuration
write. Under Spec, the lost configuration watch could leave the reconnect
pool stale until another connection event.

## Final checks

The integration revision `aecbcd0` passed all 166 tests in isolated Linux.
The macOS host passed 162 tests, and Linux covered its four isolation skips.
Ruff lint and formatting, ty, lockfile validation, shell syntax, and the
[operator walkthrough](demo.md) passed.

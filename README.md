# zktest

`zktest` inspects ZooKeeper and manages service endpoints.

For local development, install Java, ZooKeeper 3.5 or later, and `uv`. Make
`zkServer` or `zkServer.sh` available on your `PATH`, or set `ZOOKEEPER_HOME`
to a ZooKeeper installation containing `bin/zkServer.sh`.

From the repository root, install the project, start ZooKeeper, and inspect
the znode tree.

```sh
uv sync
scripts/start-zookeeper
uv run zktest lslr
scripts/stop-zookeeper
```

The start script waits until ZooKeeper accepts sessions. The stop script
keeps persistent znode data for the next start. Both scripts use
`127.0.0.1:2181` by default and accept a single local endpoint through
`ZKTEST_HOSTS`. You can set it in the environment or in the first existing
dotenv file among `.env` in the current directory, `$HOME/.zktest.ini`,
and `/etc/zktest.ini`. The environment takes precedence over that file.

Server data and logs live under `.zookeeper/` in the repository. Set
`ZKDEMO_RUNTIME_DIR` to use another directory and use the same value when
starting and stopping the instance.

Run `uv run zktest --help` for the CLI options.

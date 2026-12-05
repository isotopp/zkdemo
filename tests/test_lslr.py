import errno
import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import free_ports, running_zookeeper
from kazoo.client import KazooClient

EXPECTED_PATHS = [
    "/",
    "/library",
    "/library/branch",
    "/library/branch/nested",
    "/library/shelf",
    "/zookeeper",
    "/zookeeper/config",
    "/zookeeper/quota",
]


def run_lslr(
    directory: Path, *args: str, hosts: str | None = None, timeout: str | None = None
) -> subprocess.CompletedProcess[bytes]:
    env = {
        key: value for key, value in os.environ.items() if not key.startswith("ZKTEST_")
    }
    env["HOME"] = str(directory)
    if hosts is not None:
        env["ZKTEST_HOSTS"] = hosts
    options = ["--timeout", timeout] if timeout is not None else []
    return subprocess.run(
        [Path(sys.executable).with_name("zktest"), *options, "lslr", *args],
        cwd=directory,
        env=env,
        capture_output=True,
        timeout=20,
    )


def seed_tree(client: KazooClient) -> None:
    client.create("/library", b"collections")
    client.create("/library/shelf", b"\x00\xff", ephemeral=True)
    client.create("/library/branch", b"branch")
    client.create("/library/branch/nested", b"first")
    client.set("/library/branch/nested", b"second")


@pytest.mark.parametrize(
    "default_port", [False, True], ids=["free-port", "default-port"]
)
def test_lslr_lists_every_node_in_stable_depth_first_order(
    tmp_path: Path, default_port: bool
) -> None:
    if default_port:
        try:
            free_ports(2181)
        except OSError as exc:
            if exc.errno != errno.EADDRINUSE:
                raise
            pytest.skip("default port 2181 is occupied by a different service")
    with running_zookeeper(
        tmp_path / "zookeeper", port=2181 if default_port else 0
    ) as zk:
        client = KazooClient(hosts=zk.hosts)
        try:
            client.start(timeout=5)
            seed_tree(client)
            hosts = None if default_port else zk.hosts
            first = run_lslr(tmp_path, "--format", "json", hosts=hosts)
            second = run_lslr(tmp_path, "--format", "json", hosts=hosts)
        finally:
            client.stop()
            client.close()

    assert first.returncode == second.returncode == 0, (first.stderr, second.stderr)
    assert first.stdout == second.stdout
    assert [row["path"] for row in json.loads(first.stdout)] == EXPECTED_PATHS


def test_lslr_json_reports_all_standard_stat_values(tmp_path: Path) -> None:
    with running_zookeeper(tmp_path / "zookeeper") as zk:
        client = KazooClient(hosts=zk.hosts)
        try:
            client.start(timeout=5)
            seed_tree(client)
            expected = {path: client.get(path)[1]._asdict() for path in EXPECTED_PATHS}
            result = run_lslr(tmp_path, "--format", "json", hosts=zk.hosts)
        finally:
            client.stop()
            client.close()

    assert result.returncode == 0, result.stderr
    actual = {node["path"]: node["stat"] for node in json.loads(result.stdout)}
    assert actual == expected
    assert actual["/library/shelf"]["ephemeralOwner"] != 0
    assert actual["/library/branch/nested"]["version"] == 1


def test_lslr_default_is_color_free_table_with_full_stats_when_piped(
    tmp_path: Path,
) -> None:
    with running_zookeeper(tmp_path / "zookeeper") as zk:
        client = KazooClient(hosts=zk.hosts)
        try:
            client.start(timeout=5)
            path = "/[bold]" + "図" * 45
            client.create(path, b"payload", ephemeral=True)
            _, stat = client.get(path)
            result = run_lslr(tmp_path, hosts=zk.hosts)
        finally:
            client.stop()
            client.close()

    assert result.returncode == 0, result.stderr
    assert b"\x1b" not in result.stdout
    table = result.stdout.decode()
    for heading in ("Path", *stat._fields):
        assert heading in table
    row = next(line for line in table.splitlines() if path in line)
    cells = re.findall(r"-?\d+", row)
    assert cells == [str(value) for value in stat]


def test_lslr_unavailable_endpoint_reports_connection_error(tmp_path: Path) -> None:
    port = free_ports(0)[0]
    result = run_lslr(tmp_path, hosts=f"127.0.0.1:{port}", timeout="0.3")

    assert result.returncode != 0
    assert result.stdout == b""
    assert b"could not connect to ZooKeeper" in result.stderr

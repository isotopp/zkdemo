import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import free_ports
from kazoo.client import KazooClient


def cat(hosts: str, path: str, *options: str) -> subprocess.CompletedProcess[bytes]:
    return subprocess.run(
        [Path(sys.executable).with_name("zktest"), *options, "cat", path],
        env=os.environ | {"ZKTEST_HOSTS": hosts},
        capture_output=True,
        timeout=15,
    )


@pytest.mark.parametrize("data", [b"raw\0\xff\n", b"", None])
def test_writes_exact_znode_bytes(zookeeper_hosts: str, data: bytes | None) -> None:
    client = KazooClient(hosts=zookeeper_hosts)
    client.start(timeout=5)
    try:
        path = client.create("/cat", data, sequence=True, ephemeral=True)
        result = cat(zookeeper_hosts, path)
        assert result.returncode == 0, result.stderr
        assert result.stdout == (data or b"")
        assert result.stderr == b""
    finally:
        client.stop()
        client.close()


@pytest.mark.parametrize(
    ("path", "diagnostic"),
    [("relative", b"absolute"), ("/cat-missing", b"znode does not exist")],
)
def test_invalid_or_missing_path_has_no_stdout(
    zookeeper_hosts: str, path: str, diagnostic: bytes
) -> None:
    result = cat(zookeeper_hosts, path)
    assert result.returncode != 0
    assert result.stdout == b""
    assert diagnostic in result.stderr


def test_unavailable_endpoint_has_no_stdout() -> None:
    port = free_ports(0)[0]
    result = cat(f"127.0.0.1:{port}", "/", "--timeout", "0.3")
    assert result.returncode != 0
    assert result.stdout == b""
    assert b"could not connect to ZooKeeper" in result.stderr

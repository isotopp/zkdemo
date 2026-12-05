"""Initial endpoint file rendering through the installed command."""

import os
import subprocess
import sys
import time
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from kazoo.client import KazooClient


@pytest.fixture
def client_zookeeper(zookeeper_hosts: str) -> Iterator[KazooClient]:
    client = KazooClient(hosts=zookeeper_hosts)
    try:
        client.start(timeout=5)
        yield client
    finally:
        client.stop()
        client.close()


@contextmanager
def endpoint_client(
    hosts: str, cluster: str, target: Path, *options: str
) -> Generator[subprocess.Popen[bytes]]:
    command = [
        Path(sys.executable).with_name("zktest"),
        "client",
        "--cluster",
        cluster,
        "--file",
        target,
        *options,
    ]
    with subprocess.Popen(
        command,
        env=os.environ | {"ZKTEST_HOSTS": hosts},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        try:
            yield process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    process.communicate(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.communicate()


def await_output(
    process: subprocess.Popen[bytes], target: Path, expected: bytes
) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if process.poll() is not None:
            pytest.fail(
                f"client exited before publishing: {process.communicate()[1]!r}"
            )
        if target.is_file() and target.read_bytes() == expected:
            return
        time.sleep(0.01)
    pytest.fail(f"client did not publish {expected!r} to {target}")


def test_publishes_initial_snapshot_as_raw_sorted_lines(
    zookeeper_hosts: str, client_zookeeper: KazooClient, tmp_path: Path
) -> None:
    client_zookeeper.create("/initial-snapshot")
    client_zookeeper.create("/initial-snapshot/zz-raw", b"legacy\xff\r")
    client_zookeeper.create("/initial-snapshot/bb-text", "host café".encode())
    client_zookeeper.create("/initial-snapshot/aa-ip", b"10.0.0.1:3306")
    target = tmp_path / "new" / "directory" / "endpoints"
    expected = (
        b"10.0.0.1:3306 # aa-ip\nhost caf\xc3\xa9 # bb-text\nlegacy\xff\r # zz-raw\n"
    )

    with endpoint_client(zookeeper_hosts, "initial-snapshot", target) as process:
        await_output(process, target, expected)
        assert process.poll() is None

    assert target.read_bytes() == expected


def test_replaces_existing_file_with_empty_cluster_snapshot(
    zookeeper_hosts: str, client_zookeeper: KazooClient, tmp_path: Path
) -> None:
    client_zookeeper.create("/empty-snapshot")
    target = tmp_path / "endpoints"
    target.write_bytes(b"old content\n")

    with endpoint_client(zookeeper_hosts, "empty-snapshot", target) as process:
        await_output(process, target, b"")

    assert target.read_bytes() == b""


def test_reports_missing_cluster_without_waiting(
    zookeeper_hosts: str, tmp_path: Path
) -> None:
    target = tmp_path / "endpoints"

    with endpoint_client(zookeeper_hosts, "absent-snapshot", target) as process:
        stdout, stderr = process.communicate(timeout=5)
        assert process.returncode != 0

    assert stdout == b""
    assert b"cluster '/absent-snapshot' does not exist" in stderr
    assert not target.exists()


@pytest.mark.parametrize(
    ("invalid", "byte_name"), [(b"line\nfeed", b"LF"), (b"n\0ul", b"NUL")]
)
def test_reports_invalid_endpoint_without_replacing_last_snapshot(
    zookeeper_hosts: str,
    client_zookeeper: KazooClient,
    tmp_path: Path,
    invalid: bytes,
    byte_name: bytes,
) -> None:
    cluster = f"invalid-snapshot-{byte_name.decode().lower()}"
    client_zookeeper.create(f"/{cluster}")
    client_zookeeper.create(f"/{cluster}/bad-member", invalid)
    target = tmp_path / "endpoints"
    target.write_bytes(b"last complete snapshot\n")

    with endpoint_client(zookeeper_hosts, cluster, target) as process:
        stdout, stderr = process.communicate(timeout=5)
        assert process.returncode != 0

    assert stdout == b""
    assert b"bad-member" in stderr
    assert byte_name in stderr
    assert target.read_bytes() == b"last complete snapshot\n"

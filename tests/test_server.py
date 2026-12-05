"""Public CLI registration tests against isolated ZooKeeper."""

import os
import subprocess
import sys
import time
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from conftest import free_ports
from kazoo.client import KazooClient


@pytest.fixture
def observer(zookeeper_hosts: str) -> Iterator[KazooClient]:
    client = KazooClient(hosts=zookeeper_hosts)
    try:
        client.start(timeout=5)
        yield client
    finally:
        client.stop()
        client.close()


def server_command(*args: str | bytes, timeout: str | None = None) -> list[str | bytes]:
    cli = Path(sys.executable).with_name("zktest")
    options = ["--timeout", timeout] if timeout is not None else []
    return [str(cli), *options, "server", *args]


@contextmanager
def foreground_server(
    hosts: str, *args: str | bytes
) -> Generator[subprocess.Popen[bytes]]:
    with subprocess.Popen(
        server_command(*args),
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


def wait_for_member(
    observer: KazooClient, process: subprocess.Popen[bytes], path: str
) -> None:
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if process.poll() is not None:
            _, diagnostic = process.communicate()
            pytest.fail(f"server exited before registering {path}: {diagnostic!r}")
        if observer.exists(path) is not None:
            return
        time.sleep(0.02)
    pytest.fail(f"server did not register {path}")


def test_two_servers_register_opaque_bytes_under_a_persistent_parent(
    zookeeper_hosts: str, observer: KazooClient
) -> None:
    first = "opaque café endpoint"
    second = b"127.0.0.1:3306 \xff\r"
    assert observer.exists("/registration") is None
    with (
        foreground_server(
            zookeeper_hosts,
            "--cluster",
            "registration",
            "--name",
            "a",
            "--endpoint",
            first,
        ) as process_a,
        foreground_server(
            zookeeper_hosts,
            "--cluster",
            "registration",
            "--name",
            "b",
            "--endpoint",
            second,
        ) as process_b,
    ):
        wait_for_member(observer, process_a, "/registration/a")
        wait_for_member(observer, process_b, "/registration/b")
        parent = observer.exists("/registration")
        assert parent is not None and parent.ephemeralOwner == 0
        data_a, stat_a = observer.get("/registration/a")
        data_b, stat_b = observer.get("/registration/b")
        assert (data_a, data_b) == (first.encode(), second)
        assert stat_a.ephemeralOwner != 0
        assert stat_b.ephemeralOwner != 0
        assert stat_a.ephemeralOwner != stat_b.ephemeralOwner
        assert process_a.poll() is None
        assert process_b.poll() is None


def test_duplicate_registration_leaves_the_original_member_unchanged(
    zookeeper_hosts: str, observer: KazooClient
) -> None:
    with foreground_server(
        zookeeper_hosts,
        "--cluster",
        "duplicates",
        "--name",
        "a",
        "--endpoint",
        "original",
    ) as original:
        wait_for_member(observer, original, "/duplicates/a")
        before = observer.get("/duplicates/a")
        result = subprocess.run(
            server_command(
                "--cluster", "duplicates", "--name", "a", "--endpoint", "replacement"
            ),
            env=os.environ | {"ZKTEST_HOSTS": zookeeper_hosts},
            capture_output=True,
            timeout=5,
            check=False,
        )
        assert result.returncode != 0
        assert b"/duplicates/a" in result.stderr
        assert b"already exists" in result.stderr
        assert observer.get("/duplicates/a") == before
        assert original.poll() is None


def test_ephemeral_znode_cannot_be_a_cluster(
    zookeeper_hosts: str, observer: KazooClient
) -> None:
    observer.create("/ephemeral-cluster", ephemeral=True)
    result = subprocess.run(
        server_command(
            "--cluster", "ephemeral-cluster", "--name", "a", "--endpoint", "data"
        ),
        env=os.environ | {"ZKTEST_HOSTS": zookeeper_hosts},
        capture_output=True,
        timeout=5,
        check=False,
    )
    assert result.returncode != 0
    assert b"/ephemeral-cluster" in result.stderr
    assert b"persistent" in result.stderr
    assert observer.get_children("/ephemeral-cluster") == []


def test_exiting_server_withdraws_only_its_own_member(
    zookeeper_hosts: str, observer: KazooClient
) -> None:
    with foreground_server(
        zookeeper_hosts, "--cluster", "withdrawal", "--name", "a", "--endpoint", "first"
    ) as process_a:
        wait_for_member(observer, process_a, "/withdrawal/a")
        with foreground_server(
            zookeeper_hosts,
            "--cluster",
            "withdrawal",
            "--name",
            "b",
            "--endpoint",
            "second",
        ) as process_b:
            wait_for_member(observer, process_b, "/withdrawal/b")
            remaining = observer.get("/withdrawal/b")

            process_a.terminate()
            process_a.communicate(timeout=5)

            assert process_a.returncode == 0
            assert observer.get_children("/withdrawal") == ["b"]
            assert observer.get("/withdrawal/b") == remaining
            assert process_b.poll() is None


@pytest.mark.parametrize("flag", ["--cluster", "--name"])
@pytest.mark.parametrize(
    "invalid", ["", ".", "..", "slash/name", "carriage\rreturn", "line\nfeed"]
)
def test_rejects_invalid_cluster_and_member_components(
    zookeeper_hosts: str, flag: str, invalid: str
) -> None:
    arguments = {"--cluster": "validation", "--name": "a", "--endpoint": "data"}
    arguments[flag] = invalid
    args = [argument for option in arguments.items() for argument in option]
    result = subprocess.run(
        server_command(*args),
        env=os.environ | {"ZKTEST_HOSTS": zookeeper_hosts},
        capture_output=True,
        timeout=5,
        check=False,
    )
    assert result.returncode != 0
    assert flag.encode() in result.stderr
    assert b"ZooKeeper path component" in result.stderr


def test_rejects_lf_in_endpoint_data(
    zookeeper_hosts: str, observer: KazooClient
) -> None:
    result = subprocess.run(
        server_command(
            "--cluster", "lf-payload", "--name", "a", "--endpoint", "data\nmore"
        ),
        env=os.environ | {"ZKTEST_HOSTS": zookeeper_hosts},
        capture_output=True,
        timeout=2,
        check=False,
    )
    assert result.returncode != 0
    assert b"--endpoint" in result.stderr
    assert b"LF" in result.stderr
    assert observer.exists("/lf-payload") is None


def test_unavailable_zookeeper_reports_connection_failure() -> None:
    hosts = f"127.0.0.1:{free_ports(0)[0]}"
    result = subprocess.run(
        server_command(
            "--cluster", "offline", "--name", "a", "--endpoint", "data", timeout="0.3"
        ),
        env=os.environ | {"ZKTEST_HOSTS": hosts},
        capture_output=True,
        timeout=20,
        check=False,
    )
    assert result.returncode != 0
    assert b"could not connect to ZooKeeper" in result.stderr
    assert hosts.encode() in result.stderr
    assert result.stdout == b""

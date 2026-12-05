"""Public CLI recovery with real ZooKeeper session interruptions."""

import subprocess
import time
from pathlib import Path

import pytest
from kazoo.client import KazooClient
from relay_fixture import Relay, routed_environment, running_relay
from test_server import foreground_server, wait_for_member
from test_server import observer as observer


def route_subprocess(
    relay: Relay, hosts: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    port = int(hosts.rsplit(":", 1)[1])
    for key, value in routed_environment(tmp_path, {port: relay}).items():
        monkeypatch.setenv(key, value)


def test_temporary_disconnect_keeps_the_same_owner(
    zookeeper_hosts: str,
    observer: KazooClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cluster = "transient"
    path = f"/{cluster}/a"
    port = int(zookeeper_hosts.rsplit(":", 1)[1])
    with running_relay(port) as relay:
        route_subprocess(relay, zookeeper_hosts, tmp_path, monkeypatch)
        with foreground_server(
            zookeeper_hosts, "--cluster", cluster, "--name", "a", "--endpoint", "data"
        ) as process:
            wait_for_member(observer, process, path)
            before = observer.get(path)
            assert relay.connected.is_set()

            relay.disconnect()
            assert observer.get(path) == before
            relay.resume()

            assert relay.connected.wait(5), "CLI did not reconnect to ZooKeeper"
            with pytest.raises(subprocess.TimeoutExpired):
                process.wait(timeout=0.25)
            assert observer.get(path) == before


def test_expired_session_restores_its_registration_under_a_new_owner(
    zookeeper_hosts: str,
    observer: KazooClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    cluster = "expires"
    path = f"/{cluster}/a"
    sibling = f"/{cluster}/b"
    port = int(zookeeper_hosts.rsplit(":", 1)[1])
    sender = b"opaque \xff bytes"
    with running_relay(port) as relay:
        route_subprocess(relay, zookeeper_hosts, tmp_path, monkeypatch)
        with foreground_server(
            zookeeper_hosts, "--cluster", cluster, "--name", "a", "--endpoint", sender
        ) as process:
            wait_for_member(observer, process, path)
            _, before = observer.get(path)
            observer.create(sibling, b"unrelated", ephemeral=True)
            original_sibling = observer.get(sibling)
            original_parent = observer.exists(f"/{cluster}")
            assert original_parent is not None

            relay.disconnect()
            deadline = time.monotonic() + 16
            while observer.exists(path) is not None and time.monotonic() < deadline:
                time.sleep(0.05)
            assert observer.exists(path) is None, "ZooKeeper did not expire CLI session"
            relay.resume()

            # An extended interruption enters Kazoo's exponential backoff.
            # Wait for upstream traffic before timing the registration work.
            assert relay.connected.wait(20), "CLI did not reconnect to ZooKeeper"
            wait_for_member(observer, process, path)
            restored_data, restored = observer.get(path)
            parent = observer.exists(f"/{cluster}")
            assert process.poll() is None
            assert restored_data == sender
            assert restored.ephemeralOwner != 0
            assert restored.ephemeralOwner != before.ephemeralOwner
            assert observer.get(sibling) == original_sibling
            assert parent is not None
            assert parent.czxid == original_parent.czxid
            assert parent.ephemeralOwner == 0

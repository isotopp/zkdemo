"""Initial endpoint file rendering through the installed command."""

import os
import signal
import subprocess
import sys
import time
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest
from conftest import running_zookeeper
from kazoo.client import KazooClient
from relay_fixture import routed_environment, running_relay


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
    hosts: str,
    cluster: str,
    target: Path,
    *options: str,
    env: dict[str, str] | None = None,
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
        env=os.environ | {"ZKTEST_HOSTS": hosts} | (env or {}),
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
    client_zookeeper.create("/initial-snapshot/mm-null", None)
    target = tmp_path / "new" / "directory" / "endpoints"
    expected = (
        b"10.0.0.1:3306 # aa-ip\nhost caf\xc3\xa9 # bb-text\n"
        b" # mm-null\nlegacy\xff\r # zz-raw\n"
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


def test_rearms_child_and_data_watches_across_successive_changes(
    zookeeper_hosts: str, client_zookeeper: KazooClient, tmp_path: Path
) -> None:
    cluster = "watch-rounds"
    client_zookeeper.create(f"/{cluster}")
    member = f"/{cluster}/one"
    target = tmp_path / "endpoints"

    with endpoint_client(zookeeper_hosts, cluster, target, "--delay", "0") as process:
        await_output(process, target, b"")
        client_zookeeper.create(member, b"added")
        await_output(process, target, b"added # one\n")
        client_zookeeper.set(member, b"updated")
        await_output(process, target, b"updated # one\n")
        client_zookeeper.set(member, b"updated again")
        await_output(process, target, b"updated again # one\n")
        client_zookeeper.delete(member)
        await_output(process, target, b"")


def boundary_hook(directory: Path, script: str, **settings: str) -> dict[str, str]:
    initialization = "\n".join(f"{key} = {value!r}" for key, value in settings.items())
    (directory / "sitecustomize.py").write_text(
        initialization + "\n" + script, encoding="utf-8"
    )
    return {"PYTHONPATH": str(directory)}


@pytest.mark.parametrize(
    ("delay_options", "maximum"), [(("--delay", "0.5"), "0.5"), ((), "3.0")]
)
def test_debounces_changes_and_uses_configured_jitter_bounds(
    zookeeper_hosts: str,
    client_zookeeper: KazooClient,
    tmp_path: Path,
    delay_options: tuple[str, ...],
    maximum: str,
) -> None:
    cluster = f"debounce-{maximum}"
    member = f"/{cluster}/one"
    client_zookeeper.create(f"/{cluster}")
    client_zookeeper.create(member, b"initial")
    target = tmp_path / "endpoints"
    entered = tmp_path / "jitter-entered"
    release = tmp_path / "release-jitter"
    notifications = tmp_path / "notifications"
    replacements = tmp_path / "replacements"
    env = boundary_hook(
        tmp_path,
        """
import os
import random
import time
from pathlib import Path

from kazoo.client import KazooClient


def observe_jitter(low, high):
    if not Path(ENTERED).exists():
        Path(ENTERED).write_text(f"{low}:{high}")
        deadline = time.monotonic() + 10
        while not Path(RELEASE).exists():
            if time.monotonic() > deadline:
                raise RuntimeError("test did not release jitter")
            time.sleep(0.01)
    return min(high, 0.1)


get = KazooClient.get


def observe_member(self, path, watch=None):
    if path == MEMBER and watch is not None:
        def notified(event):
            watch(event)
            with open(NOTIFICATIONS, "ab") as log:
                log.write(b"watch fired\\n")

        return get(self, path, watch=notified)
    return get(self, path, watch=watch)


replace = os.replace


def observe_replace(source, destination, *args, **kwargs):
    result = replace(source, destination, *args, **kwargs)
    if os.fspath(destination) == TARGET:
        with open(REPLACEMENTS, "ab") as log:
            log.write(os.fsencode(source) + b"\\n")
    return result


random.uniform = observe_jitter
KazooClient.get = observe_member
os.replace = observe_replace
""",
        MEMBER=member,
        TARGET=str(target),
        ENTERED=str(entered),
        RELEASE=str(release),
        NOTIFICATIONS=str(notifications),
        REPLACEMENTS=str(replacements),
    )

    with endpoint_client(
        zookeeper_hosts, cluster, target, *delay_options, env=env
    ) as process:
        await_output(process, target, b"initial # one\n")
        client_zookeeper.set(member, b"first change")
        await_output(process, entered, f"0:{maximum}".encode())
        client_zookeeper.set(member, b"second change")
        client_zookeeper.set(member, b"final change")
        await_output(process, notifications, b"watch fired\n" * 2)
        assert target.read_bytes() == b"initial # one\n"
        release.touch()
        await_output(process, target, b"final change # one\n")
        temp_path = os.fsencode(target.with_name(f"{target.name}.{process.pid}"))
        await_output(process, replacements, (temp_path + b"\n") * 2)
        assert not Path(os.fsdecode(temp_path)).exists()

    assert replacements.read_bytes() == (temp_path + b"\n") * 2


@pytest.mark.parametrize("change", ["add", "remove"])
def test_converges_when_membership_changes_during_initial_scan(
    zookeeper_hosts: str, client_zookeeper: KazooClient, tmp_path: Path, change: str
) -> None:
    cluster = f"initial-race-{change}"
    root = f"/{cluster}"
    client_zookeeper.create(root)
    client_zookeeper.create(f"{root}/first", b"one")
    entered = tmp_path / "children-read"
    release = tmp_path / "release-read"
    target = tmp_path / "endpoints"
    env = boundary_hook(
        tmp_path,
        """
import time
from pathlib import Path

from kazoo.client import KazooClient


get_children = KazooClient.get_children


def pause_after_read(self, path, watch=None, include_data=False):
    result = get_children(self, path, watch=watch, include_data=include_data)
    children = result[0] if include_data else result
    if path == CLUSTER and watch is not None and not Path(ENTERED).exists():
        Path(ENTERED).write_text(",".join(children))
        deadline = time.monotonic() + 10
        while not Path(RELEASE).exists():
            if time.monotonic() > deadline:
                raise RuntimeError("test did not release get_children")
            time.sleep(0.01)
    return result


KazooClient.get_children = pause_after_read
""",
        CLUSTER=root,
        ENTERED=str(entered),
        RELEASE=str(release),
    )
    with endpoint_client(
        zookeeper_hosts, cluster, target, "--delay", "0", env=env
    ) as process:
        await_output(process, entered, b"first")
        if change == "add":
            client_zookeeper.create(f"{root}/second", b"two")
            expected = b"one # first\ntwo # second\n"
        else:
            client_zookeeper.delete(f"{root}/first")
            expected = b""
        release.touch()
        await_output(process, target, expected)


def test_readers_see_only_complete_snapshots_during_replacement(
    zookeeper_hosts: str, client_zookeeper: KazooClient, tmp_path: Path
) -> None:
    cluster = "atomic-snapshots"
    client_zookeeper.create(f"/{cluster}")
    client_zookeeper.create(f"/{cluster}/constant", b"fixed")
    changed_member = f"/{cluster}/variable"
    client_zookeeper.create(changed_member, b"initial")
    target = tmp_path / "endpoints"
    previous = b"fixed # constant\ninitial # variable\n"

    with endpoint_client(zookeeper_hosts, cluster, target, "--delay", "0") as process:
        await_output(process, target, previous)
        for marker in b"abcdef":
            payload = bytes([marker]) * 128_000
            expected = b"fixed # constant\n" + payload + b" # variable\n"
            client_zookeeper.set(changed_member, payload)
            deadline = time.monotonic() + 5
            while time.monotonic() < deadline:
                observed = target.read_bytes()
                assert observed in (previous, expected)
                if observed == expected:
                    break
            else:
                pytest.fail("the replacement did not become visible")
            previous = expected


def test_rescans_after_disconnect_during_a_membership_read(tmp_path: Path) -> None:
    cluster = "reconnect-snapshot"
    with running_zookeeper(tmp_path / "server") as instance:
        port = int(instance.hosts.rsplit(":", 1)[1])
        with running_relay(port) as relay:
            environment = routed_environment(tmp_path, {port: relay})
            hook = tmp_path / "sitecustomize.py"
            ready = tmp_path / "ready"
            release = tmp_path / "release"
            submitted = tmp_path / "submitted"
            target = tmp_path / "endpoints"
            with hook.open("a", encoding="utf-8") as script:
                script.write(
                    f"CLUSTER = {f'/{cluster}'!r}\n"
                    f"READY = {str(ready)!r}\n"
                    f"RELEASE = {str(release)!r}\n"
                    f"SUBMITTED = {str(submitted)!r}\n"
                    """
import time
from pathlib import Path

from kazoo.client import KazooClient

get_children = KazooClient.get_children
scans = 0


def pause_during_second_scan(self, path, watch=None, include_data=False):
    global scans
    if path == CLUSTER and watch is not None:
        scans += 1
        if scans == 2:
            Path(READY).write_bytes(b"ready")
            deadline = time.monotonic() + 10
            while not Path(RELEASE).exists():
                if time.monotonic() > deadline:
                    raise RuntimeError("test did not release get_children")
                time.sleep(0.01)
            result = self.get_children_async(path, watch, include_data)
            Path(SUBMITTED).write_bytes(b"submitted")
            return result.get()
    return get_children(self, path, watch=watch, include_data=include_data)


KazooClient.get_children = pause_during_second_scan
"""
                )
            zk = KazooClient(hosts=instance.hosts)
            try:
                zk.start(timeout=5)
                zk.create(f"/{cluster}")
                zk.create(f"/{cluster}/before", b"before")
                with endpoint_client(
                    instance.hosts, cluster, target, "--delay", "0", env=environment
                ) as process:
                    await_output(process, target, b"before # before\n")
                    zk.set(f"/{cluster}/before", b"trigger rescan")
                    await_output(process, ready, b"ready")

                    # Prevent a ZooKeeper response until the relay has cut the
                    # real connection with a get_children request in flight.
                    instance.process.send_signal(signal.SIGSTOP)
                    try:
                        release.touch()
                        await_output(process, submitted, b"submitted")
                        relay.disconnect()
                    finally:
                        instance.process.send_signal(signal.SIGCONT)

                    zk.delete(f"/{cluster}/before")
                    zk.create(f"/{cluster}/after", b"offline update")
                    assert target.read_bytes() == b"before # before\n"
                    relay.resume()
                    await_output(process, target, b"offline update # after\n")

                    zk.set(f"/{cluster}/after", b"subsequent change")
                    await_output(process, target, b"subsequent change # after\n")
                    zk.delete(f"/{cluster}/after")
                    await_output(process, target, b"")
            finally:
                zk.stop()
                zk.close()


def test_preserves_snapshot_and_reports_a_deleted_cluster(
    zookeeper_hosts: str, client_zookeeper: KazooClient, tmp_path: Path
) -> None:
    cluster = "delete-after-start"
    client_zookeeper.create(f"/{cluster}")
    client_zookeeper.create(f"/{cluster}/one", b"before")
    target = tmp_path / "endpoints"
    previous = b"before # one\n"

    with endpoint_client(zookeeper_hosts, cluster, target, "--delay", "0") as process:
        await_output(process, target, previous)
        delete_cluster = client_zookeeper.transaction()
        delete_cluster.delete(f"/{cluster}/one")
        delete_cluster.delete(f"/{cluster}")
        assert delete_cluster.commit() == [True, True]
        stdout, stderr = process.communicate(timeout=5)
        assert process.returncode != 0

    assert stdout == b""
    assert b"cluster '/delete-after-start' does not exist" in stderr
    assert target.read_bytes() == previous


@pytest.mark.parametrize(
    ("invalid", "byte_name"), [(b"line\nfeed", b"LF"), (b"n\0ul", b"NUL")]
)
def test_preserves_snapshot_and_reports_a_later_invalid_member_update(
    zookeeper_hosts: str,
    client_zookeeper: KazooClient,
    tmp_path: Path,
    invalid: bytes,
    byte_name: bytes,
) -> None:
    cluster = f"invalid-after-start-{byte_name.decode().lower()}"
    member = f"/{cluster}/changed-member"
    client_zookeeper.create(f"/{cluster}")
    client_zookeeper.create(member, b"before")
    target = tmp_path / "endpoints"
    previous = b"before # changed-member\n"

    with endpoint_client(zookeeper_hosts, cluster, target, "--delay", "0") as process:
        await_output(process, target, previous)
        client_zookeeper.set(member, invalid)
        stdout, stderr = process.communicate(timeout=5)
        assert process.returncode != 0

    assert stdout == b""
    assert b"changed-member" in stderr
    assert byte_name in stderr
    assert target.read_bytes() == previous


def test_exits_if_cluster_is_recreated_during_an_outage(
    zookeeper_hosts: str, client_zookeeper: KazooClient, tmp_path: Path
) -> None:
    cluster = "recreated-cluster"
    member = f"/{cluster}/one"
    client_zookeeper.create(f"/{cluster}")
    client_zookeeper.create(member, b"before")
    target = tmp_path / "endpoints"
    previous = b"before # one\n"
    port = int(zookeeper_hosts.rsplit(":", 1)[1])

    with running_relay(port) as relay:
        env = routed_environment(tmp_path, {port: relay})
        with endpoint_client(
            zookeeper_hosts, cluster, target, "--delay", "0", env=env
        ) as process:
            await_output(process, target, previous)
            relay.disconnect()
            replace = client_zookeeper.transaction()
            replace.delete(member)
            replace.delete(f"/{cluster}")
            replace.create(f"/{cluster}")
            replace.create(member, b"replacement")
            assert replace.commit() == [True, True, f"/{cluster}", member]
            relay.resume()
            stdout, stderr = process.communicate(timeout=5)
            assert process.returncode != 0

    assert stdout == b""
    assert b"cluster '/recreated-cluster' was deleted and replaced" in stderr
    assert target.read_bytes() == previous

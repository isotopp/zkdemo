"""Public standalone ZooKeeper scripts with isolated configuration and data."""

import errno
import os
import socket
import subprocess
from collections.abc import Generator, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest
from conftest import free_ports, zookeeper_executable
from kazoo.client import KazooClient

PROJECT = Path(__file__).resolve().parents[1]


@dataclass(frozen=True)
class LocalWorkspace:
    cwd: Path
    home: Path
    runtime: Path

    def environment(self, **overrides: str) -> dict[str, str]:
        return (
            {
                key: value
                for key, value in os.environ.items()
                if not key.startswith("ZKTEST_")
            }
            | {
                "HOME": str(self.home),
                "ZKDEMO_RUNTIME_DIR": str(self.runtime),
                "UV_OFFLINE": "1",
            }
            | overrides
        )

    def run(
        self, *args: str | Path, **overrides: str
    ) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            args,
            cwd=self.cwd,
            env=self.environment(**overrides),
            capture_output=True,
            timeout=25,
        )

    def manage(
        self, action: str, **overrides: str
    ) -> subprocess.CompletedProcess[bytes]:
        return self.run(PROJECT / "scripts" / f"{action}-zookeeper", **overrides)

    def cli(self, *args: str, **overrides: str) -> subprocess.CompletedProcess[bytes]:
        return self.run("uv", "run", "--project", PROJECT, "zktest", *args, **overrides)


@pytest.fixture
def local(tmp_path: Path) -> LocalWorkspace:
    zookeeper_executable()
    cwd, home = tmp_path / "cwd", tmp_path / "home"
    cwd.mkdir()
    home.mkdir()
    return LocalWorkspace(cwd, home, tmp_path / "runtime")


def assert_ok(result: subprocess.CompletedProcess[bytes]) -> None:
    assert result.returncode == 0, (result.stdout, result.stderr)


@pytest.fixture
def managed(local: LocalWorkspace) -> Iterator[LocalWorkspace]:
    try:
        yield local
    finally:
        if local.runtime.exists():
            local.manage("stop")


def test_start_is_ready_for_immediate_cli_connection(managed: LocalWorkspace) -> None:
    hosts = f"127.0.0.1:{free_ports(0)[0]}"
    (managed.cwd / ".env").write_text(f'ZKTEST_HOSTS = "{hosts}"\n', encoding="utf-8")

    assert_ok(managed.manage("start"))
    result = managed.cli("lslr", "--format", "json")
    assert_ok(result)
    assert b'"/zookeeper/config"' in result.stdout


@contextmanager
def started(local: LocalWorkspace, **settings: str) -> Generator[None]:
    try:
        assert_ok(local.manage("start", **settings))
        yield
    finally:
        assert_ok(local.manage("stop", **settings))


def dotenv(path: Path, hosts: str) -> None:
    path.write_text(
        f"# Local instance\n\nZKTEST_HOSTS = '{hosts}' # address\n", encoding="utf-8"
    )


def assert_port_closed(hosts: str) -> None:
    host, port = hosts.rsplit(":", 1)
    with pytest.raises(ConnectionRefusedError):
        socket.create_connection((host, int(port)), timeout=1).close()


def test_start_and_stop_resolve_environment_then_cwd_then_home(
    local: LocalWorkspace, zookeeper_hosts: str
) -> None:
    first, second, override = (f"127.0.0.1:{port}" for port in free_ports(0, 0, 0))
    cwd_file = local.cwd / ".env"
    dotenv(cwd_file, first)
    dotenv(local.home / ".zktest.ini", second)

    with started(local):
        assert_ok(local.cli("lslr"))
        assert_port_closed(second)
        with started(local, ZKTEST_HOSTS=override):
            assert_ok(local.cli("lslr", ZKTEST_HOSTS=override))
            assert_ok(local.cli("lslr"))
        assert_port_closed(override)
        assert_ok(local.cli("lslr"))
        assert_ok(local.cli("lslr", ZKTEST_HOSTS=zookeeper_hosts))
    assert_port_closed(first)
    cwd_file.unlink()

    with started(local):
        assert_ok(local.cli("lslr"))
    assert_port_closed(second)
    assert_ok(local.cli("lslr", ZKTEST_HOSTS=zookeeper_hosts))


def test_persistent_data_survives_restart(local: LocalWorkspace) -> None:
    hosts = f"127.0.0.1:{free_ports(0)[0]}"
    dotenv(local.cwd / ".env", hosts)
    payload = b"persistent \0\xff bytes\n"
    with started(local):
        client = KazooClient(hosts=hosts)
        try:
            client.start(timeout=5)
            client.create("/persisted", payload)
        finally:
            client.stop()
            client.close()
    assert_port_closed(hosts)

    with started(local):
        result = local.cli("cat", "/persisted")
        assert_ok(result)
        assert result.stdout == payload
    assert_port_closed(hosts)


def test_refuses_to_claim_an_independent_listener(
    local: LocalWorkspace, zookeeper_hosts: str
) -> None:
    dotenv(local.cwd / ".env", zookeeper_hosts)
    result = local.manage("start")
    assert result.returncode != 0
    assert b"cannot start ZooKeeper" in result.stderr
    assert_ok(local.manage("stop"))
    assert_ok(local.cli("lslr"))


@pytest.mark.parametrize("action", ["start", "stop"])
@pytest.mark.parametrize("hosts", ["127.0.0.1:3218,localhost:3219", "192.0.2.1:3218"])
def test_rejects_multiple_or_nonlocal_endpoints(
    local: LocalWorkspace, action: str, hosts: str
) -> None:
    result = local.manage(action, ZKTEST_HOSTS=hosts)
    assert result.returncode != 0
    assert b"ZKTEST_HOSTS" in result.stderr
    assert b"local endpoint" in result.stderr


def test_default_port_starts_ready(local: LocalWorkspace) -> None:
    if Path("/etc/zktest.ini").exists():
        pytest.skip("default scenario requires no system configuration override")
    try:
        with socket.socket() as reservation:
            reservation.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            reservation.bind(("127.0.0.1", 2181))
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            pytest.skip("127.0.0.1:2181 is already occupied")
        raise

    with started(local):
        assert_ok(local.cli("lslr"))
    assert_port_closed("127.0.0.1:2181")


@pytest.mark.skipif(
    os.environ.get("ZKDEMO_TEST_SYSTEM_CONFIG") != "1"
    or not (Path("/run/.containerenv").exists() or Path("/.dockerenv").exists()),
    reason="requires opt-in isolated container with disposable /etc",
)
def test_system_file_fallback_starts_and_stops(local: LocalWorkspace) -> None:
    hosts = f"127.0.0.1:{free_ports(0)[0]}"
    system = Path("/etc/zktest.ini")
    try:
        stream = system.open("x", encoding="utf-8")
    except FileExistsError:
        pytest.skip(f"preserving an existing system configuration at {system}")
    try:
        with stream:
            stream.write(f"# System instance\n\nZKTEST_HOSTS = '{hosts}' # address\n")
        with started(local):
            assert_ok(local.cli("lslr"))
        assert_port_closed(hosts)
    finally:
        system.unlink()


def test_start_can_retry_after_interrupted_config_write(
    local: LocalWorkspace, tmp_path: Path
) -> None:
    hook = tmp_path / "fault"
    hook.mkdir()
    (hook / "sitecustomize.py").write_text(
        """
from pathlib import Path

write_text = Path.write_text

def interrupted_write(path, data, *args, **kwargs):
    if path.name in {"zoo.cfg", "zoo.cfg.tmp"}:
        write_text(path, data[:16], *args, **kwargs)
        raise OSError("simulated interrupted configuration write")
    return write_text(path, data, *args, **kwargs)

Path.write_text = interrupted_write
""",
        encoding="utf-8",
    )
    hosts = f"127.0.0.1:{free_ports(0)[0]}"
    failed = local.manage("start", ZKTEST_HOSTS=hosts, PYTHONPATH=str(hook))
    assert failed.returncode != 0
    assert b"simulated interrupted configuration write" in failed.stderr

    with started(local, ZKTEST_HOSTS=hosts):
        assert_ok(local.cli("lslr", ZKTEST_HOSTS=hosts))

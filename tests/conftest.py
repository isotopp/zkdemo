"""Isolated real ZooKeeper for CLI integration tests."""

import os
import shutil
import socket
import subprocess
from collections.abc import Generator, Iterator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest
from kazoo.client import KazooClient
from kazoo.handlers.threading import KazooTimeoutError


@pytest.fixture(autouse=True)
def isolate_cli_settings(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Start ordinary CLI invocations with disposable configuration."""
    cwd = tmp_path / "default-execution" / "cwd"
    home = cwd.with_name("home")
    cwd.mkdir(parents=True)
    home.mkdir()
    (cwd / ".env").write_text("# Isolated CLI defaults\n", encoding="utf-8")
    monkeypatch.chdir(cwd)
    monkeypatch.setenv("HOME", str(home))
    for setting in tuple(os.environ):
        if setting.startswith("ZKTEST_"):
            monkeypatch.delenv(setting)


def zookeeper_executable() -> str:
    if home := os.environ.get("ZOOKEEPER_HOME"):
        candidate = Path(home) / "bin" / "zkServer.sh"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    if executable := shutil.which("zkServer") or shutil.which("zkServer.sh"):
        return executable
    pytest.skip("ZooKeeper server executable is unavailable")


def free_ports(*requested: int) -> list[int]:
    with ExitStack() as stack:
        ports = []
        for port in requested:
            reservation = stack.enter_context(socket.socket())
            reservation.bind(("127.0.0.1", port))
            ports.append(reservation.getsockname()[1])
        return ports


@dataclass(frozen=True)
class ZooKeeperInstance:
    hosts: str
    process: subprocess.Popen[bytes]


@contextmanager
def running_zookeeper(
    runtime: Path, *, port: int = 0, server_jvm_flags: str = ""
) -> Generator[ZooKeeperInstance]:
    executable = zookeeper_executable()
    port, quorum, election = free_ports(port, 0, 0)
    hosts = f"127.0.0.1:{port}"
    runtime.mkdir()
    try:
        data = runtime / "data"
        data.mkdir()
        (data / "myid").write_text("1\n", encoding="utf-8")
        dynamic = runtime / "zoo.cfg.dynamic"
        dynamic.write_text(
            f"server.1=127.0.0.1:{quorum}:{election}:participant;{hosts}\n",
            encoding="utf-8",
        )
        (runtime / "zoo.cfg").write_text(
            "tickTime=1000\ninitLimit=10\nsyncLimit=5\n"
            "standaloneEnabled=false\nadmin.enableServer=false\n"
            f"dataDir={data}\ndynamicConfigFile={dynamic}\n",
            encoding="utf-8",
        )
        environment = os.environ | {
            "ZOOCFGDIR": str(runtime),
            "ZOOCFG": "zoo.cfg",
            "ZOO_LOG_DIR": str(runtime),
            "ZOO_NOEXEC": "",
            "SERVER_JVMFLAGS": (
                "-Dzookeeper.nio.numSelectorThreads=1 "
                "-Dzookeeper.nio.numWorkerThreads=4 " + server_jvm_flags
            ),
        }
        log = runtime / "console.log"
        with (
            log.open("wb") as output,
            subprocess.Popen(
                [executable, "start-foreground"],
                env=environment,
                stdout=output,
                stderr=subprocess.STDOUT,
            ) as process,
        ):
            try:
                _await_zookeeper(hosts, log)
                yield ZooKeeperInstance(hosts, process)
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=5)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
    finally:
        shutil.rmtree(runtime)


def _await_zookeeper(hosts: str, log: Path) -> None:
    probe = KazooClient(hosts=hosts)
    try:
        try:
            probe.start(timeout=10)
        except KazooTimeoutError as exc:
            detail = log.read_text(encoding="utf-8", errors="replace")[-4000:]
            raise RuntimeError(f"ZooKeeper at {hosts} did not start\n{detail}") from exc
        configuration, _ = probe.get("/zookeeper/config")
        if f";{hosts}".encode() not in configuration:
            raise RuntimeError(f"ZooKeeper did not advertise {hosts}")
    finally:
        probe.stop()
        probe.close()


@pytest.fixture(scope="session")
def zookeeper_hosts(tmp_path_factory: pytest.TempPathFactory) -> Iterator[str]:
    with running_zookeeper(tmp_path_factory.mktemp("zookeeper") / "server") as instance:
        yield instance.hosts

"""Disposable participant and observer for dynamic configuration tests."""

import os
import shutil
import subprocess
from collections.abc import Generator
from contextlib import ExitStack, contextmanager
from dataclasses import dataclass
from pathlib import Path

from conftest import free_ports, zookeeper_executable
from kazoo.client import KazooClient
from kazoo.security import make_digest_acl_credential

CONFIG_PATH = "/zookeeper/config"
ADMIN_AUTH = ("digest", "zkdemo-test:temporary-password")


@dataclass(frozen=True)
class Peer:
    server_id: int
    client_port: int
    quorum_port: int
    election_port: int
    role: str

    @property
    def hosts(self) -> str:
        return f"127.0.0.1:{self.client_port}"

    @property
    def member_spec(self) -> str:
        return (
            f"{self.server_id}=127.0.0.1:{self.quorum_port}:{self.election_port}"
            f":{self.role};{self.hosts}"
        )


@dataclass(frozen=True)
class Ensemble:
    participant: Peer
    observer: Peer
    admin: KazooClient


@contextmanager
def running_ensemble(runtime: Path) -> Generator[Ensemble]:
    server = zookeeper_executable()
    ports = free_ports(0, 0, 0, 0, 0, 0)
    p_client, p_quorum, p_election, o_client, o_quorum, o_election = ports
    participant = Peer(1, p_client, p_quorum, p_election, "participant")
    observer = Peer(2, o_client, o_quorum, o_election, "observer")
    members = f"server.{participant.member_spec}\nserver.{observer.member_spec}\n"
    digest = make_digest_acl_credential(*ADMIN_AUTH[1].split(":"))
    runtime.mkdir()
    try:
        with ExitStack() as stack:
            for peer in (participant, observer):
                directory = runtime / str(peer.server_id)
                directory.mkdir()
                _start_peer(stack, server, directory, peer, members, digest)
            admin = _connect(stack, participant.hosts, auth_data=[ADMIN_AUTH])
            observer_session = _connect(stack, observer.hosts)
            for client in (admin, observer_session):
                config, _ = client.get(CONFIG_PATH)
                assert f";{participant.hosts}".encode() in config
                assert f";{observer.hosts}".encode() in config
            yield Ensemble(participant, observer, admin)
    finally:
        shutil.rmtree(runtime)


def _connect(
    stack: ExitStack, hosts: str, *, auth_data: list[tuple[str, str]] | None = None
) -> KazooClient:
    client = KazooClient(hosts=hosts, auth_data=auth_data)
    stack.callback(client.close)
    stack.callback(client.stop)
    client.start(timeout=12)
    return client


def _start_peer(
    stack: ExitStack,
    server: str,
    directory: Path,
    peer: Peer,
    members: str,
    digest: str,
) -> None:
    (directory / "myid").write_text(f"{peer.server_id}\n", encoding="utf-8")
    dynamic = directory / "zoo.cfg.dynamic"
    dynamic.write_text(members, encoding="utf-8")
    (directory / "zoo.cfg").write_text(
        "tickTime=500\ninitLimit=20\nsyncLimit=10\nadmin.enableServer=false\n"
        f"standaloneEnabled=false\nreconfigEnabled=true\ndataDir={directory}\n"
        f"dynamicConfigFile={dynamic}\n",
        encoding="utf-8",
    )
    log = stack.enter_context((directory / "process.log").open("wb"))
    process = subprocess.Popen(
        [server, "start-foreground"],
        stdout=log,
        stderr=subprocess.STDOUT,
        env=os.environ
        | {
            "ZOOCFGDIR": str(directory),
            "ZOOCFG": "zoo.cfg",
            "ZOO_LOG_DIR": str(directory),
            "ZOO_NOEXEC": "",
            "SERVER_JVMFLAGS": (
                f"-Dzookeeper.DigestAuthenticationProvider.superDigest={digest} "
                "-Dzookeeper.nio.numSelectorThreads=1 "
                "-Dzookeeper.nio.numWorkerThreads=4"
            ),
        },
    )

    def stop() -> None:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()

    stack.callback(stop)

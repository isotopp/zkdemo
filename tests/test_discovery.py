import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import free_ports, running_zookeeper
from ensemble_fixture import ADMIN_AUTH, running_ensemble
from kazoo.client import KazooClient
from kazoo.security import make_digest_acl, make_digest_acl_credential

CONFIG_PATH = "/zookeeper/config"


def run_listing(
    hosts: str, *, protocol_path: Path | None = None
) -> subprocess.CompletedProcess[bytes]:
    environment = os.environ | {"ZKTEST_HOSTS": hosts}
    if protocol_path is not None:
        environment["PYTHONPATH"] = str(protocol_path)
    return subprocess.run(
        [Path(sys.executable).with_name("zktest"), "lslr", "--format", "json"],
        env=environment,
        capture_output=True,
        timeout=15,
    )


def test_uses_reachable_bootstrap_hint_and_lists_root(zookeeper_hosts: str) -> None:
    unavailable = free_ports(0)[0]
    result = run_listing(f"127.0.0.1:{unavailable},{zookeeper_hosts}")

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)[0]["path"] == "/"


def trace_discovery(protocol_path: Path, config_reply: bytes | None = None) -> Path:
    """Record real ZooKeeper replies and optionally substitute the config bytes."""
    trace = protocol_path / "protocol-trace"
    (protocol_path / "sitecustomize.py").write_text(
        f"TRACE = {str(trace)!r}\nCONFIG_REPLY = {config_reply!r}\n"
        """
from kazoo.client import KazooClient
from kazoo.protocol.serialization import GetData, Sync


def record(value):
    with open(TRACE, 'a', encoding='utf-8') as trace:
        trace.write(value + '\\n')


set_hosts = KazooClient.set_hosts


def record_hosts(self, hosts, *args, **kwargs):
    set_hosts(self, hosts, *args, **kwargs)
    record('hosts ' + ','.join(f'{host}:{port}' for host, port in self.hosts))


real_sync = Sync.deserialize


def record_sync(cls, buffer, offset):
    path = real_sync(buffer, offset)
    record('sync ' + path)
    return path


get_data = GetData.deserialize


def config_data(cls, buffer, offset):
    data, stat = get_data(buffer, offset)
    record('get data')
    GetData.deserialize = classmethod(get_data.__func__)
    return (CONFIG_REPLY if CONFIG_REPLY is not None else data), stat


KazooClient.set_hosts = record_hosts
Sync.deserialize = classmethod(record_sync)
GetData.deserialize = classmethod(config_data)
""",
        encoding="utf-8",
    )
    return trace


def test_synchronizes_and_applies_participant_and_observer_for_reconnects(
    tmp_path: Path,
) -> None:
    trace = trace_discovery(tmp_path)
    with running_ensemble(tmp_path / "ensemble") as ensemble:
        participant = ensemble.participant.hosts
        observer = ensemble.observer.hosts
        result = run_listing(participant, protocol_path=tmp_path)

    assert result.returncode == 0, result.stderr
    assert json.loads(result.stdout)[0]["path"] == "/"
    events = trace.read_text(encoding="utf-8").splitlines()
    assert events[:3] == [f"hosts {participant}", f"sync {CONFIG_PATH}", "get data"]
    assert set(events[3].removeprefix("hosts ").split(",")) == {participant, observer}


def test_reachable_server_with_unreadable_config_fails(
    tmp_path: Path,
) -> None:
    user, password = ADMIN_AUTH[1].split(":")
    digest = make_digest_acl_credential(user, password)
    flags = f"-Dzookeeper.DigestAuthenticationProvider.superDigest={digest}"
    with running_zookeeper(tmp_path / "server", server_jvm_flags=flags) as instance:
        admin = KazooClient(hosts=instance.hosts, auth_data=[ADMIN_AUTH])
        try:
            admin.start(timeout=5)
            admin.set_acls(CONFIG_PATH, [make_digest_acl(user, password, all=True)])
            result = run_listing(instance.hosts)
            assert admin.exists("/") is not None
        finally:
            admin.stop()
            admin.close()

    assert result.returncode != 0
    assert b"/zookeeper/config" in result.stderr
    assert b"NoAuth" in result.stderr
    assert result.stdout == b""


@pytest.mark.parametrize(
    ("config", "diagnostic"),
    [
        (b"", b"no advertised client endpoints"),
        (b"version=0\n", b"no advertised client endpoints"),
        (b"server.1=only-a-host;2181", b"invalid quorum address"),
        (b"server.1=host:2888:3888:participant;host:70000", b"invalid port"),
        (
            b"server.1=host:2888:3888:participant;2181\n"
            b"server.2=other:2888:3888:observer",
            b"server.2: missing plaintext client endpoint",
        ),
        (
            b"server.1=host:2888:3888:participant;2181\ngroup.1=1:2",
            b"group references missing server IDs: 2",
        ),
        (
            b"server.1=host:2888:3888:participant;2181\ngroup.1=1\nweight.2=1",
            b"weight references missing server IDs: 2",
        ),
        (b"tickTime=2000\nclientPort=2181", b"requires ZooKeeper 3.5+"),
        (b"server.1=\xff", b"codec can't decode"),
    ],
)
def test_rejects_unusable_config_at_the_protocol_boundary(
    zookeeper_hosts: str, tmp_path: Path, config: bytes, diagnostic: bytes
) -> None:
    trace = trace_discovery(tmp_path, config)
    result = run_listing(zookeeper_hosts, protocol_path=tmp_path)

    assert result.returncode != 0
    assert b"/zookeeper/config" in result.stderr
    assert diagnostic in result.stderr
    assert result.stdout == b""
    assert trace.read_text(encoding="utf-8").splitlines() == [
        f"hosts {zookeeper_hosts}",
        f"sync {CONFIG_PATH}",
        "get data",
    ]


def test_uses_bracketed_ip_and_client_port_only_in_hierarchical_config(
    zookeeper_hosts: str, tmp_path: Path
) -> None:
    trace = trace_discovery(
        tmp_path,
        b"server.1=zk1.example:2888:3888|zk1-alt.example:2888:3888;2181\n"
        b"server.2=zk2.example:2888:3888:observer;[::1]:2182\n"
        b"group.1=1\nweight.1=1\nversion=200ff\n",
    )
    result = run_listing(zookeeper_hosts, protocol_path=tmp_path)

    assert result.returncode == 0, result.stderr
    assert trace.read_text(encoding="utf-8").splitlines()[-1] == (
        "hosts zk1.example:2181,::1:2182"
    )
